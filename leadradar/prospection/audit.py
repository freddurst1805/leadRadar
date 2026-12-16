"""Diagnostic technique d'un site web, bibliothèque standard uniquement.

Une visite de la page d'accueil (deux ou trois requêtes au plus par site), comme le ferait un visiteur,
puis une liste de défauts classés par gravité. Chaque défaut porte un `code` stable : c'est lui que
`messages.py` traduit en phrase dans le message de prise de contact.
"""
from __future__ import annotations

import gzip
import io
import json
import logging
import os
import re
import socket
import ssl
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from datetime import date, datetime, timezone
from html import unescape
from typing import Any

log = logging.getLogger("leadradar.prospection.audit")

USER_AGENT = "Mozilla/5.0 (compatible; LeadRadar-SiteAudit/1.0)"
MAX_BYTES = 1_500_000
TIMEOUT = 12

# Gravité : 3 = visible par les visiteurs ou bloquant, 2 = sérieux, 1 = à améliorer.
SEVERITY_POINTS = {3: 4, 2: 2, 1: 1}

DEFECT_LABELS: dict[str, str] = {
    "unreachable": "Site injoignable",
    "http_error": "La page d'accueil renvoie une erreur",
    "cert_expired": "Certificat de sécurité expiré",
    "cert_mismatch": "Certificat qui ne correspond pas au nom du site",
    "cert_untrusted": "Certificat non reconnu par les navigateurs",
    "cert_expiring": "Certificat de sécurité bientôt expiré",
    "no_https": "Pas de connexion sécurisée (HTTPS)",
    "no_https_redirect": "La version non sécurisée reste accessible",
    "not_mobile": "Pas adapté aux téléphones",
    "php_errors": "Messages d'erreur visibles sur la page",
    "db_error": "Erreur de base de données affichée",
    "placeholder": "Page vide, par défaut ou en construction",
    "cms_outdated": "Système de gestion du site dépassé",
    "php_outdated": "Version de PHP qui n'est plus maintenue",
    "slow": "Site lent à répondre",
    "mixed_content": "Éléments non sécurisés sur une page sécurisée",
    "stale_copyright": "Pied de page figé depuis plusieurs années",
    "no_title": "Pas de titre de page",
    "no_description": "Pas de description pour Google",
    "social_only": "Pas de site à lui, seulement une page sur une plateforme",
}

# Adresses qui ne sont pas un vrai site : le commerce n'a qu'une page chez quelqu'un d'autre.
PLATFORM_HOSTS: dict[str, str] = {
    "facebook.com": "Facebook", "fb.com": "Facebook", "fb.me": "Facebook", "m.facebook.com": "Facebook",
    "instagram.com": "Instagram", "linktr.ee": "Linktree", "wa.me": "WhatsApp", "api.whatsapp.com": "WhatsApp",
    "booking.com": "Booking", "airbnb.com": "Airbnb", "airbnb.fr": "Airbnb", "airbnb.com.br": "Airbnb",
    "tripadvisor.com": "Tripadvisor", "tripadvisor.fr": "Tripadvisor", "tripadvisor.com.br": "Tripadvisor",
    "tripadvisor.cl": "Tripadvisor", "tripadvisor.es": "Tripadvisor",
    "youtube.com": "YouTube", "tiktok.com": "TikTok", "twitter.com": "X", "x.com": "X",
    "linkedin.com": "LinkedIn", "g.page": "Google", "goo.gl": "Google", "maps.app.goo.gl": "Google",
    "business.site": "Google", "sites.google.com": "Google Sites",
    "pagesjaunes.fr": "PagesJaunes", "thefork.com": "TheFork", "thefork.fr": "TheFork", "lafourchette.com": "TheFork",
    "ifood.com.br": "iFood", "doctolib.fr": "Doctolib", "planity.com": "Planity", "treatwell.fr": "Treatwell",
    "ubereats.com": "Uber Eats", "deliveroo.fr": "Deliveroo", "rappi.com.br": "Rappi", "rappi.cl": "Rappi",
    "hotels.com": "Hotels.com", "expedia.com": "Expedia", "expedia.fr": "Expedia", "decolar.com": "Decolar",
}

# Constructeurs de sites hébergés : la maintenance y est presque nulle, l'opportunité est moindre.
HOSTED_BUILDERS: list[tuple[str, str]] = [
    ("wixstatic.com", "Wix"), ("wix.com website builder", "Wix"), ("_wixCssImports", "Wix"),
    ("squarespace.com", "Squarespace"), ("static1.squarespace", "Squarespace"),
    ("cdn.shopify.com", "Shopify"), ("webflow.com", "Webflow"), ("website-files.com", "Webflow"),
    ("jimdo", "Jimdo"), ("jimstatic.com", "Jimdo"), ("weebly.com", "Weebly"),
    ("godaddy website builder", "GoDaddy"), ("wsimg.com", "GoDaddy"),
    ("e-monsite.com", "e-monsite"), ("sitew.com", "SiteW"), ("webnode", "Webnode"),
    ("hubspot", "HubSpot"), ("site123", "Site123"), ("strikingly", "Strikingly"),
]

# Fin du support de sécurité par branche de PHP (les branches plus anciennes sont toutes terminées).
PHP_EOL: dict[tuple[int, int], date] = {
    (8, 1): date(2025, 12, 31),
    (8, 2): date(2026, 12, 31),
    (8, 3): date(2027, 12, 31),
    (8, 4): date(2028, 12, 31),
    (8, 5): date(2029, 12, 31),
}

_META_RE = re.compile(r"<meta\b[^>]*>", re.I)
_ATTR_RE = re.compile(r"([a-zA-Z_:.-]+)\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s\"'>]+))")
_TITLE_RE = re.compile(r"<title\b[^>]*>(.*?)</title>", re.I | re.S)
_TAG_RE = re.compile(r"<[^>]+>")
_LINK_RE = re.compile(r"<a\b[^>]*?href\s*=\s*(?:\"([^\"]*)\"|'([^']*)')[^>]*>(.*?)</a>", re.I | re.S)
_EMAIL_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._%+-]{0,63}@[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*\.[a-zA-Z]{2,12}")
_PHP_ERR_RE = re.compile(
    r"(?:<b>)?(Fatal error|Parse error|Warning|Notice|Deprecated)(?:</b>)?\s*:\s.{0,300}?\bon line\s*(?:<b>)?\d+",
    re.I | re.S,
)
_COPY_RE = re.compile(
    r"(?:©|&copy;|&#169;|&#xa9;|\bcopyright\b)(?:\s|&nbsp;|\(c\))*[^<>\d]{0,40}?((?:19|20)\d{2})(?:\s*[-–—/]\s*((?:19|20)\d{2}))?",
    re.I,
)
_MIXED_RE = re.compile(r"\bsrc\s*=\s*[\"']http://[^\"']+", re.I)
_WP_VER_RES = [
    re.compile(r"wp-includes/css/dist/block-library/style(?:\.min)?\.css\?ver=(\d+\.\d+(?:\.\d+)?)", re.I),
    re.compile(r"wp-emoji-release\.min\.js\?ver=(\d+\.\d+(?:\.\d+)?)", re.I),
    re.compile(r"wp-includes/js/wp-embed(?:\.min)?\.js\?ver=(\d+\.\d+(?:\.\d+)?)", re.I),
]
_EMAIL_NOISE = (
    "example.", "exemple.", "ejemplo.", "exemplo.", "sentry", "wixpress", "@2x", "@3x",
    "domain.com", "domaine.com", "domaine.fr", "domaine.ch", "email.com",
    "yourdomain", "votredomaine", "votre-domaine", "mondomaine", "mon-domaine",
    "yourcompany", "company.com", "votre-entreprise", "votreentreprise", "mon-entreprise", "monentreprise",
    "entreprise.com", "entreprise.fr", "entreprise.ch", "societe.com", "societe.fr",
    "tudominio", "tuempresa", "seudominio", "suaempresa", "seuemail", "seunome",
    "utilisateur@", "nom@", "prenom", "nome@", "nombre@", "john.doe", "jane.doe", "dupont",
    "email@", "test@", "noreply", "no-reply", "donotreply",
    "godaddy", "schema.org", "w3.org", "core-js", "jquery", "bootstrap", "wordpress.org",
)
_PLACEHOLDER_ATTR_RE = re.compile(r"\bplaceholder\s*=\s*(?:\"[^\"]*\"|'[^']*')", re.I)
_ASSET_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".css", ".js", ".woff", ".woff2")
_CONTACT_HINTS = ("contact", "contato", "contacto", "fale-conosco", "faleconosco", "nous-contacter", "kontakt")
_LEGAL_HINTS = ("mentions-legales", "mentions_legales", "mentionslegales", "mentions légales", "legal", "impressum",
                "aviso-legal", "politica-de-privacidade", "quem-somos", "a-propos", "about", "sobre")
_PLACEHOLDER_HINTS = [
    "index of /", "it works!", "apache2 ubuntu default page", "apache2 debian default page", "welcome to nginx",
    "test page for the", "this domain is for sale", "domain is for sale", "ce domaine est à vendre",
    "domaine à vendre", "account suspended", "compte suspendu", "site en construction", "site en cours de construction",
    "under construction", "em construção", "en construcción", "coming soon", "bientôt disponible",
    "site en maintenance", "website is under maintenance", "default web site page", "page par défaut",
    "parked free", "buy this domain", "domínio à venda", "este domínio está à venda",
]
_DB_ERROR_HINTS = [
    "error establishing a database connection", "erreur lors de la connexion à la base de données",
    "erro ao estabelecer uma conexão com o banco de dados", "error al establecer una conexión con la base de datos",
    "sqlstate[", "mysql_connect()", "access denied for user",
]

_wp_latest_cache: dict[str, Any] = {"at": 0.0, "version": None}
_wp_latest_lock = threading.Lock()


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def normalize_url(raw: str) -> tuple[str, str]:
    """Retourne (adresse complète, nom d'hôte). Lève ValueError si l'adresse est inexploitable."""
    txt = (raw or "").strip().strip("<>\"'").replace("\\", "/")
    if not txt:
        raise ValueError("Adresse vide")
    if txt.lower().startswith("www.") or "://" not in txt:
        txt = "https://" + txt.lstrip("/")
    parsed = urllib.parse.urlsplit(txt)
    host = (parsed.hostname or "").lower().strip(".")
    if parsed.scheme not in ("http", "https") or "." not in host or " " in host:
        raise ValueError(f"Adresse invalide : {raw!r}")
    path = parsed.path or "/"
    url = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc.lower(), path, parsed.query, ""))
    return url, host


def host_key(host: str) -> str:
    """Nom d'hôte sans « www. », pour reconnaître deux fois le même site."""
    h = (host or "").lower().strip(".")
    return h[4:] if h.startswith("www.") else h


def platform_of(host: str) -> str | None:
    """Nom de la plateforme si l'adresse n'est qu'une page chez un tiers (Facebook, Booking…)."""
    h = host_key(host)
    for dom, label in PLATFORM_HOSTS.items():
        if h == dom or h.endswith("." + dom):
            return label
    return None


def site_key(url: str) -> str:
    """Clé d'unicité d'un prospect : le nom de domaine, ou l'adresse entière pour une page de plateforme
    (deux commerces sur Facebook partagent le domaine facebook.com mais restent deux prospects)."""
    parsed = urllib.parse.urlsplit(url)
    hk = host_key(parsed.hostname or "")
    if platform_of(hk):
        return (hk + parsed.path.rstrip("/")).lower()
    return hk


def latest_wordpress_version() -> str | None:
    """Version stable actuelle de WordPress (API officielle, gardée 24 h en mémoire)."""
    with _wp_latest_lock:
        age = time.time() - _wp_latest_cache["at"]
        # Une réponse connue vaut 24 h ; après un échec, on ne réessaie pas avant 10 minutes.
        if age < (86400 if _wp_latest_cache["version"] else 600):
            return _wp_latest_cache["version"]
        try:
            req = urllib.request.Request(
                "https://api.wordpress.org/core/version-check/1.7/", headers={"User-Agent": USER_AGENT}
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            version = str((data.get("offers") or [{}])[0].get("current") or "") or None
        except (OSError, ValueError, IndexError) as e:
            log.warning("Version WordPress actuelle indisponible : %s", e)
            version = None
        _wp_latest_cache.update(at=time.time(), version=version)
        return version


def _branch(version: str) -> tuple[int, int] | None:
    m = re.match(r"(\d+)\.(\d+)", version or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def _branches_behind(current: str, latest: str) -> int | None:
    """Nombre de versions majeures de retard pour WordPress (6.4 → 6.7 = 3 ; 5.9 → 6.0 = 1)."""
    a, b = _branch(current), _branch(latest)
    if not a or not b:
        return None
    return max(0, (b[0] * 10 + b[1]) - (a[0] * 10 + a[1]))


# --------------------------------------------------------------------------- Réseau

def _classify_cert_error(e: ssl.SSLCertVerificationError) -> str:
    """expired | mismatch | untrusted (auto-signé) | unverified.

    « unverified » = l'autorité du certificat est absente du magasin de ce PC (Windows ne les télécharge
    qu'à la demande, et Python ne déclenche pas ce téléchargement). Le certificat est presque toujours
    bon dans un navigateur : ce n'est PAS un défaut à signaler au prospect.
    """
    code = getattr(e, "verify_code", 0)
    msg = (getattr(e, "verify_message", "") or str(e)).lower()
    if code == 10 or "expired" in msg:
        return "expired"
    if code == 62 or "hostname" in msg or "doesn't match" in msg:
        return "mismatch"
    if code in (18, 19) or "self-signed" in msg or "self signed" in msg:
        return "untrusted"
    return "unverified"


def check_tls(host: str, timeout: int = 10) -> dict[str, Any]:
    """Vérifie le certificat comme un navigateur.

    `state` : ok | expired | mismatch | untrusted | unverified | none (pas de HTTPS du tout).
    """
    ctx = ssl.create_default_context()
    last: dict[str, Any] = {"state": "none", "days_left": None, "detail": ""}
    for attempt in range(2):  # un second essai : un délai dépassé isolé ne doit pas faire croire à l'absence de HTTPS
        try:
            with socket.create_connection((host, 443), timeout=timeout) as sock:
                with ctx.wrap_socket(sock, server_hostname=host) as tls:
                    cert = tls.getpeercert() or {}
            not_after = ssl.cert_time_to_seconds(cert["notAfter"]) if cert.get("notAfter") else None
            days_left = int((not_after - time.time()) // 86400) if not_after else None
            return {"state": "ok", "days_left": days_left, "detail": ""}
        except ssl.SSLCertVerificationError as e:
            return {"state": _classify_cert_error(e), "days_left": _days_left_unverified(host, timeout), "detail": str(e)}
        except ssl.SSLError as e:
            return {"state": "none", "days_left": None, "detail": f"Échec de la négociation sécurisée ({e.reason or e})"}
        except (TimeoutError, socket.timeout) as e:
            last = {"state": "none", "days_left": None, "detail": f"Port sécurisé : délai dépassé ({type(e).__name__})"}
        except OSError as e:
            return {"state": "none", "days_left": None, "detail": f"Port sécurisé injoignable ({type(e).__name__})"}
    return last


def _days_left_unverified(host: str, timeout: int) -> int | None:
    """Jours restants (négatif si expiré), lus sur le certificat sans le valider.

    La bibliothèque standard ne sait décoder un certificat non validé que par cette fonction interne :
    si elle disparaît un jour, on perd seulement le « depuis N jours », pas le défaut lui-même.
    """
    try:
        pem = ssl.get_server_certificate((host, 443), timeout=timeout)
        fd, path = tempfile.mkstemp(suffix=".pem")
        try:
            with os.fdopen(fd, "w") as fh:
                fh.write(pem)
            info = ssl._ssl._test_decode_cert(path)  # type: ignore[attr-defined]
        finally:
            os.unlink(path)
        not_after = ssl.cert_time_to_seconds(info["notAfter"])
        return int((not_after - time.time()) // 86400)
    except Exception:
        return None


class _Page:
    def __init__(self) -> None:
        self.status: int | None = None
        self.final_url: str = ""
        self.headers: dict[str, str] = {}
        self.html: str = ""
        self.ttfb_ms: int | None = None
        self.error: str = ""
        self.cert_state: str = ""  # renseigné quand l'échec vient du certificat (expired, mismatch…)


def fetch_page(url: str, verify: bool = True, timeout: int = TIMEOUT, _retry: bool = True) -> _Page:
    """Télécharge une page (redirections suivies). Ne lève jamais : l'erreur est dans `page.error`."""
    page = _Page()
    ctx = ssl.create_default_context()
    if not verify:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx))
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5",
            "Accept-Language": "fr,en;q=0.7,pt;q=0.6,es;q=0.5",
            "Accept-Encoding": "gzip, deflate",
        },
    )
    t0 = time.perf_counter()
    try:
        try:
            resp = opener.open(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            resp = e
        page.ttfb_ms = int((time.perf_counter() - t0) * 1000)
        page.status = int(getattr(resp, "status", None) or resp.getcode() or 0)
        page.final_url = resp.geturl() or url
        page.headers = {k.lower(): v for k, v in resp.headers.items()}
        raw = resp.read(MAX_BYTES)
        resp.close()
    except Exception as e:  # DNS, délai dépassé, connexion refusée, TLS…
        reason = getattr(e, "reason", e)
        if isinstance(reason, (TimeoutError, socket.timeout)) and _retry:
            return fetch_page(url, verify=verify, timeout=timeout, _retry=False)
        if isinstance(reason, ssl.SSLCertVerificationError):
            page.cert_state = _classify_cert_error(reason)
            if page.cert_state == "unverified" and verify:
                return fetch_page(url, verify=False, timeout=timeout, _retry=_retry)
        page.error = f"{type(reason).__name__}: {str(reason)[:160]}"
        return page

    enc = page.headers.get("content-encoding", "").lower()
    try:
        if "gzip" in enc:
            raw = gzip.GzipFile(fileobj=io.BytesIO(raw)).read(MAX_BYTES * 4)
        elif "deflate" in enc:
            try:
                raw = zlib.decompress(raw)
            except zlib.error:
                raw = zlib.decompress(raw, -zlib.MAX_WBITS)
    except (OSError, EOFError, zlib.error):
        pass  # contenu tronqué par MAX_BYTES : on garde ce qui est lisible

    charset = ""
    m = re.search(r"charset=([\w-]+)", page.headers.get("content-type", ""), re.I)
    if m:
        charset = m.group(1)
    else:
        m = re.search(rb"<meta[^>]+charset\s*=\s*[\"']?([\w-]+)", raw[:4000], re.I)
        if m:
            charset = m.group(1).decode("ascii", "ignore")
    try:
        page.html = raw.decode(charset or "utf-8", errors="replace")
    except LookupError:
        page.html = raw.decode("utf-8", errors="replace")
    return page


# --------------------------------------------------------------------------- Lecture du HTML

def _metas(html_text: str) -> list[dict[str, str]]:
    out = []
    for tag in _META_RE.findall(html_text[:400_000]):
        attrs = {}
        for name, v1, v2, v3 in _ATTR_RE.findall(tag):
            attrs[name.lower()] = unescape(v1 or v2 or v3)
        out.append(attrs)
    return out


def _meta_content(metas: list[dict[str, str]], name: str) -> str:
    for a in metas:
        if (a.get("name") or a.get("property") or "").lower() == name:
            return (a.get("content") or "").strip()
    return ""


def _text(fragment: str) -> str:
    return re.sub(r"\s+", " ", unescape(_TAG_RE.sub(" ", fragment or ""))).strip()


def detect_tech(html_text: str, headers: dict[str, str], metas: list[dict[str, str]]) -> dict[str, Any]:
    low = html_text.lower().replace("\\/", "/")
    generator = _meta_content(metas, "generator")
    gen_low = generator.lower()
    tech: dict[str, Any] = {"cms": "", "cms_version": "", "hosted": False, "php": "", "server": headers.get("server", "")[:60]}

    m = re.search(r"php/(\d+\.\d+(?:\.\d+)?)", headers.get("x-powered-by", ""), re.I)
    if m:
        tech["php"] = m.group(1)

    if gen_low.startswith("wordpress") or "/wp-content/" in low or "/wp-includes/" in low:
        tech["cms"] = "WordPress"
        m = re.match(r"wordpress\s+(\d+\.\d+(?:\.\d+)?)", gen_low)
        if m:
            tech["cms_version"] = m.group(1)
        else:
            for rx in _WP_VER_RES:
                m = rx.search(low)
                if m:
                    tech["cms_version"] = m.group(1)
                    break
        return tech

    for needle, label in HOSTED_BUILDERS:
        if needle in gen_low or needle in low:
            tech.update(cms=label, hosted=True)
            return tech

    if "joomla" in gen_low or "/media/jui/" in low or "/media/system/js/" in low:
        tech["cms"] = "Joomla"
        if "/media/jui/" in low:
            tech["cms_version"] = "3"
    elif gen_low.startswith("drupal") or "drupal-settings-json" in low or "/sites/default/files/" in low:
        tech["cms"] = "Drupal"
        m = re.match(r"drupal\s+(\d+)", gen_low)
        if m:
            tech["cms_version"] = m.group(1)
    elif "prestashop" in gen_low or "prestashop" in low[:200_000]:
        tech["cms"] = "PrestaShop"
    elif "typo3" in gen_low:
        tech["cms"] = "TYPO3"
    elif "spip" in gen_low:
        tech["cms"] = "SPIP"
    elif generator:
        tech["cms"] = generator[:40]
    return tech


def extract_contacts(html_text: str, base_url: str) -> dict[str, Any]:
    emails: list[str] = []
    phones: list[str] = []
    whatsapp: list[str] = []
    social: dict[str, str] = {}
    contact_page = ""
    legal_page = ""
    base_host = host_key(urllib.parse.urlsplit(base_url).hostname or "")

    for h1, h2, inner in _LINK_RE.findall(html_text[:900_000]):
        href = unescape(h1 or h2).strip()
        low = href.lower()
        if low.startswith("mailto:"):
            addr = urllib.parse.unquote(href[7:].split("?")[0]).strip()
            if addr:
                emails.append(addr)
            continue
        if low.startswith("tel:"):
            phones.append(urllib.parse.unquote(href[4:]).strip())
            continue
        if "wa.me/" in low or "api.whatsapp.com/send" in low or "web.whatsapp.com/send" in low:
            m = re.search(r"(?:wa\.me/|phone=)\+?(\d{8,15})", low)
            if m:
                whatsapp.append("+" + m.group(1))
            continue
        for dom, key in (("facebook.com", "facebook"), ("instagram.com", "instagram"), ("linkedin.com", "linkedin")):
            if dom in low and key not in social and "sharer" not in low and "/share" not in low:
                social[key] = href
        if low.startswith(("javascript:", "#")):
            continue
        absolute = urllib.parse.urljoin(base_url, href)
        if host_key(urllib.parse.urlsplit(absolute).hostname or "") != base_host:
            continue
        probe = (urllib.parse.unquote(urllib.parse.urlsplit(absolute).path) + " " + _text(inner)).lower()
        if not contact_page and any(h in probe for h in _CONTACT_HINTS):
            contact_page = absolute
        if not legal_page and any(h in probe for h in _LEGAL_HINTS):
            legal_page = absolute

    mailto_set: set[str] = {a.strip().strip(".").lower() for a in emails}
    stripped_html = _PLACEHOLDER_ATTR_RE.sub("", _TAG_RE.sub(" ", html_text[:900_000]))
    for addr in _EMAIL_RE.findall(unescape(stripped_html)):
        emails.append(addr)

    clean: list[str] = []
    for addr in emails:
        a = addr.strip().strip(".").lower()
        if not _EMAIL_RE.fullmatch(a) or a.endswith(_ASSET_EXT) or any(n in a for n in _EMAIL_NOISE):
            continue
        local, _, dom = a.partition("@")
        if a not in mailto_set and (len(local) > 36 or (len(local) > 28 and not any(ch in local for ch in "._-"))):
            continue
        if a not in clean:
            clean.append(a)
    if base_host and len(clean) > 1:
        clean.sort(key=lambda a: (0 if host_key(a.partition("@")[2]) == base_host else 1))
    return {
        "emails": clean[:5],
        "phones": list(dict.fromkeys(p for p in phones if p))[:4],
        "whatsapp": list(dict.fromkeys(whatsapp))[:3],
        "social": social,
        "contact_page": contact_page,
        "legal_page": legal_page,
    }


# --------------------------------------------------------------------------- Diagnostic complet

def _plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def _defect(code: str, severity: int, detail: str = "", **params: Any) -> dict[str, Any]:
    return {"code": code, "severity": severity, "label": DEFECT_LABELS[code], "detail": detail, "params": params}


def opportunity_score(defects: list[dict[str, Any]], hosted: bool = False) -> int:
    """Note de 0 à 10 : plus elle est haute, plus il y a de quoi proposer un service."""
    points = sum(SEVERITY_POINTS.get(int(d.get("severity", 1)), 1) for d in defects)
    if hosted:
        points = points / 2
    return int(max(0, min(10, round(points))))


def audit_site(raw_url: str, deep_contacts: bool = True) -> dict[str, Any]:
    """Diagnostique un site. Ne lève jamais : un site injoignable est un résultat comme un autre.

    `kind` : site | presence_only (page Facebook/Booking…) | dead | blocked (le site refuse les robots).
    """
    result: dict[str, Any] = {
        "url": raw_url, "final_url": "", "host": "", "checked_at": utcnow_iso(), "kind": "site",
        "status": None, "response_ms": None, "title": "", "description": "",
        "https": {"state": "unknown", "days_left": None}, "tech": {}, "defects": [], "notes": [],
        "contacts": {"emails": [], "phones": [], "whatsapp": [], "social": {}, "contact_page": "", "legal_page": ""},
        "platform": "", "opportunity": 0,
    }
    defects: list[dict[str, Any]] = result["defects"]

    try:
        url, host = normalize_url(raw_url)
    except ValueError as e:
        result.update(kind="dead")
        result["notes"].append(str(e))
        return result
    result.update(url=url, host=host)

    platform = platform_of(host)
    if platform:
        result.update(kind="presence_only", platform=platform, final_url=url)
        defects.append(_defect("social_only", 3, f"L'adresse connue est une page {platform}.", platform=platform))
        result["opportunity"] = 7
        return result

    try:
        socket.getaddrinfo(host, 443)
    except OSError:
        # Certains sites n'existent qu'avec « www. » (ou sans) : on essaie l'autre forme avant de conclure.
        alt = host[4:] if host.startswith("www.") else "www." + host
        try:
            socket.getaddrinfo(alt, 443)
            url = url.replace("://" + host, "://" + alt, 1)
            host = alt
            result.update(url=url, host=host)
        except OSError:
            host = ""
    if not host:
        result.update(kind="dead")
        defects.append(_defect("unreachable", 3, "Le nom de domaine ne répond plus (il a peut-être expiré)."))
        result["opportunity"] = opportunity_score(defects)
        return result

    tls = check_tls(host)
    result["https"] = {"state": tls["state"], "days_left": tls["days_left"]}
    https_url = urllib.parse.urlunsplit(("https", urllib.parse.urlsplit(url).netloc, urllib.parse.urlsplit(url).path, "", ""))
    http_url = "http" + https_url[5:]

    if tls["state"] == "none":
        page = fetch_page(http_url)
        if page.cert_state:
            # Le port sécurisé n'a pas répondu à la vérification, mais le site y redirige : le défaut est le certificat.
            tls = {"state": page.cert_state, "days_left": _days_left_unverified(host, 10), "detail": page.error}
            result["https"] = {"state": tls["state"], "days_left": tls["days_left"]}
            page = fetch_page(https_url, verify=False)
        elif not page.error and page.final_url.startswith("http://"):
            defects.append(_defect("no_https", 3, "Les navigateurs affichent « Non sécurisé » à côté de l'adresse."))
        elif not page.error:
            # La première vérification avait échoué (délai), mais la version sécurisée répond bel et bien.
            tls = {"state": "unverified", "days_left": _days_left_unverified(host, 10), "detail": ""}
            result["https"] = {"state": "unverified", "days_left": tls["days_left"]}
    else:
        page = fetch_page(https_url, verify=(tls["state"] == "ok"))
        if page.error:
            # La version sécurisée existe mais ne sert rien : on regarde si la version simple fonctionne.
            plain_first = fetch_page(http_url, verify=False)
            if not plain_first.error:
                page = plain_first
                if page.final_url.startswith("http://"):
                    defects.append(_defect("no_https", 3, "Les navigateurs affichent « Non sécurisé » à côté de l'adresse."))

    if tls["state"] == "expired":
        days = abs(tls["days_left"]) if tls["days_left"] is not None and tls["days_left"] < 0 else None
        detail = f"Expiré depuis {_plural(days, 'jour')}." if days else "Le certificat a expiré."
        defects.append(_defect("cert_expired", 3, detail + " Les visiteurs voient un avertissement plein écran.", days=days))
    elif tls["state"] == "mismatch":
        defects.append(_defect("cert_mismatch", 3, "Les visiteurs voient un avertissement de sécurité plein écran."))
    elif tls["state"] == "untrusted":
        defects.append(_defect("cert_untrusted", 3, "Certificat auto-signé : les visiteurs voient un avertissement de sécurité plein écran."))
    elif tls["state"] in ("ok", "unverified") and tls["days_left"] is not None and 0 <= tls["days_left"] <= 14:
        defects.append(_defect("cert_expiring", 2, f"Il expire dans {_plural(tls['days_left'], 'jour')}.", days=tls["days_left"]))
    if tls["state"] == "unverified":
        result["notes"].append("Certificat non vérifiable depuis ce PC (autorité absente du magasin Windows) : presque toujours bon dans un navigateur, donc non compté comme défaut.")

    if page.error and page.error.startswith(("RemoteDisconnected", "ConnectionResetError", "ConnectionAbortedError")):
        # Le serveur existe mais coupe la connexion : c'est une protection contre les robots, pas une panne.
        result.update(kind="blocked")
        result["notes"].append("Le site a coupé la connexion à la visite automatique : à vérifier à la main.")
        result["opportunity"] = opportunity_score(defects)
        return result

    if page.error:
        result.update(kind="dead")
        defects.append(_defect("unreachable", 3, f"Le serveur ne répond pas ({page.error})."))
        result["opportunity"] = opportunity_score(defects)
        return result

    result.update(status=page.status, final_url=page.final_url, response_ms=page.ttfb_ms)

    # Le site refuse les robots : rien de fiable à en dire, à regarder à la main.
    if page.status in (401, 403, 406, 429) or (page.status == 503 and "cloudflare" in page.headers.get("server", "").lower()):
        result.update(kind="blocked")
        result["notes"].append(f"Le site a refusé la visite automatique (code {page.status}) : à vérifier à la main.")
        result["opportunity"] = opportunity_score(defects)
        return result

    final_host = urllib.parse.urlsplit(page.final_url).hostname or host
    redirected_platform = platform_of(final_host)
    if redirected_platform:
        result.update(kind="presence_only", platform=redirected_platform)
        defects.append(_defect("social_only", 3, f"L'adresse renvoie vers une page {redirected_platform}.", platform=redirected_platform))
        result["opportunity"] = 7
        return result

    if page.status and page.status >= 400:
        defects.append(_defect("http_error", 3, f"Code d'erreur {page.status} dès la page d'accueil.", status=page.status))

    html_text = page.html
    low = html_text.lower()
    metas = _metas(html_text)
    tech = detect_tech(html_text, page.headers, metas)
    result["tech"] = tech

    m = _TITLE_RE.search(html_text[:200_000])
    result["title"] = _text(m.group(1))[:160] if m else ""
    result["description"] = (_meta_content(metas, "description") or _meta_content(metas, "og:description"))[:300]
    visible = _text(re.sub(r"<(script|style)\b.*?</\1>", " ", html_text[:600_000], flags=re.I | re.S))

    if any(h in low for h in _DB_ERROR_HINTS):
        defects.append(_defect("db_error", 3, "La page affiche une erreur de base de données à la place du contenu."))
    elif _PHP_ERR_RE.search(html_text[:600_000]):
        kind = _PHP_ERR_RE.search(html_text[:600_000]).group(1)
        defects.append(_defect("php_errors", 3, f"Un message technique « {kind} » s'affiche au milieu de la page."))

    hits = [h for h in _PLACEHOLDER_HINTS if h in low[:60_000]]
    if hits and len(visible) < 1500:
        defects.append(_defect("placeholder", 3, f"La page contient « {hits[0]} » et presque rien d'autre."))
    elif len(visible) < 40 and "<frameset" not in low and "<script" not in low and (page.status or 200) < 400:
        defects.append(_defect("placeholder", 3, "La page d'accueil est pratiquement vide."))

    if (page.status or 200) < 400 and not any(d["code"] in ("placeholder", "db_error") for d in defects):
        if not _meta_content(metas, "viewport"):
            defects.append(_defect("not_mobile", 3, "Sur un téléphone, la page s'affiche en tout petit et il faut zoomer."))
        if not result["title"]:
            defects.append(_defect("no_title", 1, "L'onglet du navigateur et Google n'ont aucun titre à afficher."))
        if not result["description"]:
            defects.append(_defect("no_description", 1, "Google choisit lui-même le texte affiché dans ses résultats."))

    # CMS dépassé
    if tech["cms"] == "WordPress" and tech["cms_version"]:
        latest = latest_wordpress_version()
        behind = _branches_behind(tech["cms_version"], latest) if latest else None
        tech["cms_latest"] = latest or ""
        if behind and behind >= 1:
            sev = 3 if behind >= 4 else 2
            defects.append(_defect(
                "cms_outdated", sev,
                f"WordPress {tech['cms_version']} alors que la version actuelle est la {latest} : les mises à jour ne sont plus faites.",
                cms="WordPress", version=tech["cms_version"], latest=latest,
            ))
    elif tech["cms"] == "Joomla" and tech["cms_version"] == "3":
        defects.append(_defect("cms_outdated", 2, "Joomla 3 n'est plus maintenu depuis août 2023.", cms="Joomla", version="3", latest=""))
    elif tech["cms"] == "Drupal" and tech["cms_version"] in ("6", "7", "8", "9"):
        defects.append(_defect(
            "cms_outdated", 2, f"Drupal {tech['cms_version']} n'est plus maintenu.",
            cms="Drupal", version=tech["cms_version"], latest="",
        ))

    if tech["php"]:
        br = _branch(tech["php"])
        eol = PHP_EOL.get(br) if br else None
        ended = (br is not None and br < (8, 1)) or (eol is not None and eol < date.today())
        if ended:
            sev = 3 if br and br < (7, 4) else 2
            defects.append(_defect(
                "php_outdated", sev, f"Le serveur tourne avec PHP {tech['php']}, qui ne reçoit plus de correctifs de sécurité.",
                version=tech["php"],
            ))

    if page.ttfb_ms is not None:
        if page.ttfb_ms >= 6000:
            defects.append(_defect("slow", 3, f"Le serveur met {page.ttfb_ms / 1000:.1f} s à répondre.", seconds=round(page.ttfb_ms / 1000, 1)))
        elif page.ttfb_ms >= 2500:
            defects.append(_defect("slow", 2, f"Le serveur met {page.ttfb_ms / 1000:.1f} s à répondre.", seconds=round(page.ttfb_ms / 1000, 1)))

    if page.final_url.startswith("https://"):
        mixed = len(_MIXED_RE.findall(html_text[:600_000]))
        if mixed:
            defects.append(_defect("mixed_content", 1, f"{_plural(mixed, 'image ou script')} sans connexion sécurisée dans la page.", count=mixed))
        if tls["state"] in ("ok", "unverified"):
            plain = fetch_page(http_url, timeout=8)
            if not plain.error and plain.final_url.startswith("http://") and (plain.status or 0) < 400:
                defects.append(_defect("no_https_redirect", 2, "En tapant l'adresse sans « https », on reste sur la version non sécurisée."))

    years = []
    for y1, y2 in _COPY_RE.findall(html_text[-200_000:]):
        years.append(int(y2 or y1))
    this_year = date.today().year
    years = [y for y in years if 1995 <= y <= this_year + 1]
    if years and max(years) <= this_year - 3:
        defects.append(_defect("stale_copyright", 1, f"Le bas de page affiche encore {max(years)}.", year=max(years)))

    contacts = extract_contacts(html_text, page.final_url)
    contacts["email_source_url"] = page.final_url if contacts["emails"] else ""
    if deep_contacts and not contacts["emails"]:
        for extra in (contacts["contact_page"], contacts["legal_page"]):
            if not extra:
                continue
            sub = fetch_page(extra, verify=(tls["state"] == "ok"), timeout=8)
            if sub.error:
                continue
            sub_url = sub.final_url or extra
            more = extract_contacts(sub.html, sub_url)
            for key in ("emails", "phones", "whatsapp"):
                contacts[key] = list(dict.fromkeys(contacts[key] + more[key]))[:5]
            if more["emails"] and not contacts["email_source_url"]:
                contacts["email_source_url"] = sub_url
            if contacts["emails"]:
                break
    result["contacts"] = contacts

    if tech.get("hosted"):
        result["notes"].append(f"Site construit avec {tech['cms']} : la maintenance y est incluse, l'opportunité est plutôt une refonte.")
    if any(d["code"] == "slow" for d in defects):
        result["notes"].append("Temps de réponse mesuré depuis ta connexion : il peut être meilleur pour un visiteur local, à revérifier avant d'en parler.")
    defects.sort(key=lambda d: -int(d["severity"]))
    result["opportunity"] = opportunity_score(defects, hosted=bool(tech.get("hosted")))
    return result
