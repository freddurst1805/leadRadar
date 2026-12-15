"""Ingestion propre d'alertes e-mail via IMAP SSL/TLS (Malt, Free-Work, Comet, Get on Brd, Arc, etc.)."""
from __future__ import annotations

import email
import email.header
import email.utils
import imaplib
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from .collectors import clean_html, parse_dt_iso
from .db import LeadDB, make_lead_id
from .heuristics import score_lead_heuristic

log = logging.getLogger("leadradar.imap")

URL_RE = re.compile(r"https?://[^\s<>\"')\]}]+", re.I)

# E-mails de compte et de marketing des plateformes (bienvenue, candidature envoyée, relances,
# conseils, résumés) : ce ne sont pas des missions. Complété par imap.exclude_subject_regex.
NOISE_SUBJECT_RE = re.compile(
    r"(bienvenue|welcome|bem-vind|bienvenid|"
    r"candidature (a été )?envoyée|application (was )?(sent|received|submitted)|candidatura (foi )?enviada|"
    r"forgot something|complete your (application|profile)|complétez votre profil|complete seu perfil|"
    r"profil a été amélioré|vous recherchez un nouveau poste|"
    r"\bguide\b|\btips?\b|\bdicas\b|políticas|resumo da sua semana|vai deix[áa]-lo|era seu|"
    r"put your app|pr[oó]ximo passo|next step|password|mot de passe|senha|verify|vérifie[rz]|confirm(ez|e)? (your|votre|seu)|"
    r"invoice|receipt|facture|recibo|newsletter|webinar|unsubscribe)",
    re.I,
)

PLATFORM_LABELS = {
    "malt.fr": ("Malt France", "fr", "francophone"),
    "malt.es": ("Malt España", "es", "hispanophone"),
    "malt.com": ("Malt", "fr", "francophone"),
    "free-work.com": ("Free-Work", "fr", "francophone"),
    "comet.co": ("Comet", "fr", "francophone"),
    "collective.work": ("Collective.work", "fr", "francophone"),
    "cremedelacreme.io": ("Crème de la Crème", "fr", "francophone"),
    "freelancerepublik.com": ("FreelanceRepublik", "fr", "francophone"),
    "getonbrd.com": ("Get on Brd", "es", "hispanophone"),
    "toptal.com": ("Toptal", "en", "international"),
    "arc.dev": ("Arc.dev", "en", "international"),
    "lemon.io": ("Lemon.io", "en", "international"),
    "gun.io": ("Gun.io", "en", "international"),
    "indiehackers.com": ("Indie Hackers", "en", "international"),
    "forobeta.com": ("ForoBeta", "es", "hispanophone"),
    "nocodehackers.es": ("NoCodeHackers", "es", "hispanophone"),
    "nocode-france.fr": ("No-Code France", "fr", "francophone"),
    "shopify.com": ("Shopify", "en", "international"),
    "bubble.io": ("Bubble", "en", "ai_nocode"),
    "n8n.io": ("n8n", "en", "ai_nocode"),
    "make.com": ("Make", "en", "ai_nocode"),
    "lehibou.com": ("LeHibou", "fr", "francophone"),
    "cherry-pick.io": ("Cherry Pick", "fr", "francophone"),
    "freelance.com": ("Freelance.com", "fr", "francophone"),
    "codeable.io": ("Codeable", "en", "international"),
    "storetasker.com": ("Storetasker", "en", "international"),
    "contra.com": ("Contra", "en", "international"),
    "usebraintrust.com": ("Braintrust", "en", "international"),
    "clouddevs.com": ("CloudDevs", "en", "international"),
    "revelo.com": ("Revelo", "en", "international"),
    "wellfound.com": ("Wellfound", "en", "international"),
    "algora.io": ("Algora", "en", "international"),
    "opire.dev": ("Opire", "en", "international"),
    "geekhunter.com.br": ("GeekHunter", "pt", "lusophone"),
    "99freelas.com.br": ("99Freelas", "pt", "lusophone"),
    # alertes e-mail Indeed (alert@indeed.com, jobalert.indeed.com) : le site lui-même bloque toute lecture automatique
    "indeed.com": ("Indeed", "fr", "francophone"),
    # alertes e-mail gratuites des plateformes de marchés publics (petits marchés absents du BOAMP)
    "e-marchespublics.com": ("e-marchespublics", "fr", "francophone"),
    "marches-securises.fr": ("Marchés Sécurisés", "fr", "francophone"),
    "achatpublic.com": ("achatpublic", "fr", "francophone"),
    "marches-publics.gouv.fr": ("PLACE", "fr", "francophone"),
    "marches-publics.info": ("AWS Marchés publics", "fr", "francophone"),
    "boamp.fr": ("BOAMP", "fr", "francophone"),
    "simap.ch": ("simap.ch", "fr", "suisse"),
    "404works.com": ("404Works", "fr", "francophone"),
}


def _decode_header(val: str | None) -> str:
    if not val:
        return ""
    parts = []
    for chunk, enc in email.header.decode_header(val):
        if isinstance(chunk, bytes):
            parts.append(chunk.decode(enc or "utf-8", errors="replace"))
        else:
            parts.append(chunk)
    return " ".join(parts).strip()


def _extract_body(msg: email.message.Message) -> tuple[str, str]:
    """Retourne (texte_nettoyé, url_principale_trouvée)."""
    text_plain = ""
    text_html = ""
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            disp = str(part.get("Content-Disposition") or "")
            if "attachment" in disp.lower():
                continue
            payload = part.get_payload(decode=True)
            if not payload:
                continue
            charset = part.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
            if ctype == "text/plain" and not text_plain:
                text_plain = decoded
            elif ctype == "text/html" and not text_html:
                text_html = decoded
    else:
        payload = msg.get_payload(decode=True) or b""
        charset = msg.get_content_charset() or "utf-8"
        decoded = payload.decode(charset, errors="replace")
        if msg.get_content_type() == "text/html":
            text_html = decoded
        else:
            text_plain = decoded

    raw_for_urls = text_html or text_plain
    urls = [
        u for u in URL_RE.findall(raw_for_urls)
        if not any(skip in u.lower() for skip in ("unsubscribe", "optout", "tracking", ".png", ".jpg", ".gif", ".svg", "fonts.googleapis"))
    ]
    best_url = urls[0] if urls else ""
    body = clean_html(text_plain or text_html, limit=2500)
    return body, best_url


def _match_platform(sender_addr: str, allowed_senders: list[str]) -> tuple[bool, str, str, str]:
    addr = (sender_addr or "").lower()
    if not allowed_senders:
        return True, f"E-mail · {addr}", "en", "email"
    for dom in allowed_senders:
        d = dom.strip().lower()
        if d and d in addr:
            if d in PLATFORM_LABELS:
                name, lang, grp = PLATFORM_LABELS[d]
                return True, f"E-mail · {name}", lang, grp
            return True, f"E-mail · {d}", "en", "email"
    return False, "", "en", "email"


def test_imap_connection(imap_cfg: dict[str, Any]) -> dict[str, Any]:
    host = (imap_cfg.get("host") or "").strip()
    port = int(imap_cfg.get("port") or 993)
    user = (imap_cfg.get("username") or "").strip()
    pwd = imap_cfg.get("password") or ""
    folder = (imap_cfg.get("folder") or "INBOX").strip()
    if not host or not user or not pwd:
        return {"ok": False, "error": "Renseigne l'hôte IMAP, l'identifiant et le mot de passe d'application."}
    conn = None
    try:
        conn = imaplib.IMAP4_SSL(host, port, timeout=15)
        conn.login(user, pwd)
        status, data = conn.select(folder, readonly=True)
        if status != "OK":
            _, raw_folders = conn.list()
            sample = []
            for line in (raw_folders or [])[:12]:
                txt = line.decode("utf-8", errors="ignore")
                m = re.search(r'"([^"]+)"\s*$', txt)
                sample.append(m.group(1) if m else txt.split()[-1])
            hint = f" Dossiers disponibles : {', '.join(sample)}" if sample else ""
            return {"ok": False, "error": f"Dossier/libellé IMAP « {folder} » introuvable.{hint}"}
        count = int((data[0] or b"0").decode("utf-8", errors="ignore"))
        return {"ok": True, "message": f"Connexion réussie ({count} e-mails dans « {folder} »)."}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    finally:
        if conn is not None:
            try:
                conn.logout()
            except Exception:
                pass


def fetch_imap_alerts(imap_cfg: dict[str, Any], db: LeadDB) -> dict[str, Any]:
    sid = "imap-alerts"
    sname = "Alertes E-mail (IMAP)"
    host = (imap_cfg.get("host") or "").strip()
    port = int(imap_cfg.get("port") or 993)
    user = (imap_cfg.get("username") or "").strip()
    pwd = imap_cfg.get("password") or ""
    folder = (imap_cfg.get("folder") or "INBOX").strip()
    max_emails = int(imap_cfg.get("max_emails") or 40)
    days_back = int(imap_cfg.get("days_back") or 14)
    allowed = list(imap_cfg.get("allowed_senders") or [])
    extra_raw = str(imap_cfg.get("exclude_subject_regex") or "").strip()
    try:
        extra_noise = re.compile(extra_raw, re.I) if extra_raw else None
    except re.error:
        extra_noise = None

    if not host or not user or not pwd:
        err = "Identifiants IMAP incomplets"
        db.record_source_run(sid, sname, "imap", "error", 0, 0, err)
        return {"source_id": sid, "name": sname, "status": "error", "fetched": 0, "new": 0, "error": err}

    conn = None
    try:
        conn = imaplib.IMAP4_SSL(host, port, timeout=20)
        conn.login(user, pwd)
        status, _ = conn.select(folder, readonly=True)
        if status != "OK":
            raise RuntimeError(f"Impossible d'ouvrir le dossier IMAP {folder}")

        since = (datetime.now(timezone.utc) - timedelta(days=days_back)).strftime("%d-%b-%Y")
        status, data = conn.search(None, f'(SINCE "{since}")')
        if status != "OK" or not data or not data[0]:
            db.record_source_run(sid, sname, "imap", "ok", 0, 0, "")
            return {"source_id": sid, "name": sname, "status": "ok", "fetched": 0, "new": 0, "error": ""}

        msg_ids = data[0].split()[-max_emails:]
        items: list[dict[str, Any]] = []

        for mid in reversed(msg_ids):
            st, msg_data = conn.fetch(mid, "(RFC822)")
            if st != "OK" or not msg_data or not isinstance(msg_data[0], tuple):
                continue
            msg = email.message_from_bytes(msg_data[0][1])
            sender_raw = _decode_header(msg.get("From"))
            _, sender_email = email.utils.parseaddr(sender_raw)
            matched, platform_name, default_lang, group = _match_platform(sender_email, allowed)
            if not matched:
                continue

            subject = _decode_header(msg.get("Subject")) or "(Alerte sans objet)"
            flat_subject = re.sub(r"\s+", " ", subject)
            if NOISE_SUBJECT_RE.search(flat_subject) or (extra_noise and extra_noise.search(flat_subject)):
                continue
            message_id = (msg.get("Message-ID") or f"{sender_email}-{subject}-{mid.decode()}").strip()
            body, best_url = _extract_body(msg)
            published_at = parse_dt_iso(msg.get("Date"))

            scored = score_lead_heuristic(
                subject,
                body,
                source_id=sid,
                source_type="imap",
                source_lang=default_lang,
                default_category="freelance",
            )
            items.append(
                {
                    "id": make_lead_id(sid, message_id),
                    "source_id": sid,
                    "source_name": platform_name,
                    "source_type": "imap",
                    "source_group": group,
                    "external_url": best_url or f"mailto:{sender_email}",
                    "title": subject[:280],
                    "body": body,
                    "author": sender_email[:100],
                    "lang": scored["lang"],
                    "published_at": published_at,
                    "tags": ["IMAP", platform_name.replace("E-mail · ", "")],
                    "meta": {"from": sender_raw},
                    "heuristic_score": scored["heuristic_score"],
                    "heuristic_category": scored["heuristic_category"],
                    "heuristic_signals": scored["heuristic_signals"],
                }
            )

        fetched, new_count = db.upsert_leads(items)
        db.record_source_run(sid, sname, "imap", "ok", fetched, new_count, "")
        return {"source_id": sid, "name": sname, "status": "ok", "fetched": fetched, "new": new_count, "error": ""}
    except Exception as e:
        err = f"{type(e).__name__}: {str(e)[:150]}"
        db.record_source_run(sid, sname, "imap", "error", 0, 0, err)
        log.warning("Erreur IMAP : %s", err)
        return {"source_id": sid, "name": sname, "status": "error", "fetched": 0, "new": 0, "error": err}
    finally:
        if conn is not None:
            try:
                conn.logout()
            except Exception:
                pass
