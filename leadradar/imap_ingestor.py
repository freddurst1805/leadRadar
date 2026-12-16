"""Ingestion propre d'alertes e-mail via IMAP SSL/TLS (Malt, Free-Work, Comet, Get on Brd, Arc, etc.)."""
from __future__ import annotations

import email
import email.header
import email.utils
import imaplib
import logging
import re
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from typing import Any
from urllib.parse import unquote, urlsplit, urlunsplit

from .collectors import clean_html, parse_dt_iso
from .db import LeadDB, make_lead_id
from .heuristics import score_lead_heuristic

log = logging.getLogger("leadradar.imap")

URL_RE = re.compile(r"https?://[^\s<>\"')\]}]+", re.I)
# En-tête, styles, scripts et commentaires (dont les blocs conditionnels Outlook) : clean_html les garderait comme texte.
HTML_NOISE_RE = re.compile(r"<!--.*?-->|<(head|style|script)\b[^>]*>.*?</\1\s*>", re.I | re.S)

# Hôtes d'espaces de noms (DOCTYPE, xmlns, microdonnées) : présents dans le source HTML, jamais des liens d'offre.
NAMESPACE_HOSTS = (
    "w3.org", "schema.org", "purl.org", "xmlns.com", "ogp.me",
    "schemas.microsoft.com", "schemas.openxmlformats.org", "schemas.xmlsoap.org",
)
SKIP_URL_PARTS = ("unsubscribe", "optout", "opt-out", "emailunsub", "cancel-subscription", "tracking", "fonts.googleapis", "fonts.gstatic")
ASSET_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".ico", ".css", ".js")
# Paramètres de suivi retirés du lien gardé (dont les jetons de connexion automatique de LinkedIn).
TRACKING_PARAM_RE = re.compile(r"^(utm_\w+|trackingid|refid|lipi|midtoken|midsig|trk\w*|eid|otptoken|mc_[ce]id|fbclid|gclid|_hs\w+)$", re.I)
# Lien vers une offre précise : /project/…, /job/…, /jobs/view/…, /trabajo/…, /offre/…, /consultation/…, viewjob?jk=…
OFFER_PATH_RE = re.compile(
    r"/(projects?|projetos?|projets?|jobs?|emplois?|offres?|offers?|ofertas?|empleos?|trabajos?|vagas?|missions?|gigs?|"
    r"tenders?|avis|consultations?|annonces?|appels?-(?:d-?)?offres?|opportunit(?:y|ies|e|es)|postings?)(?:[-_][^/?#]*)?/[^/?#]+"
    r"|/(viewjob|rc/clk|pagead/clk)\b",
    re.I,
)
SEARCH_PATH_RE = re.compile(r"/(search|recherche|busca|buscar|results|resultados|alerts?)\b", re.I)
# Pages de compte, réglages, mentions légales, réseau, « voir dans le navigateur » : jamais l'offre.
NAV_PATH_RE = re.compile(
    r"/(email/view|webversion|view-?in-?browser|permissions|preferences|mypreferences|settings|notifications|privac|"
    r"confidentialit|terms|termos|terminos|cgu|legal|cookies|help|aide|ajuda|ayuda|support|faq|login|signin|sign-in|"
    r"logout|password|account|compte|conta|me/|profile|perfil|in/|mynetwork|messaging|feed|company/|myjobs|blog|quizzes)",
    re.I,
)
# Redirections de suivi opaques (SendGrid, Brevo, Amazon SES, Customer.io…) : la cible n'est pas lisible.
TRACKER_RE = re.compile(r"(sendgrid|sendibt|awstrack|customeriomail|list-manage|mandrillapp|hubspotlinks|/ls/click|/wf/click|/tr/cl/)", re.I)
NAV_TEXT_RE = re.compile(
    r"(unsubscribe|d[ée]sinscri|d[ée]sabonn|cancelar|privac|confidentialit|terms|termos|t[ée]rminos|conditions|"
    r"pol[ií]tic|help|aide|ajuda|ayuda|support|preferen|settings|param[eè]tres|configura|notifica|navegador|browser)",
    re.I,
)


class _AnchorParser(HTMLParser):
    """Relève les (href, texte) de chaque balise <a> du HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[list[str]] = []
        self._open: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            self._open = [(dict(attrs).get("href") or "").strip(), ""]
            self.links.append(self._open)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self._open = None

    def handle_data(self, data: str) -> None:
        if self._open is not None:
            self._open[1] += data


def _site(host: str) -> str:
    """Domaine enregistrable approximatif : jobs.linkedin.com → linkedin.com, www.99freelas.com.br → 99freelas.com.br."""
    labels = host.lower().split(":")[0].strip(".").split(".")
    if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in ("com", "co", "net", "org", "gov", "gob", "edu", "ac"):
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def _clean_url(url: str) -> str:
    """Retire les paramètres de suivi et le préfixe /comm/ des liens LinkedIn envoyés par e-mail."""
    parts = urlsplit(url)
    pairs = parts.query.split("&") if parts.query else []
    kept = [p for p in pairs if p and not TRACKING_PARAM_RE.match(unquote(p.split("=", 1)[0]))]
    path = parts.path
    if _site(parts.netloc) == "linkedin.com" and path.startswith("/comm/"):
        path = path[len("/comm"):]
    if len(kept) == len(pairs) and path == parts.path:
        return url
    return urlunsplit((parts.scheme, parts.netloc, path, "&".join(kept), parts.fragment))


def _embedded_urls(url: str) -> list[str]:
    """Cible lisible d'une redirection : ?url=https://… ou /L0/https:%2F%2F… (Amazon SES)."""
    parts = urlsplit(url)
    found = []
    for pair in parts.query.split("&"):
        val = unquote(pair.split("=", 1)[1]) if "=" in pair else ""
        if re.match(r"https?://", val, re.I):
            found.append(val)
    m = re.search(r"/(https?(?::|%3A)%2F%2F[^/]+)", parts.path, re.I)
    if m:
        found.append(unquote(m.group(1)))
    return found


def _link_rank(url: str, text: str, sender_site: str) -> int:
    """4 : offre sur le site de l'expéditeur, 3 : offre ailleurs, 2 : autre page du site de l'expéditeur,
    1 : redirection de suivi au texte parlant, 0 : à écarter."""
    parts = urlsplit(url)
    host = parts.netloc.lower().split(":")[0]
    if parts.scheme.lower() not in ("http", "https") or not host:
        return 0
    if any(host == d or host.endswith("." + d) for d in NAMESPACE_HOSTS):
        return 0
    low = url.lower()
    if any(skip in low for skip in SKIP_URL_PARTS) or parts.path.lower().endswith(ASSET_EXTENSIONS):
        return 0
    same_site = bool(sender_site) and _site(host) == sender_site
    if OFFER_PATH_RE.search(parts.path + ("?" + parts.query if parts.query else "")) and not SEARCH_PATH_RE.search(parts.path):
        return 4 if same_site else 3
    if NAV_PATH_RE.search(parts.path + "/"):
        return 0
    opaque = bool(TRACKER_RE.search(host + parts.path)) or any(len(seg) >= 60 for seg in parts.path.split("/"))
    if same_site and not opaque:
        return 2
    label = re.sub(r"\s+", " ", text).strip()
    if len(label) >= 3 and not NAV_TEXT_RE.search(label):
        return 1
    return 0


def _pick_link(links: list[tuple[str, str]], sender_site: str) -> str:
    """Meilleur lien selon _link_rank ; à rang égal, le premier du message."""
    best_url, best_rank = "", 0
    for href, label in links:
        try:
            for candidate in [href, *_embedded_urls(href)]:
                url = _clean_url(candidate)
                rank = _link_rank(url, label, sender_site)
                if rank > best_rank:
                    best_url, best_rank = url, rank
        except ValueError:  # URL malformée (ex. crochets IPv6 invalides)
            continue
    return best_url


def _best_link(text_html: str, text_plain: str, sender_email: str = "") -> str:
    """Lien de l'offre : pris dans les <a href> du HTML (jamais dans le DOCTYPE ou les xmlns), sinon dans le texte brut."""
    sender_site = _site(sender_email.rsplit("@", 1)[-1]) if "@" in sender_email else ""
    anchors: list[tuple[str, str]] = []
    if text_html:
        parser = _AnchorParser()
        try:
            parser.feed(text_html)
            parser.close()
        except Exception:
            pass
        for href, label in parser.links:
            anchors.append((href, label))
            # Chiletrabajos affiche l'adresse de l'offre comme texte d'un lien court (su.php?h=…)
            shown = label.strip()
            if URL_RE.fullmatch(shown):
                anchors.append((shown, label))
    return _pick_link(anchors, sender_site) or _pick_link([(u, "") for u in URL_RE.findall(text_plain or "")], sender_site)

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


C1_CONTROL_RE = re.compile("[\x80-\x9f]")


def _fix_c1(text: str) -> str:
    """Les caractères de contrôle U+0080–U+009F sont en fait des tirets, apostrophes et guillemets Windows-1252
    mal décodés : texte annoncé en ISO-8859-1, ou U+0097 écrit tel quel en UTF-8 (Chiletrabajos)."""

    def to_cp1252(m: re.Match[str]) -> str:
        try:
            return m.group().encode("latin-1").decode("cp1252")
        except UnicodeDecodeError:  # 0x81, 0x8D, 0x8F, 0x90, 0x9D : aucun caractère, on les retire
            return ""

    return C1_CONTROL_RE.sub(to_cp1252, text)


def _decode_header(val: str | None) -> str:
    if not val:
        return ""
    # Même règle d'espacement que email.header.make_header (qui, lui, échoue sur un jeu de caractères inconnu) :
    # les morceaux gardent leurs espaces, et un espace est remis au passage texte brut ↔ mot encodé, perdu au repli de ligne.
    text, prev_encoded = "", None
    for chunk, enc in email.header.decode_header(val):
        piece = chunk.decode(enc or "utf-8", errors="replace") if isinstance(chunk, bytes) else chunk
        encoded = enc not in (None, "us-ascii")
        if text and piece and encoded != prev_encoded and not text[-1].isspace() and not piece[0].isspace():
            text += " "
        text += piece
        prev_encoded = encoded
    return _fix_c1(re.sub(r"[ \t\r\n]+", " ", text).strip())


def _extract_body(msg: email.message.Message, sender_email: str = "") -> tuple[str, str]:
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
            decoded = _fix_c1(payload.decode(charset, errors="replace"))
            if not decoded.strip():  # Chiletrabajos envoie une partie texte vide à côté du HTML
                continue
            if ctype == "text/plain" and not text_plain:
                text_plain = decoded
            elif ctype == "text/html" and not text_html:
                text_html = decoded
    else:
        payload = msg.get_payload(decode=True) or b""
        charset = msg.get_content_charset() or "utf-8"
        decoded = _fix_c1(payload.decode(charset, errors="replace"))
        if msg.get_content_type() == "text/html":
            text_html = decoded
        else:
            text_plain = decoded

    best_url = _best_link(text_html, text_plain, sender_email)
    body = clean_html(text_plain or HTML_NOISE_RE.sub(" ", text_html), limit=2500)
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
            body, best_url = _extract_body(msg, sender_email)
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
