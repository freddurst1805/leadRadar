"""Hygiène d'e-mails et délivrabilité (bibliothèque standard uniquement).

- Normalisation d'adresse e-mail et détection des domaines gratuits / jetables.
- Vérification DNS MX (requête RFC 1035 en UDP avec cache mémoire, repli `nslookup` si UDP 53 bloqué).
- Garde-fou « domaine abandonné » : repère quand un site mort ou vide d'un registre ne correspond plus
  au domaine utilisé dans l'e-mail du prospect (ou redirige ailleurs), pour éviter d'écrire au sujet
  d'une ancienne adresse.
"""
from __future__ import annotations

import random
import re
import socket
import struct
import subprocess
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from typing import Any, Callable

from .audit import host_key, platform_of

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_EMAIL_RE = re.compile(
    r"^[a-z0-9][a-z0-9._%+-]{0,63}@[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)
_DOMAIN_RE = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)

# Messageries grand public : on ne les traite pas comme le « site officiel » d'une entreprise,
# et une exclusion de domaine n'est pas proposée par défaut pour elles.
FREE_MAIL_DOMAINS: frozenset[str] = frozenset({
    "gmail.com", "googlemail.com", "yahoo.com", "yahoo.fr", "yahoo.com.br", "yahoo.es", "yahoo.pt", "yahoo.ca",
    "hotmail.com", "hotmail.fr", "hotmail.es", "hotmail.com.br", "outlook.com", "outlook.fr", "outlook.es",
    "outlook.com.br", "outlook.pt", "live.com", "live.fr", "live.cl", "live.be", "msn.com",
    "icloud.com", "me.com", "mac.com", "aol.com", "proton.me", "protonmail.com", "zoho.com", "mail.com", "yandex.com",
    "orange.fr", "wanadoo.fr", "free.fr", "sfr.fr", "neuf.fr", "laposte.net", "bbox.fr", "numericable.fr",
    "gmx.fr", "gmx.com", "gmx.ch", "gmx.net", "gmx.de", "web.de", "bluewin.ch", "hispeed.ch", "sunrise.ch", "vtxnet.ch",
    "skynet.be", "telenet.be", "proximus.be", "scarlet.be", "voo.be",
    "videotron.ca", "sympatico.ca", "bell.net", "rogers.com", "telus.net",
    "uol.com.br", "bol.com.br", "terra.com.br", "ig.com.br", "globo.com", "globomail.com", "r7.com", "zipmail.com.br",
    "sapo.pt", "clix.pt", "netcabo.pt", "iol.pt",
    "telefonica.net", "movistar.es", "vtr.net", "entelchile.net", "mi.cl",
})

DISPOSABLE_DOMAINS: frozenset[str] = frozenset({
    "mailinator.com", "guerrillamail.com", "guerrillamail.org", "yopmail.com", "yopmail.fr", "yopmail.net",
    "tempmail.com", "temp-mail.org", "10minutemail.com", "10minutemail.net", "trashmail.com", "trashmail.de",
    "throwawaymail.com", "sharklasers.com", "getnada.com", "dispostable.com", "mohmal.com", "fakeinbox.com",
    "maildrop.cc", "mintemail.com", "mytemp.email", "getairmail.com", "tempail.com", "emailondeck.com",
})

_DNS_SERVERS = ("1.1.1.1", "8.8.8.8", "9.9.9.9")
_MX_CACHE_TTL = 3600.0
_MX_ERROR_TTL = 180.0
_mx_cache: dict[str, tuple[float, str, list[str], str]] = {}
_mx_lock = threading.Lock()


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def normalize_email(raw: str) -> str:
    """Nettoie et valide une adresse e-mail. Retourne '' si invalide."""
    s = (raw or "").strip()
    if s.lower().startswith("mailto:"):
        s = s[7:].split("?", 1)[0]
    s = s.strip().strip("<>\"'(),;.").lower()
    if not s or len(s) > 254 or ".." in s:
        return ""
    if not _EMAIL_RE.fullmatch(s):
        return ""
    local, dom = s.rsplit("@", 1)
    if local.startswith(".") or local.endswith(".") or len(dom) > 253:
        return ""
    return s


def normalize_domain(raw: str) -> str:
    """Nettoie un nom de domaine ou une URL en hôte nu (sans www.). Retourne '' si invalide."""
    s = (raw or "").strip().strip("<>\"'(),;.")
    if not s:
        return ""
    if "://" in s:
        s = urllib.parse.urlsplit(s).hostname or ""
    elif "/" in s:
        s = s.split("/", 1)[0]
    if ":" in s:
        s = s.split(":", 1)[0]
    s = host_key(s)
    if not s or len(s) > 253 or not _DOMAIN_RE.fullmatch(s):
        return ""
    return s


def email_domain(email: str) -> str:
    norm = normalize_email(email)
    return norm.rsplit("@", 1)[1] if norm else ""


def is_free_mail(domain: str) -> bool:
    return host_key(domain) in FREE_MAIL_DOMAINS


def is_disposable(domain: str) -> bool:
    return host_key(domain) in DISPOSABLE_DOMAINS


# --------------------------------------------------------------------------- DNS MX (RFC 1035)

def _encode_qname(domain: str) -> bytes:
    parts = domain.strip(".").encode("idna").split(b".")
    out = bytearray()
    for p in parts:
        if not p or len(p) > 63:
            raise ValueError("Label DNS invalide")
        out.append(len(p))
        out.extend(p)
    out.append(0)
    return bytes(out)


def _read_name(buf: bytes, offset: int, depth: int = 0) -> tuple[str, int]:
    if depth > 12 or offset >= len(buf):
        raise ValueError("Nom DNS malformé")
    labels: list[str] = []
    pos = offset
    jumped = False
    end_pos = offset
    while pos < len(buf):
        length = buf[pos]
        if length == 0:
            if not jumped:
                end_pos = pos + 1
            break
        if (length & 0xC0) == 0xC0:
            if pos + 1 >= len(buf):
                raise ValueError("Pointeur DNS tronqué")
            ptr = ((length & 0x3F) << 8) | buf[pos + 1]
            if not jumped:
                end_pos = pos + 2
                jumped = True
            suffix, _ = _read_name(buf, ptr, depth + 1)
            if suffix:
                labels.append(suffix)
            break
        if length > 63 or pos + 1 + length > len(buf):
            raise ValueError("Segment DNS tronqué")
        labels.append(buf[pos + 1 : pos + 1 + length].decode("ascii", errors="replace").lower())
        pos += 1 + length
    else:
        raise ValueError("Fin de nom DNS absente")
    return ".".join(labels), end_pos


def _parse_mx_response(buf: bytes, txid: int) -> tuple[int, list[tuple[int, str]]]:
    if len(buf) < 12:
        raise ValueError("Réponse DNS trop courte")
    rid, flags, qdcount, ancount, _, _ = struct.unpack("!HHHHHH", buf[:12])
    if rid != txid:
        raise ValueError("Identifiant DNS inattendu")
    rcode = flags & 0x0F
    pos = 12
    for _ in range(qdcount):
        _, pos = _read_name(buf, pos)
        pos += 4
    records: list[tuple[int, str]] = []
    for _ in range(ancount):
        _, pos = _read_name(buf, pos)
        if pos + 10 > len(buf):
            break
        rtype, rclass, _ttl, rdlen = struct.unpack("!HHIH", buf[pos : pos + 10])
        pos += 10
        rdata_end = pos + rdlen
        if rtype == 15 and rclass == 1 and rdlen >= 3 and rdata_end <= len(buf):
            pref = struct.unpack("!H", buf[pos : pos + 2])[0]
            exchange, _ = _read_name(buf, pos + 2)
            records.append((pref, exchange.rstrip(".")))
        pos = rdata_end
    records.sort(key=lambda item: (item[0], item[1]))
    return rcode, records


def _query_mx_udp(domain: str, timeout: float) -> tuple[str, list[str], str]:
    """Interroge un résolveur DNS public en UDP. Lève OSError si tous échouent."""
    qname = _encode_qname(domain)
    last_err: Exception | None = None
    for server in _DNS_SERVERS:
        txid = random.randint(0, 65535)
        packet = struct.pack("!HHHHHH", txid, 0x0100, 1, 0, 0, 0) + qname + struct.pack("!HH", 15, 1)
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.settimeout(timeout)
                sock.sendto(packet, (server, 53))
                resp, _ = sock.recvfrom(4096)
            rcode, records = _parse_mx_response(resp, txid)
            if rcode == 3:
                return "no_mx", [], "Nom de domaine inexistant (NXDOMAIN)."
            if rcode != 0:
                last_err = OSError(f"DNS rcode {rcode} ({server})")
                continue
            if not records:
                return "no_mx", [], "Aucun serveur mail (MX) déclaré pour ce domaine."
            # RFC 7505 : un seul enregistrement « 0 . » signifie explicitement « n'accepte aucun e-mail ».
            non_empty = [ex for _, ex in records if ex]
            if not non_empty:
                return "no_mx", [], "Le domaine refuse explicitement les e-mails (MX nul)."
            return "ok", non_empty[:6], f"Serveur mail joignable ({non_empty[0]})."
        except (OSError, ValueError) as e:
            last_err = e
    raise OSError(str(last_err or "DNS indisponible"))


_NSLOOKUP_MX_RE = re.compile(r"mail exchanger\s*=\s*(?:(\d+)\s+)?([^\s,]+)", re.I)


def _query_mx_nslookup(domain: str, timeout: float) -> tuple[str, list[str], str]:
    """Repli si UDP 53 est filtré : utilise `nslookup -type=mx` avec le résolveur système."""
    try:
        res = subprocess.run(
            ["nslookup", "-type=mx", domain],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(2.0, timeout + 1.0),
            creationflags=NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError) as e:
        return "error", [], f"Vérification DNS impossible ({type(e).__name__})."
    out = (res.stdout or "") + "\n" + (res.stderr or "")
    low = out.lower()
    if "non-existent domain" in low or "nxdomain" in low or "domaine inexistant" in low:
        return "no_mx", [], "Nom de domaine inexistant (NXDOMAIN)."
    matches = []
    for m in _NSLOOKUP_MX_RE.finditer(out):
        pref = int(m.group(1) or 10)
        ex = m.group(2).strip().rstrip(".").lower()
        matches.append((pref, ex))
    if not matches:
        if "timed out" in low or "no response" in low or "servfail" in low:
            return "error", [], "Le serveur DNS n'a pas répondu à temps."
        return "no_mx", [], "Aucun serveur mail (MX) déclaré pour ce domaine."
    matches.sort(key=lambda item: (item[0], item[1]))
    hosts = [ex for _, ex in matches if ex]
    if not hosts:
        return "no_mx", [], "Le domaine refuse explicitement les e-mails (MX nul)."
    return "ok", hosts[:6], f"Serveur mail joignable ({hosts[0]})."


def lookup_mx(domain: str, timeout: float = 3.0) -> tuple[str, list[str], str]:
    """Retourne `(status, mx_hosts, detail)` avec cache mémoire par domaine."""
    dom = normalize_domain(domain)
    if not dom:
        return "invalid", [], "Nom de domaine invalide."
    now = time.time()
    with _mx_lock:
        hit = _mx_cache.get(dom)
        if hit and now < hit[0]:
            return hit[1], list(hit[2]), hit[3]
    try:
        status, hosts, detail = _query_mx_udp(dom, timeout)
    except OSError:
        status, hosts, detail = _query_mx_nslookup(dom, timeout)
    ttl = _MX_ERROR_TTL if status == "error" else _MX_CACHE_TTL
    with _mx_lock:
        _mx_cache[dom] = (now + ttl, status, list(hosts), detail)
    return status, hosts, detail


def check_email_mx(
    raw_email: str,
    *,
    timeout: float = 3.0,
    resolver: Callable[[str], tuple[str, list[str], str]] | None = None,
) -> dict[str, Any]:
    """Vérifie syntaxe, caractère jetable et enregistrement MX d'un e-mail."""
    checked_at = _now_iso()
    norm = normalize_email(raw_email)
    if not norm:
        return {
            "email": "", "domain": "", "status": "invalid", "mx": [],
            "free": False, "detail": "Adresse e-mail mal formée.", "checked_at": checked_at,
        }
    dom = norm.rsplit("@", 1)[1]
    if is_disposable(dom):
        return {
            "email": norm, "domain": dom, "status": "disposable", "mx": [],
            "free": True, "detail": f"Domaine d'adresse jetable ({dom}).", "checked_at": checked_at,
        }
    fn = resolver or (lambda d: lookup_mx(d, timeout=timeout))
    status, hosts, detail = fn(dom)
    return {
        "email": norm, "domain": dom, "status": status, "mx": hosts,
        "free": is_free_mail(dom), "detail": detail, "checked_at": checked_at,
    }


def clear_mx_cache() -> None:
    with _mx_lock:
        _mx_cache.clear()


# --------------------------------------------------------------------------- Garde-fou domaine abandonné


def _same_site(a: str, b: str) -> bool:
    """Vrai si deux hôtes représentent le même domaine (ou sous-domaine l'un de l'autre)."""
    ha, hb = host_key(a), host_key(b)
    if not ha or not hb:
        return True
    if ha == hb or ha.endswith("." + hb) or hb.endswith("." + ha):
        return True
    return False


_BROKEN_CODES = {"unreachable", "placeholder", "http_error"}


def detect_alternate_domain(
    host: str,
    kind: str,
    defects: list[dict[str, Any]],
    emails: list[str],
    final_url: str = "",
) -> dict[str, str] | None:
    """Détecte un risque d'ancien domaine abandonné (ex. fiche de registre pas à jour).

    Retourne un dict `{"kind", "reason", "candidate_domain", "candidate_url", "from_email"}` ou `None`.
    """
    site_host = host_key(host)
    if not site_host or platform_of(site_host):
        return None
    codes = {str(d.get("code") or "") for d in (defects or [])}
    broken = kind == "dead" or bool(codes & _BROKEN_CODES)

    # 1. Redirection vers un autre domaine propre (hors plateforme sociale/réservation).
    if final_url:
        fhost = host_key(urllib.parse.urlsplit(final_url).hostname or "")
        if fhost and not platform_of(fhost) and not _same_site(site_host, fhost):
            return {
                "kind": "redirect",
                "reason": f"L'adresse {site_host} redirige vers {fhost} : l'entreprise utilise probablement ce nouveau domaine.",
                "candidate_domain": fhost,
                "candidate_url": f"https://{fhost}/",
                "from_email": "",
            }

    if not broken:
        return None

    # 2. Site cassé/vide alors que l'e-mail du prospect utilise un autre domaine professionnel.
    for raw in emails or []:
        norm = normalize_email(raw)
        if not norm:
            continue
        edom = norm.rsplit("@", 1)[1]
        if is_free_mail(edom) or is_disposable(edom) or platform_of(edom):
            continue
        if not _same_site(site_host, edom):
            return {
                "kind": "email_domain",
                "reason": (
                    f"Le site {site_host} semble inactif ou vide, mais l'adresse {norm} utilise le domaine {edom}. "
                    "Vérifie si ce n'est pas leur vrai site actuel avant de signaler une panne."
                ),
                "candidate_domain": edom,
                "candidate_url": f"https://{edom}/",
                "from_email": norm,
            }

    # 3. Site cassé/vide sans domaine pro différent : prudence avant d'annoncer une panne.
    return {
        "kind": "check_google",
        "reason": (
            f"Le site {site_host} est injoignable, vide ou en erreur : il peut s'agir d'un ancien domaine "
            "resté dans le registre. Vérifie sur Google qu'ils n'ont pas migré vers une nouvelle adresse avant d'écrire."
        ),
        "candidate_domain": "",
        "candidate_url": "",
        "from_email": "",
    }
