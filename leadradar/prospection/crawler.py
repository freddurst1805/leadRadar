"""Crawl léger multi-pages (3 à 5 pages) et extraction de signaux métier (0 GPU).

Réutilise les utilitaires HTTP/HTML de `audit.py`. Ne stocke jamais le HTML brut :
uniquement un dossier condensé (~7 000 caractères max, adapté à un contexte LLM de 8k)
et une liste de signaux métier sourcés par URL et preuve.
"""
from __future__ import annotations

import re
import urllib.parse
from datetime import datetime, timezone
from typing import Any, Callable

from . import audit as audit_mod
from .playbooks import SIGNAL_META

_SKIP_EXT = (
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".ico", ".bmp", ".avif",
    ".css", ".js", ".mjs", ".map", ".woff", ".woff2", ".ttf", ".eot",
    ".pdf", ".zip", ".rar", ".7z", ".tar", ".gz", ".mp3", ".mp4", ".mov", ".avi", ".webm",
    ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".xml", ".json", ".rss", ".atom",
)

# Catégories de pages internes les plus utiles à lire pour comprendre l'activité réelle.
_PAGE_BUCKETS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("services", (
        "service", "prestation", "offre", "solution", "expertise", "savoir-faire", "metier",
        "tarif", "pricing", "chambre", "room", "quarto", "habitacion", "suite", "hebergement",
        "vin", "wine", "cuvee", "boutique", "shop", "loja", "tienda", "produit", "product",
        "carte", "menu", "cardapio", "realisation", "portfolio", "projet", "cas-client", "work", "nos-sites",
    )),
    ("about", (
        "a-propos", "apropos", "about", "equipe", "team", "qui-sommes", "histoire", "story",
        "sobre", "quem-somos", "nosotros", "agence", "agency", "domaine", "empresa", "presentation",
    )),
    ("contact", (
        "contact", "nous-contacter", "contato", "contacto", "fale-conosco", "reservation",
        "reserver", "reservas", "booking", "rdv", "rendez-vous", "agendar", "devis",
    )),
    ("careers", (
        "recrutement", "carriere", "career", "jobs", "rejoindre", "freelance", "vagas",
        "empleo", "mentions-legales", "mentions_legales", "legal", "aviso-legal", "impressum",
    )),
)

_BOOKING_ENGINES: tuple[tuple[str, str], ...] = (
    ("d-edge", "D-EDGE"), ("availpro", "Availpro"), ("mews.com", "Mews"), ("mews.li", "Mews"),
    ("cloudbeds", "Cloudbeds"), ("omnibees", "Omnibees"), ("siteminder", "SiteMinder"),
    ("littlehotelier", "Little Hotelier"), ("beds24", "Beds24"), ("elloha", "Elloha"),
    ("reservit", "Reservit"), ("amenitiz", "Amenitiz"), ("eviivo", "eviivo"),
    ("lodgify", "Lodgify"), ("resonline", "ResOnline"), ("motor-de-reservas", "Moteur de résa"),
    ("witbooking", "Witbooking"), ("mirai.com", "Mirai"), ("simplebooking", "SimpleBooking"),
    ("sabeeapp", "SabeeApp"), ("hsystem", "HSystem"), ("book.omnibees", "Omnibees"),
    ("direct-book.com", "SiteMinder"), ("thebookingbutton", "TheBookingButton"),
    ("fastbooking", "Fastbooking"), ("cubilis", "Cubilis"), ("roomracoon", "RoomRaccoon"),
    ("hotelrunner", "HotelRunner"), ("ezee", "eZee"), ("bookassist", "Bookassist"),
)

_OTA_PLATFORMS: tuple[tuple[str, str], ...] = (
    ("booking.com", "Booking"), ("airbnb.", "Airbnb"), ("expedia.", "Expedia"),
    ("tripadvisor.", "Tripadvisor"), ("hotels.com", "Hotels.com"), ("decolar.com", "Decolar"),
    ("thefork.", "TheFork"), ("lafourchette.", "TheFork"), ("ifood.com", "iFood"),
    ("ubereats.com", "Uber Eats"), ("deliveroo.", "Deliveroo"), ("rappi.", "Rappi"),
    ("agoda.com", "Agoda"), ("vrbo.com", "Vrbo"), ("abritel.fr", "Abritel"),
    ("getyourguide.", "GetYourGuide"), ("viator.com", "Viator"),
)

_RDV_PLATFORMS: tuple[tuple[str, str], ...] = (
    ("calendly.com", "Calendly"), ("cal.com/", "Cal.com"), ("doctolib.", "Doctolib"),
    ("planity.com", "Planity"), ("treatwell.", "Treatwell"), ("tidycal.com", "TidyCal"),
    ("simplybook.", "SimplyBook"), ("acuityscheduling", "Acuity"), ("mindbody", "Mindbody"),
    ("resalib.fr", "Resalib"), ("fresha.com", "Fresha"), ("setmore.com", "Setmore"),
    ("maiia.com", "Maiia"), ("qare.fr", "Qare"),
)

_ECOM_MARKERS: tuple[tuple[str, str], ...] = (
    ("wp-content/plugins/woocommerce", "WooCommerce"), ("wc-add-to-cart", "WooCommerce"), ("woocommerce-page", "WooCommerce"),
    ("var prestashop", "PrestaShop"), ("/modules/ps_", "PrestaShop"), ('content="prestashop', "PrestaShop"),
    ("cdn.shopify.com", "Shopify"), ("shopify.theme", "Shopify"),
    ("mage/cookies", "Magento"), ("text/x-magento-init", "Magento"),
    ("vteximg", "VTEX"), ("nuvemshop", "Nuvemshop"), ("tiendanube", "TiendaNube"),
    ("cdn11.bigcommerce.com", "BigCommerce"), ("route=checkout/cart", "OpenCart"),
    ("/bundles/sylius", "Sylius"),
)

_STACK_MARKERS: tuple[tuple[str, str], ...] = (
    ("wp-content/", "WordPress"), ("wp-includes/", "WordPress"),
    ("wp-content/plugins/elementor", "Elementor"), ("elementor-widget", "Elementor"),
    ("et-boc", "Divi"), ("wp-content/themes/divi", "Divi"),
    ("wp-content/plugins/js_composer", "WPBakery"), ("vc_row", "WPBakery"),
    ("_next/static", "Next.js"), ("__next_data__", "Next.js"), ("/_nuxt/", "Nuxt"),
    ("website-files.com", "Webflow"), ("data-wf-site", "Webflow"),
    ("drupalsettings", "Drupal"), ("/sites/default/files/", "Drupal"),
    ('content="joomla', "Joomla"), ("/media/system/js/", "Joomla"),
    ("wixstatic.com", "Wix"), ("static1.squarespace.com", "Squarespace"),
    ("sitepress-multilingual-cms", "WPML"), ("wpml-ls", "WPML"),
    ("wp-content/plugins/polylang", "Polylang"), ("cdn.weglot.com", "Weglot"),
)

_PDF_MENU_HINTS = ("menu", "carte", "cardapio", "cardápio", "tarif", "prix", "price", "brochure", "catalogue", "carta", "vin", "boisson", "drinks")
_PORTFOLIO_HINTS = ("realisation", "réalisation", "portfolio", "projet", "cas-client", "nos-clients", "case-stud", "work", "showcase", "trabalho")
_RECRUIT_HINTS = ("recrutement", "carriere", "carrière", "career", "jobs", "rejoindre", "freelance", "vagas", "empleo", "trabalhe")

_HREFLANG_RE = re.compile(r"<link\b[^>]*hreflang\s*=\s*[\"']([a-zA-Z]{2})(?:-[a-zA-Z0-9]+)?[\"']", re.I)
_HTML_LANG_RE = re.compile(r"<html\b[^>]*\blang\s*=\s*[\"']([a-zA-Z]{2})(?:-[a-zA-Z0-9]+)?[\"']", re.I)
_HEADING_RE = re.compile(r"<h([123])\b[^>]*>(.*?)</h\1>", re.I | re.S)
_STRIP_BLOCKS_RE = re.compile(r"<(script|style|noscript|svg|template|iframe)\b[^>]*>.*?</\1>", re.I | re.S)
_SCHEMA_TYPE_RE = re.compile(r'"@type"\s*:\s*"([A-Za-z0-9_]+)"')
_FORM_RE = re.compile(r"<form\b[^>]*>", re.I)
_LANG_PATH_RE = re.compile(r"^/(fr|en|es|pt|de|it|nl)(?:/|$)", re.I)

_MAX_PAGE_EXCERPT = 1700
_MAX_TOTAL_EXCERPT = 7200


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clean_text(html: str, limit: int) -> str:
    body = html
    m = re.search(r"<body\b[^>]*>(.*?)</body>", html, re.I | re.S)
    if m:
        body = m.group(1)
    body = _STRIP_BLOCKS_RE.sub(" ", body[:500_000])
    # Remplace les balises de bloc par un séparateur lisible pour éviter de coller deux phrases.
    body = re.sub(r"</?(?:p|div|li|br|h[1-6]|tr|section|article|header|footer)\b[^>]*>", "\n", body, flags=re.I)
    text = audit_mod._text(body.replace("\n", " || "))
    lines = [seg.strip() for seg in text.split("||") if len(seg.strip()) >= 3]
    # Déduplique les lignes consécutives identiques (menus répétés).
    dedup: list[str] = []
    seen_short: set[str] = set()
    for line in lines:
        if dedup and dedup[-1] == line:
            continue
        if len(line) <= 35:
            low = line.lower()
            if low in seen_short:
                continue
            seen_short.add(low)
        dedup.append(line)
    joined = "\n".join(dedup)
    if len(joined) > limit:
        joined = joined[:limit].rsplit(" ", 1)[0].rstrip() + "…"
    return joined


def _headings(html: str) -> list[str]:
    out: list[str] = []
    for _, inner in _HEADING_RE.findall(html[:300_000]):
        txt = audit_mod._text(inner)
        if 2 <= len(txt) <= 120 and txt not in out:
            out.append(txt)
        if len(out) >= 12:
            break
    return out


def _canon_url(raw: str, base_url: str) -> str:
    ab = urllib.parse.urljoin(base_url, raw.strip())
    sp = urllib.parse.urlsplit(ab)
    if sp.scheme not in ("http", "https") or not sp.hostname:
        return ""
    path = sp.path or "/"
    if len(path) > 1 and path.endswith("/"):
        path = path[:-1]
    return urllib.parse.urlunsplit((sp.scheme.lower(), sp.netloc.lower(), path, "", ""))


def _pick_internal_pages(html: str, base_url: str, max_extra: int) -> list[tuple[str, str]]:
    """Sélectionne jusqu'à `max_extra` pages internes à forte valeur (1 par rôle en priorité)."""
    base_host = audit_mod.host_key(urllib.parse.urlsplit(base_url).hostname or "")
    base_canon = _canon_url(base_url, base_url)
    buckets: dict[str, list[tuple[int, str]]] = {role: [] for role, _ in _PAGE_BUCKETS}
    seen: set[str] = {base_canon}

    for href1, href2, inner in audit_mod._LINK_RE.findall(html[:600_000]):
        href = (href1 or href2 or "").strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        url = _canon_url(href, base_url)
        if not url or url in seen:
            continue
        sp = urllib.parse.urlsplit(url)
        if audit_mod.host_key(sp.hostname or "") != base_host:
            continue
        low_path = urllib.parse.unquote(sp.path).lower()
        if any(low_path.endswith(ext) for ext in _SKIP_EXT):
            continue
        if len(low_path.split("/")) > 5:
            continue
        probe = f"{low_path} {audit_mod._text(inner).lower()}"
        for role, hints in _PAGE_BUCKETS:
            hits = sum(1 for h in hints if h in probe)
            if hits:
                # Préfère les URLs courtes (pages principales plutôt qu'articles profonds).
                score = hits * 10 - len(low_path) // 6
                buckets[role].append((score, url))
                break

    chosen: list[tuple[str, str]] = []
    # Un passage : meilleure page par rôle.
    for role, _ in _PAGE_BUCKETS:
        if len(chosen) >= max_extra:
            break
        cands = sorted(buckets[role], key=lambda item: -item[0])
        for _, url in cands:
            if url not in seen:
                seen.add(url)
                chosen.append((role, url))
                break
    # Second passage si des slots restent libres (ex. services + portfolio).
    if len(chosen) < max_extra:
        rest = [(score, role, url) for role, cands in buckets.items() for score, url in cands if url not in seen]
        for _, role, url in sorted(rest, key=lambda item: -item[0]):
            if len(chosen) >= max_extra:
                break
            if url in seen:
                continue
            seen.add(url)
            chosen.append((role, url))
    return chosen


def _signal(code: str, evidence: str, url: str = "") -> dict[str, str]:
    meta = SIGNAL_META.get(code) or {"label": code, "polarity": "info"}
    return {"code": code, "label": meta["label"], "polarity": meta["polarity"], "evidence": evidence[:200], "url": url[:300]}


def crawl_site(
    raw_url: str,
    *,
    max_pages: int = 5,
    timeout: int = 10,
    fetcher: Callable[[str], Any] | None = None,
    sector_hint: str = "",
) -> dict[str, Any]:
    """Crawle 1 à `max_pages` pages clés et extrait un dossier structuré + signaux métier."""
    result: dict[str, Any] = {
        "crawled_at": _now_iso(),
        "base_url": "",
        "pages": [],
        "languages": [],
        "signals": [],
        "tech": [],
        "contacts": {"emails": [], "email_source_url": "", "phones": [], "whatsapp": [], "social": {}},
        "stats": {"pages_fetched": 0, "total_chars": 0},
        "error": "",
    }
    try:
        url, _ = audit_mod.normalize_url(raw_url)
    except ValueError as e:
        result["error"] = str(e)
        return result

    def _get(u: str) -> Any:
        if fetcher is not None:
            return fetcher(u)
        page = audit_mod.fetch_page(u, timeout=timeout)
        if page.error and u.startswith("https://"):
            alt = audit_mod.fetch_page("http://" + u[8:], verify=False, timeout=timeout)
            if not alt.error:
                return alt
        return page

    home = _get(url)
    if home.error or (home.status and home.status >= 400):
        result["error"] = home.error or f"HTTP {home.status}"
        return result

    base_url = home.final_url or url
    result["base_url"] = base_url
    max_pages = max(1, min(6, int(max_pages)))
    targets: list[tuple[str, str]] = _pick_internal_pages(home.html, base_url, max_pages - 1) if max_pages > 1 else []

    fetched_pages: list[tuple[str, Any]] = [("home", home)]
    for role, target_url in targets:
        sub = _get(target_url)
        if sub.error or (sub.status and sub.status >= 400) or not sub.html:
            continue
        fetched_pages.append((role, sub))

    # Agrégation sur l'ensemble des pages visitées.
    langs: list[str] = []
    booking_found: dict[str, str] = {}
    ota_found: dict[str, str] = {}
    rdv_found: dict[str, str] = {}
    ecom_found: dict[str, str] = {}
    stack_found: set[str] = set()
    pdf_menus: list[tuple[str, str]] = []
    schema_types: list[str] = []
    has_form = False
    form_url = ""
    recruit_url = ""
    portfolio_url = ""
    emails: list[str] = []
    email_src = ""
    phones: list[str] = []
    whatsapp: list[str] = []
    social: dict[str, str] = {}
    total_chars = 0
    base_host = audit_mod.host_key(urllib.parse.urlsplit(base_url).hostname or "")

    for role, pg in fetched_pages:
        html = pg.html or ""
        low = html.lower()
        purl = pg.final_url or base_url

        m_title = audit_mod._TITLE_RE.search(html[:200_000])
        title = audit_mod._text(m_title.group(1))[:140] if m_title else ""
        budget = min(_MAX_PAGE_EXCERPT, max(400, _MAX_TOTAL_EXCERPT - total_chars))
        excerpt = _clean_text(html, budget) if total_chars < _MAX_TOTAL_EXCERPT else ""
        total_chars += len(excerpt)
        result["pages"].append({
            "role": role, "url": purl, "title": title, "headings": _headings(html), "excerpt": excerpt,
        })

        for lm in _HTML_LANG_RE.findall(html[:2000]):
            code = lm.lower()
            if code not in langs:
                langs.append(code)
        for lm in _HREFLANG_RE.findall(html[:80_000]):
            code = lm.lower()
            if code != "x" and code not in langs:
                langs.append(code)

        for needle, label in _BOOKING_ENGINES:
            if needle in low and label not in booking_found:
                booking_found[label] = purl
        for needle, label in _OTA_PLATFORMS:
            if needle in low and label not in ota_found:
                ota_found[label] = purl
        for needle, label in _RDV_PLATFORMS:
            if needle in low and label not in rdv_found:
                rdv_found[label] = purl
        for needle, label in _ECOM_MARKERS:
            if needle in low and label not in ecom_found:
                ecom_found[label] = purl
        for needle, label in _STACK_MARKERS:
            if needle in low:
                stack_found.add(label)

        if "application/ld+json" in low:
            for st in _SCHEMA_TYPE_RE.findall(html[:300_000]):
                if st not in schema_types:
                    schema_types.append(st)

        if not has_form and _FORM_RE.search(html[:300_000]):
            # Ignore les formulaires de recherche WordPress uniquement si aucune page contact.
            if role == "contact" or "email" in low or "message" in low or "textarea" in low:
                has_form = True
                form_url = purl

        for href1, href2, inner in audit_mod._LINK_RE.findall(html[:500_000]):
            href = (href1 or href2 or "").strip()
            if not href or href.startswith(("#", "javascript:")):
                continue
            ab = urllib.parse.urljoin(purl, href)
            sp = urllib.parse.urlsplit(ab)
            lp = urllib.parse.unquote(sp.path).lower()
            label_txt = audit_mod._text(inner).lower()
            if audit_mod.host_key(sp.hostname or "") == base_host:
                ml = _LANG_PATH_RE.match(lp)
                if ml:
                    lc = ml.group(1).lower()
                    if lc not in langs:
                        langs.append(lc)
                if not recruit_url and any(h in lp or h in label_txt for h in _RECRUIT_HINTS):
                    recruit_url = ab
                if not portfolio_url and any(h in lp or h in label_txt for h in _PORTFOLIO_HINTS):
                    portfolio_url = ab
            if lp.endswith(".pdf") and any(h in lp or h in label_txt for h in _PDF_MENU_HINTS):
                if len(pdf_menus) < 3 and all(ab != u for _, u in pdf_menus):
                    pdf_menus.append((audit_mod._text(inner)[:60] or lp.rsplit("/", 1)[-1], ab))

        c = audit_mod.extract_contacts(html, purl)
        for e in c["emails"]:
            if e not in emails:
                emails.append(e)
                if not email_src:
                    email_src = purl
        for ph in c["phones"]:
            if ph not in phones:
                phones.append(ph)
        for wa in c["whatsapp"]:
            if wa not in whatsapp:
                whatsapp.append(wa)
        for sk, sv in (c.get("social") or {}).items():
            social.setdefault(sk, sv)

    signals: list[dict[str, str]] = []
    if len(langs) >= 2:
        signals.append(_signal("multilingual", f"Langues détectées : {', '.join(l.upper() for l in langs[:6])}", base_url))
    elif len(langs) == 1:
        signals.append(_signal("no_multilingual", f"Une seule langue détectée ({langs[0].upper()})", base_url))

    if booking_found:
        names = ", ".join(list(booking_found)[:3])
        signals.append(_signal("direct_booking", f"Moteur détecté : {names}", next(iter(booking_found.values()))))
    if ota_found:
        names = ", ".join(list(ota_found)[:4])
        signals.append(_signal("ota_dependency", f"Liens vers : {names}", next(iter(ota_found.values()))))
    if ota_found and not booking_found and any(w in (sector_hint or "").lower() for w in ("hotel", "hôtel", "pousada", "touris", "camping", "chambre", "gite", "gîte", "resort", "hotellerie")):
        signals.append(_signal("no_direct_booking", "Présence de liens OTA sans moteur de réservation directe détecté", base_url))
    elif not booking_found and any(w in (sector_hint or "").lower() for w in ("hotel", "hôtel", "pousada", "hotellerie", "camping")):
        signals.append(_signal("no_direct_booking", "Aucun moteur de réservation directe reconnu sur les pages visitées", base_url))

    if ecom_found:
        names = ", ".join(list(ecom_found)[:3])
        signals.append(_signal("ecommerce", f"Solution détectée : {names}", next(iter(ecom_found.values()))))
    if rdv_found:
        names = ", ".join(list(rdv_found)[:3])
        signals.append(_signal("online_booking_rdv", f"Outil détecté : {names}", next(iter(rdv_found.values()))))
    if pdf_menus:
        label_pdf, url_pdf = pdf_menus[0]
        signals.append(_signal("pdf_menu", f"Document PDF détecté : {label_pdf}", url_pdf))
    if recruit_url:
        signals.append(_signal("recruit_page", "Page recrutement / carrière détectée", recruit_url))
    if portfolio_url:
        signals.append(_signal("case_studies", "Page réalisations / portfolio détectée", portfolio_url))
    if schema_types:
        signals.append(_signal("has_schema", f"Types JSON-LD : {', '.join(schema_types[:4])}", base_url))
    else:
        signals.append(_signal("no_schema", "Aucune balise JSON-LD Schema.org détectée", base_url))
    if has_form:
        signals.append(_signal("has_form", "Formulaire de contact / demande présent", form_url))
    else:
        signals.append(_signal("no_form", "Aucun formulaire de contact détecté sur les pages visitées", base_url))
    if whatsapp:
        signals.append(_signal("has_whatsapp", f"Lien WhatsApp ({whatsapp[0]})", base_url))

    result["languages"] = langs[:8]
    result["signals"] = signals
    result["tech"] = sorted(stack_found)[:15]
    if base_host and len(emails) > 1:
        _low_prio = ("support", "help", "sav", "info-client", "billing", "compta", "dpo", "privacy", "rgpd", "legal")
        emails.sort(key=lambda a: (
            0 if audit_mod.host_key(a.partition("@")[2]) == base_host else 1,
            1 if a.partition("@")[0] in _low_prio else 0,
        ))
    result["contacts"] = {
        "emails": emails[:8],
        "email_source_url": email_src,
        "phones": phones[:6],
        "whatsapp": whatsapp[:4],
        "social": social,
    }
    result["stats"] = {"pages_fetched": len(fetched_pages), "total_chars": total_chars}
    return result
