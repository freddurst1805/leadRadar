"""Envoi SMTP étalé, brouillons IMAP et veille réponses/rebonds/opt-out (bibliothèque standard).

- Fuseaux horaires calculés sans dépendance `tzdata` (fonctionne nativement sous Windows).
- E-mails texte brut uniquement (meilleure délivrabilité, aucun pixel de suivi).
- Lecture IMAP en mode `readonly=True` + `BODY.PEEK[]` : ne marque jamais tes e-mails comme lus.
"""
from __future__ import annotations

import email
import email.utils
import imaplib
import logging
import re
import smtplib
import ssl
import time
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from typing import Any

from ..imap_ingestor import _decode_header
from .deliverability import normalize_email

log = logging.getLogger("leadradar.prospection.mailer")


# --------------------------------------------------------------------------- Fuseaux horaires (sans tzdata)

def _nth_weekday(year: int, month: int, weekday: int, n: int) -> datetime:
    """`n > 0` : nième jour de semaine (0=lun..6=dim). `n == -1` : dernier du mois."""
    if n > 0:
        first = datetime(year, month, 1, tzinfo=timezone.utc)
        delta = (weekday - first.weekday()) % 7
        return first + timedelta(days=delta + (n - 1) * 7)
    nxt = datetime(year + (month // 12), (month % 12) + 1, 1, tzinfo=timezone.utc)
    last = nxt - timedelta(days=1)
    delta = (last.weekday() - weekday) % 7
    return last - timedelta(days=delta)


def _is_eu_dst(dt: datetime) -> bool:
    start = _nth_weekday(dt.year, 3, 6, -1).replace(hour=1)
    end = _nth_weekday(dt.year, 10, 6, -1).replace(hour=1)
    return start <= dt < end


def _is_na_dst(dt: datetime) -> bool:
    start = _nth_weekday(dt.year, 3, 6, 2).replace(hour=7)
    end = _nth_weekday(dt.year, 11, 6, 1).replace(hour=6)
    return start <= dt < end


def _is_cl_dst(dt: datetime) -> bool:
    # Chili : heure d'été de septembre (1er dim.) à avril (1er dim.).
    end_april = _nth_weekday(dt.year, 4, 6, 1).replace(hour=3)
    start_sept = _nth_weekday(dt.year, 9, 6, 1).replace(hour=4)
    return dt < end_april or dt >= start_sept


def tz_offset_hours(country: str, locale: str = "", dt_utc: datetime | None = None) -> int:
    """Décalage UTC approximatif (heures entières) du prospect."""
    dt = (dt_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    c = (country or "").strip().lower()
    loc = (locale or "").strip()
    if c in ("fr", "be", "ch", "es", "lu", "mc", "de", "it", "nl") or loc in ("fr-FR", "fr-BE", "fr-CH", "es-ES"):
        return 2 if _is_eu_dst(dt) else 1
    if c == "pt" or loc == "pt-PT" or c == "gb":
        return 1 if _is_eu_dst(dt) else 0
    if c in ("br", "ar", "uy") or loc == "pt-BR":
        return -3
    if c == "cl":
        return -3 if _is_cl_dst(dt) else -4
    if c == "ca" or loc == "fr-CA":
        return -4 if _is_na_dst(dt) else -5
    if c in ("co", "pe", "ec", "pa"):
        return -5
    if c == "mx":
        return -6
    if loc == "es-LATAM":
        return -4
    return 1


def is_business_hours(
    country: str,
    locale: str = "",
    dt_utc: datetime | None = None,
    *,
    hour_start: int = 9,
    hour_end: int = 17,
    weekdays_only: bool = True,
) -> bool:
    dt = (dt_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    local = dt + timedelta(hours=tz_offset_hours(country, locale, dt))
    if weekdays_only and local.weekday() >= 5:
        return False
    return hour_start <= local.hour < hour_end


def next_business_slot(
    country: str,
    locale: str = "",
    after_utc: datetime | None = None,
    *,
    hour_start: int = 9,
    hour_end: int = 17,
    weekdays_only: bool = True,
) -> datetime:
    """Retourne le prochain créneau UTC situé dans les heures ouvrées du prospect."""
    cur = (after_utc or datetime.now(timezone.utc)).astimezone(timezone.utc).replace(second=0, microsecond=0)
    if is_business_hours(country, locale, cur, hour_start=hour_start, hour_end=hour_end, weekdays_only=weekdays_only):
        return cur
    for _ in range(10):
        off = tz_offset_hours(country, locale, cur)
        local = cur + timedelta(hours=off)
        if weekdays_only and local.weekday() >= 5:
            local = (local + timedelta(days=1)).replace(hour=hour_start, minute=0)
        elif local.hour < hour_start:
            local = local.replace(hour=hour_start, minute=0)
        else:
            local = (local + timedelta(days=1)).replace(hour=hour_start, minute=0)
        cur = local - timedelta(hours=off)
        if is_business_hours(country, locale, cur, hour_start=hour_start, hour_end=hour_end, weekdays_only=weekdays_only):
            return cur
    return cur


# --------------------------------------------------------------------------- Construction MIME

def build_email_message(
    *,
    from_name: str,
    from_email: str,
    to_email: str,
    subject: str,
    body: str,
    in_reply_to: str = "",
) -> EmailMessage:
    clean_from = normalize_email(from_email)
    clean_to = normalize_email(to_email)
    if not clean_from:
        raise ValueError("Adresse d'expéditeur invalide.")
    if not clean_to:
        raise ValueError("Adresse de destinataire invalide.")
    domain = clean_from.rsplit("@", 1)[1]
    msg = EmailMessage()
    msg["From"] = email.utils.formataddr(((from_name or "").strip(), clean_from))
    msg["To"] = clean_to
    msg["Subject"] = (subject or "").replace("\r", " ").replace("\n", " ").strip() or "(sans objet)"
    msg["Date"] = email.utils.formatdate(usegmt=True)
    msg["Message-ID"] = email.utils.make_msgid(domain=domain)
    if in_reply_to:
        ref = in_reply_to.strip()
        if not ref.startswith("<"):
            ref = f"<{ref}>"
        msg["In-Reply-To"] = ref
        msg["References"] = ref
    msg.set_content((body or "").strip() + "\n", subtype="plain", charset="utf-8")
    return msg


# --------------------------------------------------------------------------- SMTP & IMAP

_LIST_NAME_RE = re.compile(r'\((?P<flags>[^)]*)\)\s+"?(?P<delim>[^"\s]+|NIL)"?\s+(?P<name>.+)$')


def _parse_imap_folders(raw_list: list[Any]) -> list[str]:
    names: list[str] = []
    for item in raw_list or []:
        line = item.decode("utf-8", errors="replace") if isinstance(item, (bytes, bytearray)) else str(item)
        m = _LIST_NAME_RE.match(line.strip())
        if not m:
            continue
        name = m.group("name").strip()
        if name.startswith('"') and name.endswith('"'):
            name = name[1:-1]
        if name:
            names.append(name)
    return names


def _resolve_folder(imap: imaplib.IMAP4_SSL, wanted: str) -> str:
    """Adapte `INBOX/Drafts` ↔ `INBOX.Drafts` selon le délimiteur réel du serveur (ex. Dovecot)."""
    w = (wanted or "INBOX/Drafts").strip()
    try:
        typ, data = imap.list()
        if typ == "OK" and data:
            folders = _parse_imap_folders(data)
            if w in folders:
                return w
            norm_w = w.replace(".", "/").lower()
            for f in folders:
                if f.replace(".", "/").lower() == norm_w:
                    return f
            tail = norm_w.rsplit("/", 1)[-1]
            for f in folders:
                if f.replace(".", "/").lower().rsplit("/", 1)[-1] == tail:
                    return f
    except Exception:
        pass
    return w


def _open_imap(mail_cfg: dict[str, Any], timeout: int = 15) -> imaplib.IMAP4_SSL:
    host = str(mail_cfg.get("mail_imap_host") or "").strip()
    port = int(mail_cfg.get("mail_imap_port") or 993)
    user = str(mail_cfg.get("mail_username") or "").strip()
    pwd = str(mail_cfg.get("mail_password") or "")
    if not host or not user or not pwd:
        raise ValueError("Configuration IMAP incomplète (hôte, identifiant et mot de passe requis).")
    ctx = ssl.create_default_context()
    imap = imaplib.IMAP4_SSL(host, port, ssl_context=ctx, timeout=timeout)
    imap.login(user, pwd)
    return imap


def test_connection(mail_cfg: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"smtp_ok": False, "smtp_detail": "", "imap_ok": False, "imap_detail": "", "folders": []}
    host = str(mail_cfg.get("mail_smtp_host") or "").strip()
    port = int(mail_cfg.get("mail_smtp_port") or 465)
    user = str(mail_cfg.get("mail_username") or "").strip()
    pwd = str(mail_cfg.get("mail_password") or "")
    if not host or not user or not pwd:
        out["smtp_detail"] = "Hôte, identifiant ou mot de passe manquant."
    else:
        try:
            ctx = ssl.create_default_context()
            if port == 465:
                with smtplib.SMTP_SSL(host, port, timeout=15, context=ctx) as s:
                    s.login(user, pwd)
            else:
                with smtplib.SMTP(host, port, timeout=15) as s:
                    s.starttls(context=ctx)
                    s.login(user, pwd)
            out["smtp_ok"] = True
            out["smtp_detail"] = f"Connexion SMTP réussie ({host}:{port})."
        except Exception as e:
            out["smtp_detail"] = f"Échec SMTP : {type(e).__name__}: {e}"

    try:
        imap = _open_imap(mail_cfg, timeout=15)
        try:
            typ, data = imap.list()
            folders = _parse_imap_folders(data) if typ == "OK" else []
            drafts = _resolve_folder(imap, str(mail_cfg.get("mail_drafts_folder") or "INBOX/Drafts"))
            sent = _resolve_folder(imap, str(mail_cfg.get("mail_sent_folder") or "INBOX/Sent"))
            out["imap_ok"] = True
            out["folders"] = folders[:40]
            out["imap_detail"] = f"Connexion IMAP réussie ({mail_cfg.get('mail_imap_host')}:{mail_cfg.get('mail_imap_port')}) · Brouillons : {drafts} · Envoyés : {sent}."
        finally:
            try:
                imap.logout()
            except Exception:
                pass
    except Exception as e:
        out["imap_detail"] = f"Échec IMAP : {type(e).__name__}: {e}"
    return out


def send_smtp(mail_cfg: dict[str, Any], msg: EmailMessage) -> tuple[bool, str, str]:
    """Envoie le message via SMTP, puis copie dans le dossier Envoyés en best-effort."""
    host = str(mail_cfg.get("mail_smtp_host") or "").strip()
    port = int(mail_cfg.get("mail_smtp_port") or 465)
    user = str(mail_cfg.get("mail_username") or "").strip()
    pwd = str(mail_cfg.get("mail_password") or "")
    if not host or not user or not pwd:
        return False, "", "Configuration SMTP incomplète."
    msg_id = str(msg.get("Message-ID") or "").strip()
    try:
        ctx = ssl.create_default_context()
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=20, context=ctx) as s:
                s.login(user, pwd)
                s.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=20) as s:
                s.starttls(context=ctx)
                s.login(user, pwd)
                s.send_message(msg)
    except Exception as e:
        return False, "", f"{type(e).__name__}: {e}"

    # Copie dans le dossier Envoyés pour que Thunderbird affiche l'envoi (ne fait jamais échouer l'envoi).
    sent_folder = str(mail_cfg.get("mail_sent_folder") or "").strip()
    if sent_folder and mail_cfg.get("mail_imap_host"):
        try:
            imap = _open_imap(mail_cfg, timeout=12)
            try:
                folder = _resolve_folder(imap, sent_folder)
                imap.append(folder, r"(\Seen)", imaplib.Time2Internaldate(time.time()), msg.as_bytes())
            finally:
                try:
                    imap.logout()
                except Exception:
                    pass
        except Exception as e:
            log.warning("Copie dans le dossier Envoyés impossible (e-mail bien envoyé) : %s", e)
    return True, msg_id, ""


def save_imap_draft(mail_cfg: dict[str, Any], msg: EmailMessage) -> tuple[bool, str, str]:
    """Dépose le message dans le dossier Brouillons IMAP (visible dans Thunderbird)."""
    msg_id = str(msg.get("Message-ID") or "").strip()
    try:
        imap = _open_imap(mail_cfg, timeout=15)
        try:
            folder = _resolve_folder(imap, str(mail_cfg.get("mail_drafts_folder") or "INBOX/Drafts"))
            typ, resp = imap.append(folder, r"(\Draft \Seen)", imaplib.Time2Internaldate(time.time()), msg.as_bytes())
            if typ != "OK":
                return False, "", f"IMAP APPEND refusé ({resp})"
        finally:
            try:
                imap.logout()
            except Exception:
                pass
        return True, msg_id, ""
    except Exception as e:
        return False, "", f"{type(e).__name__}: {e}"


# --------------------------------------------------------------------------- Veille IMAP (réponses / rebonds / opt-out)

_BOUNCE_SENDER_RE = re.compile(r"(mailer-daemon|postmaster|mail-delivery|bounce|noreply-dmarc)@", re.I)
_BOUNCE_SUBJECT_RE = re.compile(
    r"(undelivered|undeliverable|delivery status notification|mail delivery failed|returned mail|failure notice|"
    r"adresse introuvable|user unknown|mailbox unavailable|550\s|554\s|5\.1\.1|5\.4\.4|5\.7\.1|falha na entrega|no se pudo entregar)",
    re.I,
)
_FINAL_RECIP_RE = re.compile(r"(?:Final|Original)-Recipient\s*:\s*[^;\r\n]*;\s*([^\s<>\"'\r\n]+)", re.I)
_ANY_EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,12}")
_OOO_SUBJECT_RE = re.compile(
    r"(out of office|automatic reply|auto[- ]?reply|r[ée]ponse automatique|absence du bureau|automatische antwort|"
    r"resposta autom[áa]tica|respuesta autom[áa]tica|absent(?:e)? du|f[ée]rias|vacaciones|cong[ée]s)",
    re.I,
)
_QUOTE_SPLIT_RE = re.compile(
    r"(?m)^(On .+ wrote:|Le .+ a [ée]crit\s*:|Em .+ escreveu\s*:|El .+ escribi[óo]\s*:|From:\s|De\s*:\s|-{4,}\s*Original Message)",
    re.I,
)
_OPTOUT_SHORT_RE = re.compile(
    r"^\s*(?:non|no|n[ãa]o|stop|unsubscribe|d[ée]sinscription|d[ée]sabonner|desinscrire|desabonner|"
    r"baja|descadastrar|remover|retirer|pas int[ée]ress[ée]s?|no me interesa|"
    r"n[ãa]o tenho interesse|not interested|remove me|do not contact|ne plus m['’][ée]crire|"
    r"ne m['’][ée]crivez plus)(?:[\s,]+(?:merci|thanks|thank you|gracias|obrigad[oa]))?\b[\s.!?,;:]*$",
    re.I,
)
_OPTOUT_PHRASE_RE = re.compile(
    r"(unsubscribe|d[ée]sinscri|d[ée]sabonn|ne plus me contacter|ne plus m['’][ée]crire|ne m['’][ée]crivez plus|"
    r"retire[zr]?[- ]moi|supprime[zr]?[- ]moi|do not contact|remove me from|n[ãa]o quero receber|"
    r"n[ãa]o me envie|descadastrar|no deseo recibir|dar de baja|no me escriba)",
    re.I,
)


def _strip_quoted(body: str) -> str:
    txt = (body or "").replace("\r\n", "\n").strip()
    m = _QUOTE_SPLIT_RE.search(txt)
    if m:
        txt = txt[: m.start()]
    lines = [ln.strip() for ln in txt.splitlines() if not ln.lstrip().startswith(">")]
    return "\n".join(ln for ln in lines if ln).strip()


def _plain_body(msg: email.message.Message) -> str:
    if msg.is_multipart():
        parts: list[str] = []
        for part in msg.walk():
            ctype = (part.get_content_type() or "").lower()
            if ctype in ("text/plain", "message/delivery-status"):
                raw = part.get_payload(decode=True)
                if raw:
                    charset = part.get_content_charset() or "utf-8"
                    parts.append(raw.decode(charset, errors="replace"))
        if parts:
            return "\n".join(parts)
    raw = msg.get_payload(decode=True)
    if not raw:
        return ""
    charset = msg.get_content_charset() or "utf-8"
    return raw.decode(charset, errors="replace")


def classify_inbound(
    *,
    sender: str,
    subject: str,
    body: str,
    content_type: str = "",
    auto_submitted: str = "",
    precedence: str = "",
    in_reply_to: str = "",
    references: str = "",
    known_emails: set[str],
    known_msgids: set[str],
) -> dict[str, Any] | None:
    """Classe un e-mail entrant : `bounced`, `opt_out`, `replied`, ou `None` (à ignorer)."""
    sender_norm = normalize_email(email.utils.parseaddr(sender)[1] or sender)
    subj = (subject or "").strip()
    ctype = (content_type or "").lower()

    # 1. Rebond (DSN / Mailer-Daemon)
    is_bounce = (
        bool(_BOUNCE_SENDER_RE.search(sender_norm))
        or ("multipart/report" in ctype and "delivery-status" in body.lower())
        or bool(_BOUNCE_SUBJECT_RE.search(subj))
    )
    if is_bounce:
        target = ""
        m = _FINAL_RECIP_RE.search(body)
        if m:
            cand = normalize_email(m.group(1))
            if cand in known_emails:
                target = cand
        if not target:
            for cand_raw in _ANY_EMAIL_RE.findall(body):
                cand = normalize_email(cand_raw)
                if cand in known_emails:
                    target = cand
                    break
        if target:
            return {"kind": "bounced", "email": target, "matched_msgid": "", "detail": (subj or "Rebond serveur")[:200]}
        return None

    # 2. Ignore les réponses automatiques d'absence (OOO).
    auto_low = (auto_submitted or "").strip().lower()
    prec_low = (precedence or "").strip().lower()
    if (auto_low and auto_low != "no") or prec_low in ("bulk", "auto_reply", "junk") or _OOO_SUBJECT_RE.search(subj):
        return None

    # 3. Correspondance par expéditeur ou par en-tête In-Reply-To / References.
    ref_ids = [r.strip("<>").lower() for r in re.findall(r"<[^>]+>|[^\s]+", f"{in_reply_to} {references}")]
    matched_msgid = next((rid for rid in ref_ids if rid in known_msgids), "")
    matched_email = sender_norm if sender_norm in known_emails else ""
    if not matched_email and not matched_msgid:
        return None

    top = _strip_quoted(body)
    first_lines = [ln for ln in top.splitlines() if ln][:3]
    snippet = " ".join(first_lines)[:180]
    head = top[:350]

    # 4. Opt-out / refus explicite (uniquement sur le texte non cité !).
    if any(_OPTOUT_SHORT_RE.match(ln) for ln in first_lines[:2]) or _OPTOUT_PHRASE_RE.search(head):
        return {
            "kind": "opt_out",
            "email": matched_email or sender_norm,
            "matched_msgid": matched_msgid,
            "detail": snippet or subj[:180] or "Demande de désinscription",
        }

    return {
        "kind": "replied",
        "email": matched_email or sender_norm,
        "matched_msgid": matched_msgid,
        "detail": f"{subj} — {snippet}".strip(" —")[:200],
    }


def scan_imap_replies(
    mail_cfg: dict[str, Any],
    known_emails: set[str],
    known_msgids: set[str],
    *,
    since_days: int = 14,
    max_messages: int = 200,
) -> list[dict[str, Any]]:
    """Scanne INBOX en lecture seule (ne marque rien comme lu) et retourne les événements détectés."""
    if not known_emails and not known_msgids:
        return []
    own = normalize_email(str(mail_cfg.get("mail_from_email") or mail_cfg.get("mail_username") or ""))
    since_str = (datetime.now(timezone.utc) - timedelta(days=max(1, int(since_days)))).strftime("%d-%b-%Y")
    events: list[dict[str, Any]] = []
    imap = _open_imap(mail_cfg, timeout=20)
    try:
        typ, _ = imap.select("INBOX", readonly=True)
        if typ != "OK":
            return []
        typ, data = imap.search(None, "SINCE", since_str)
        if typ != "OK" or not data or not data[0]:
            return []
        uids = data[0].split()[-max_messages:]
        for uid in reversed(uids):
            typ, fetched = imap.fetch(uid, "(BODY.PEEK[])")
            if typ != "OK" or not fetched:
                continue
            raw_bytes = None
            for part in fetched:
                if isinstance(part, tuple) and isinstance(part[1], (bytes, bytearray)):
                    raw_bytes = part[1]
                    break
            if not raw_bytes:
                continue
            msg = email.message_from_bytes(raw_bytes)
            sender = _decode_header(msg.get("From") or "")
            if own and normalize_email(email.utils.parseaddr(sender)[1] or sender) == own:
                continue
            ev = classify_inbound(
                sender=sender,
                subject=_decode_header(msg.get("Subject") or ""),
                body=_plain_body(msg),
                content_type=msg.get("Content-Type") or "",
                auto_submitted=msg.get("Auto-Submitted") or "",
                precedence=msg.get("Precedence") or "",
                in_reply_to=msg.get("In-Reply-To") or "",
                references=msg.get("References") or "",
                known_emails=known_emails,
                known_msgids=known_msgids,
            )
            if ev:
                events.append(ev)
    finally:
        try:
            imap.logout()
        except Exception:
            pass
    return events
