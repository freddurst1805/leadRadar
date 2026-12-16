"""Agences web en France : registre officiel des entreprises, puis le site de chaque agence.

1. Le registre (API publique « Recherche d'entreprises », données Sirene et RNE, sans clé) donne les
   entreprises actives d'un département dans les codes d'activité où s'inscrivent les agences web,
   avec leur effectif. On écarte celles qui se sont opposées à la prospection commerciale au registre,
   les entreprises individuelles et celles qui n'ont pas de salarié (sauf demande contraire).
2. Le registre ne connaît pas les sites. On essaie les noms de domaine tirés du nom de l'entreprise
   (keopz.fr, keopz.com…) et on ne garde un site que si son numéro SIREN y figure (page d'accueil ou
   mentions légales), ou, à défaut, si le nom de l'entreprise est dans le titre du site et qu'aucun autre
   numéro SIREN n'y est affiché.
3. Une visite de la page d'accueil (et de la page contact si besoin) dit si c'est bien une agence web,
   ce qu'elle fait (WordPress, e-commerce, SEO…), son e-mail et sa page recrutement ou freelances.
"""
from __future__ import annotations

import json
import logging
import re
import socket
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

from . import audit as audit_mod
from .cadastur import pretty_name

log = logging.getLogger("leadradar.prospection.agencies")

REGISTRY_URL = "https://recherche-entreprises.api.gouv.fr/search"
USER_AGENT = "LeadRadar/1.0"
ORIGIN = "registre-agences"
ORIGIN_NAF = "registre-naf"
TRADE_LABEL = "Agence web"

# Codes d'activité (NAF) sous lesquels s'inscrivent les agences web (et presets sectoriels).
NAF_LABELS: dict[str, str] = {
    "62.01Z": "Programmation informatique",
    "62.02A": "Conseil en systèmes et logiciels informatiques",
    "63.12Z": "Portails Internet",
    "73.11Z": "Activités des agences de publicité",
    "74.10Z": "Activités spécialisées de design",
    "47.91A": "Vente à distance sur catalogue général",
    "47.91B": "Vente à distance sur catalogue spécialisé",
    "01.21Z": "Culture de la vigne",
    "11.02A": "Fabrication de vins effervescents",
    "11.02B": "Vinification",
    "55.10Z": "Hôtels et hébergement similaire",
    "55.20Z": "Hébergement touristique et autre hébergement de courte durée",
    "55.30Z": "Terrains de camping et parcs pour caravanes",
    "79.11Z": "Activités des agences de voyage",
    "79.12Z": "Activités des voyagistes",
    "68.31Z": "Agences immobilières",
    "71.11Z": "Activités d'architecture",
    "71.12B": "Ingénierie, études techniques",
    "69.10Z": "Activités juridiques",
    "69.20Z": "Activités comptables",
    "56.10A": "Restauration traditionnelle",
}
AGENCY_NAF_CODES = ("62.01Z", "62.02A", "63.12Z", "73.11Z", "74.10Z")
EFFECTIF_LABELS: dict[str, str] = {
    "NN": "sans salarié déclaré", "00": "sans salarié", "01": "1 ou 2 salariés", "02": "3 à 5 salariés",
    "03": "6 à 9 salariés", "11": "10 à 19 salariés", "12": "20 à 49 salariés", "21": "50 à 99 salariés",
}
EMPLOYERS = ("01", "02", "03", "11", "12")  # de 1 à 49 salariés : au-delà, l'agence a ses propres développeurs
# Mots cherchés dans le nom des entreprises : ces recherches passent en premier, elles visent juste.
NAME_HINTS = ("web", "digital", "agence", "studio", "site", "numerique", "communication", "design", "creation", "internet")

NAF_PRESETS: tuple[dict[str, Any], ...] = (
    {"id": "agences", "label": "Agences web & digitales", "codes": list(AGENCY_NAF_CODES), "hints": NAME_HINTS, "playbook": "agences-web", "is_agency": True},
    {"id": "ecommerce", "label": "E-commerce & vente à distance", "codes": ["47.91A", "47.91B"], "hints": ("shop", "store", "boutique", "maison", "atelier", "bio", "design"), "playbook": "ecommerce-viticole", "is_agency": False},
    {"id": "viticole", "label": "Domaines viticoles & vins", "codes": ["01.21Z", "11.02A", "11.02B"], "hints": ("chateau", "domaine", "vignoble", "cave", "clos", "mas", "maison", "champagne"), "playbook": "ecommerce-viticole", "is_agency": False},
    {"id": "hotellerie", "label": "Hôtellerie & hébergements", "codes": ["55.10Z", "55.20Z", "55.30Z"], "hints": ("hotel", "auberge", "chateau", "domaine", "lodge", "residence", "camping"), "playbook": "hotellerie-tourisme", "is_agency": False},
    {"id": "tourisme", "label": "Agences de voyage & tourisme", "codes": ["79.11Z", "79.12Z"], "hints": ("voyage", "travel", "tour", "evasion", "decouverte"), "playbook": "hotellerie-tourisme", "is_agency": False},
    {"id": "immobilier", "label": "Agences immobilières", "codes": ["68.31Z"], "hints": ("immo", "immobilier", "propriete", "patrimoine", "cabinet"), "playbook": "general-pme", "is_agency": False},
    {"id": "architectes", "label": "Architectes & bureaux d'études", "codes": ["71.11Z", "71.12B"], "hints": ("architecte", "atelier", "studio", "agence"), "playbook": "general-pme", "is_agency": False},
    {"id": "conseil", "label": "Avocats, notaires & comptables", "codes": ["69.10Z", "69.20Z"], "hints": ("cabinet", "avocat", "notaire", "expertise", "audit"), "playbook": "general-pme", "is_agency": False},
    {"id": "restauration", "label": "Restauration traditionnelle", "codes": ["56.10A"], "hints": ("restaurant", "bistrot", "table", "brasserie", "auberge"), "playbook": "general-pme", "is_agency": False},
)
NAF_PRESET_BY_ID: dict[str, dict[str, Any]] = {p["id"]: p for p in NAF_PRESETS}


def parse_naf_codes(text: str) -> list[str]:
    """« 47.91A, 4791b ; 11.02A » → ['47.91A', '47.91B', '11.02A']."""
    out: list[str] = []
    for raw in re.split(r"[\s,;/+]+", text or ""):
        c = raw.strip().upper().replace(" ", "")
        if not c:
            continue
        if re.fullmatch(r"\d{4}[A-Z]", c):
            c = f"{c[:2]}.{c[2:]}"
        if not re.fullmatch(r"\d{2}\.\d{2}[A-Z]", c):
            raise ValueError(f"Code NAF invalide : « {raw.strip()} » (format attendu : 47.91A).")
        if c not in out:
            out.append(c)
    if not out:
        raise ValueError("Indique au moins un code NAF (ex. 47.91A, 11.02A).")
    return out

DEPARTMENTS: dict[str, str] = {
    "01": "Ain", "02": "Aisne", "03": "Allier", "04": "Alpes-de-Haute-Provence", "05": "Hautes-Alpes",
    "06": "Alpes-Maritimes", "07": "Ardèche", "08": "Ardennes", "09": "Ariège", "10": "Aube", "11": "Aude",
    "12": "Aveyron", "13": "Bouches-du-Rhône", "14": "Calvados", "15": "Cantal", "16": "Charente",
    "17": "Charente-Maritime", "18": "Cher", "19": "Corrèze", "2A": "Corse-du-Sud", "2B": "Haute-Corse",
    "21": "Côte-d'Or", "22": "Côtes-d'Armor", "23": "Creuse", "24": "Dordogne", "25": "Doubs", "26": "Drôme",
    "27": "Eure", "28": "Eure-et-Loir", "29": "Finistère", "30": "Gard", "31": "Haute-Garonne", "32": "Gers",
    "33": "Gironde", "34": "Hérault", "35": "Ille-et-Vilaine", "36": "Indre", "37": "Indre-et-Loire",
    "38": "Isère", "39": "Jura", "40": "Landes", "41": "Loir-et-Cher", "42": "Loire", "43": "Haute-Loire",
    "44": "Loire-Atlantique", "45": "Loiret", "46": "Lot", "47": "Lot-et-Garonne", "48": "Lozère",
    "49": "Maine-et-Loire", "50": "Manche", "51": "Marne", "52": "Haute-Marne", "53": "Mayenne",
    "54": "Meurthe-et-Moselle", "55": "Meuse", "56": "Morbihan", "57": "Moselle", "58": "Nièvre", "59": "Nord",
    "60": "Oise", "61": "Orne", "62": "Pas-de-Calais", "63": "Puy-de-Dôme", "64": "Pyrénées-Atlantiques",
    "65": "Hautes-Pyrénées", "66": "Pyrénées-Orientales", "67": "Bas-Rhin", "68": "Haut-Rhin", "69": "Rhône",
    "70": "Haute-Saône", "71": "Saône-et-Loire", "72": "Sarthe", "73": "Savoie", "74": "Haute-Savoie",
    "75": "Paris", "76": "Seine-Maritime", "77": "Seine-et-Marne", "78": "Yvelines", "79": "Deux-Sèvres",
    "80": "Somme", "81": "Tarn", "82": "Tarn-et-Garonne", "83": "Var", "84": "Vaucluse", "85": "Vendée",
    "86": "Vienne", "87": "Haute-Vienne", "88": "Vosges", "89": "Yonne", "90": "Territoire de Belfort",
    "91": "Essonne", "92": "Hauts-de-Seine", "93": "Seine-Saint-Denis", "94": "Val-de-Marne", "95": "Val-d'Oise",
    "971": "Guadeloupe", "972": "Martinique", "973": "Guyane", "974": "La Réunion", "976": "Mayotte",
    "975": "Saint-Pierre-et-Miquelon", "977": "Saint-Barthélemy", "978": "Saint-Martin",
}

LEGAL_FORMS = {"sas", "sasu", "sarl", "eurl", "sa", "sci", "scop", "snc", "selarl", "eirl", "ei", "scic", "sarlu"}
GENERIC_WORDS = {
    "agence", "web", "studio", "digital", "digitale", "communication", "conseil", "conseils", "groupe", "group",
    "france", "et", "the", "le", "la", "les", "de", "du", "des", "l", "d", "and", "solutions", "services",
}
TLDS_ALL = (".fr", ".com")
TLDS_BRAND = (".agency", ".studio", ".digital", ".io", ".net", ".eu")

# Ce qu'une agence web écrit sur sa page d'accueil, regroupé par famille (texte sans accents, en minuscules).
FAMILIES: dict[str, tuple[str, ...]] = {
    "création de sites": (
        "creation de site", "creation de sites", "creation site", "site internet", "sites internet",
        "site web", "sites web", "site vitrine", "sites vitrines", "refonte de site", "refonte de votre site",
        "conception de site", "realisation de site", "site sur mesure", "sites sur mesure", "site sur-mesure",
        "website design", "website creation", "custom website", "website development", "web development",
        "creacion de sitios", "diseno web", "desarrollo web", "sitios web", "paginas web",
        "criacao de sites", "criacao de site", "desenvolvimento de sites",
    ),
    "développement web": (
        "developpement web", "application web", "applications web", "developpeur web",
        "developpeurs web", "integration web", "webapp",
        "web app", "web application", "custom development", "digital solutions",
        "aplicacion web", "aplicacao web", "desenvolvimento web",
    ),
    "e-commerce": (
        "e-commerce", "ecommerce", "boutique en ligne", "boutiques en ligne", "woocommerce",
        "prestashop", "shopify", "magento", "site marchand",
        "online store", "online shop", "tienda online", "comercio electronico", "loja virtual", "loja online",
    ),
    "référencement": ("referencement", " seo ", "seo,", "seo.", "(seo)", "seo :", "search engine optimization", "posicionamiento web", "posicionamiento seo"),
    "CMS": ("wordpress", "drupal", "webflow", "joomla", "typo3"),
    "agence": (
        "agence web", "agence digitale", "agence de communication", "studio web", "webdesign", "web design",
        "agence de creation", "agence de developpement",
        "web agency", "digital agency", "digital studio", "creative agency", "creative studio",
        "agencia web", "agencia digital", "agencia de marketing digital", "estudio digital", "estudio web",
    ),
}
SPECIALTIES: dict[str, tuple[str, ...]] = {
    "WordPress": ("wordpress",), "WooCommerce": ("woocommerce",), "PrestaShop": ("prestashop",),
    "Shopify": ("shopify",), "Drupal": ("drupal",), "Magento": ("magento",), "Webflow": ("webflow",),
    "Symfony": ("symfony",), "Laravel": ("laravel",), "React": ("react",), "SEO": ("referencement", " seo "),
    "E-commerce": ("e-commerce", "ecommerce", "boutique en ligne"),
}
SHOP_SPECIALTIES = {"WooCommerce", "PrestaShop", "Shopify", "Magento", "E-commerce"}
CMS_SPECIALTIES = {"WordPress", "WooCommerce", "PrestaShop", "Shopify", "Drupal", "Magento", "Webflow"}
RECRUIT_HINTS = (
    ("freelance", 3), ("partenaire", 3), ("partenariat", 3), ("sous-traitance", 3),
    ("parceiro", 3), ("parceria", 3), ("partner", 2), ("colaboracion", 2),
    ("recrutement", 2), ("recrute", 2), ("rejoindre", 2), ("rejoignez", 2), ("carriere", 2),
    ("career", 1), ("jobs", 1), ("emploi", 1), ("join", 1), ("vagas", 1), ("empleo", 1), ("trabalhe", 1),
)
# Titres de page d'hébergeurs et de créateurs de sites en libre-service : ce ne sont pas des agences.
SELF_SERVICE_TITLES = ("hebergement", "nom de domaine", "noms de domaine", "creer un site", "creez votre site",
                       "creer votre site", "site builder", "website builder", "web hosting", "logiciel de creation")
EMAIL_PREFERRED = ("contact", "hello", "bonjour", "info", "agence", "studio", "projet", "projets", "commercial", "devis", "salut")
EMAIL_AVOID = ("dpo", "rgpd", "gdpr", "privacy", "noreply", "no-reply", "donotreply", "abuse", "postmaster", "compta",
               "facturation", "factures", "invoice", "billing", "support", "sav", "presse", "press")

# Domaines vendus ou parqués : un nom de domaine qui y renvoie n'est pas le site de l'agence.
PARKING_HOSTS = ("godaddy.com", "sedo.com", "dan.com", "afternic.com", "hugedomains.com", "expireddomains.com",
                 "bodis.com", "parkingcrew.net", "above.com", "undeveloped.com", "domainmarket.com", "sav.com",
                 "atom.com", "squadhelp.com", "brandbucket.com", "namecheap.com", "parklogic.com")
FREE_MAIL = ("gmail.com", "orange.fr", "wanadoo.fr", "free.fr", "laposte.net", "hotmail.com", "hotmail.fr", "outlook.com",
             "outlook.fr", "yahoo.fr", "yahoo.com", "sfr.fr", "icloud.com", "live.fr", "neuf.fr", "bbox.fr",
             "protonmail.com", "proton.me")
PLACEHOLDER_EMAILS = ("entreprise.com", "exemple", "example", "votre", "dupont", "john.doe", "prenom", "nom@",
                      "email@", "mail@domaine", "@domaine", "@site.", "webflow.com", "laytheme.com", "themeforest",
                      "elementor.com", "wix.com", "sentry")

_SIREN_NEAR_RE = re.compile(r"(?:siren|siret|rcs|r\.c\.s\.?|immatricul\w*)[^0-9]{0,60}((?:\d[\s. ]?){9,14})", re.I)


class AgencyError(Exception):
    pass


def fold(text: str) -> str:
    norm = unicodedata.normalize("NFKD", str(text or ""))
    return re.sub(r"\s+", " ", "".join(c for c in norm if not unicodedata.combining(c)).lower()).strip()


def _alnum(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", fold(text))


def parse_departments(text: str) -> list[str]:
    """« 69, 13 et 33 » → ['69', '13', '33']. Lève ValueError sur un code inconnu."""
    codes: list[str] = []
    for raw in re.split(r"[\s,;/+]+|\bet\b", text or ""):
        code = raw.strip().upper()
        if not code:
            continue
        if code.isdigit() and len(code) == 1:
            code = "0" + code
        if code not in DEPARTMENTS:
            raise ValueError(f"Département inconnu : « {raw.strip()} ». Indique des numéros, par exemple 69, 13, 33.")
        if code not in codes:
            codes.append(code)
    if not codes:
        raise ValueError("Indique au moins un département, par exemple 69 ou 13, 33.")
    return codes


def departments_label(codes: list[str]) -> str:
    return ", ".join(f"{DEPARTMENTS[c]} ({c})" for c in codes)


# --------------------------------------------------------------------------- Registre

def _registry_get(params: dict[str, Any]) -> dict[str, Any]:
    url = REGISTRY_URL + "?" + urllib.parse.urlencode(params)
    for attempt in range(4):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=40) as resp:
                return json.loads(resp.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as e:
            if e.code == 429 or e.code >= 500:
                time.sleep(1.5 * (attempt + 1))  # l'API accepte 7 appels par seconde
                continue
            raise AgencyError(f"Le registre des entreprises a refusé la recherche (code {e.code}).") from e
        except (OSError, ValueError) as e:
            if attempt == 3:
                raise AgencyError(f"Le registre des entreprises ne répond pas ({type(e).__name__}).") from e
            time.sleep(1.5 * (attempt + 1))
    raise AgencyError("Le registre des entreprises est saturé, réessaie dans quelques minutes.")


def _company(r: dict[str, Any]) -> dict[str, Any] | None:
    """Fiche utile d'une entreprise du registre, ou None si elle ne doit pas être prospectée."""
    if r.get("opposition_diffusion_commerciale"):
        return None  # elle a refusé la prospection commerciale au registre
    if (r.get("statut_diffusion") or "O") != "O":
        return None  # diffusion partielle : données protégées
    comp = r.get("complements") or {}
    if comp.get("est_entrepreneur_individuel") or str(r.get("nature_juridique") or "").startswith("1"):
        return None  # entreprise individuelle : un freelance, pas une agence
    siege = r.get("siege") or {}
    names = [siege.get("nom_commercial") or "", *(siege.get("liste_enseignes") or []), r.get("sigle") or "",
             r.get("nom_raison_sociale") or "", r.get("nom_complet") or ""]
    display = siege.get("nom_commercial") or (siege.get("liste_enseignes") or [None])[0] or r.get("nom_raison_sociale") or r.get("nom_complet") or ""
    effectif = r.get("tranche_effectif_salarie") or "NN"
    naf = r.get("activite_principale") or ""
    return {
        "siren": str(r.get("siren") or ""),
        "name": pretty_name(display),
        "names": [n for n in dict.fromkeys(names) if n],
        "naf": naf,
        "naf_label": NAF_LABELS.get(naf, ""),
        "effectif": effectif,
        "effectif_label": EFFECTIF_LABELS.get(effectif, ""),
        "city": pretty_name(re.sub(r"\s+\d+(?:E|ER)?\s+ARRONDISSEMENT$", "", siege.get("libelle_commune") or "", flags=re.I)),
        "departement": siege.get("departement") or "",
        "address": siege.get("adresse") or "",
        "created": r.get("date_creation") or "",
    }


def registry_companies(
    departement: str,
    *,
    include_solo: bool = False,
    skip: set[str] | None = None,
    limit: int = 300,
    should_stop: Callable[[], bool] = lambda: False,
    naf_codes: list[str] | tuple[str, ...] | None = None,
    hints: list[str] | tuple[str, ...] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Entreprises d'un département à examiner pour les codes NAF demandés (par défaut : agences web).

    Retourne (fiches, nombre d'entreprises écartées car opposées à la prospection ou individuelles).
    """
    skip = skip or set()
    codes = list(naf_codes) if naf_codes else list(AGENCY_NAF_CODES)
    search_hints = tuple(hints) if hints is not None else NAME_HINTS
    effectifs = ",".join(EMPLOYERS + (("NN", "00") if include_solo else ()))
    base = {
        "activite_principale": ",".join(codes), "etat_administratif": "A", "departement": departement,
        "tranche_effectif_salarie": effectifs, "per_page": 25,
    }
    found: dict[str, dict[str, Any]] = {}
    refused = 0
    for hint in (*search_hints, ""):
        page, pages = 1, 1
        while page <= pages and len(found) < limit and not should_stop():
            params = dict(base, page=page)
            if hint:
                params["q"] = hint
            data = _registry_get(params)
            pages = min(int(data.get("total_pages") or 1), 40)
            for r in data.get("results") or []:
                siren = str(r.get("siren") or "")
                if not siren or siren in found or siren in skip:
                    continue
                c = _company(r)
                if c is None:
                    refused += 1
                    skip.add(siren)
                    continue
                found[siren] = c
            page += 1
            time.sleep(0.2)
        if len(found) >= limit or should_stop():
            break
    return list(found.values())[:limit], refused


# --------------------------------------------------------------------------- Site de l'agence

def _slugs(names: list[str]) -> list[tuple[str, bool]]:
    """Noms de domaine à essayer, sans extension : [(« keopz », marque distinctive ?), …]."""
    out: list[tuple[str, bool]] = []
    for name in names:
        n = re.sub(r"\(.*?\)", " ", name)
        n = fold(n).replace("&", " et ").replace("'", " ")
        words = [w for w in re.sub(r"[^a-z0-9]+", " ", n).split() if w not in LEGAL_FORMS]
        if not words:
            continue
        core = [w for w in words if w not in GENERIC_WORDS]
        for ws in (words, core):
            if not ws:
                continue
            joined = "".join(ws)
            distinctive = bool(core) and len("".join(core)) >= 5
            for s in (joined, "-".join(ws)):
                if 3 <= len(s) <= 50 and s not in GENERIC_WORDS and all(s != o for o, _ in out):
                    out.append((s, distinctive))
    return out[:6]


def registrable(host: str) -> str:
    """« www.agence.keopz.fr » → « keopz.fr » (approximatif, suffit pour comparer deux sites)."""
    parts = audit_mod.host_key(host).split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def _is_french(html_text: str) -> bool:
    if re.search(r"<html[^>]*\blang\s*=\s*[\"']?fr", html_text[:5000], re.I):
        return True
    text = _visible(html_text[:200_000])
    return sum(text.count(w) for w in (" nous ", " votre ", " vos ", " des ", " pour ")) >= 6


def _resolves(host: str) -> bool:
    try:
        socket.getaddrinfo(host, 443)
        return True
    except (OSError, UnicodeError):
        return False


def _sirens_in(html_text: str) -> set[str]:
    """Numéros SIREN affichés sur une page (pris dans un SIRET ou un RCS)."""
    out = set()
    for m in _SIREN_NEAR_RE.finditer(audit_mod._text(html_text[:600_000])):
        digits = re.sub(r"\D", "", m.group(1))
        if len(digits) in (9, 14):
            out.add(digits[:9])
    return out


def _contains_siren(html_text: str, siren: str) -> bool:
    return siren in re.sub(r"[\s. ]", "", audit_mod._text(html_text[:600_000]))


def _legal_page(html_text: str, base_url: str) -> str:
    base_host = audit_mod.host_key(urllib.parse.urlsplit(base_url).hostname or "")
    for h1, h2, inner in audit_mod._LINK_RE.findall(html_text[:900_000]):
        href = (h1 or h2).strip()
        if href.lower().startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        absolute = urllib.parse.urljoin(base_url, href)
        if audit_mod.host_key(urllib.parse.urlsplit(absolute).hostname or "") != base_host:
            continue
        probe = fold(urllib.parse.unquote(urllib.parse.urlsplit(absolute).path) + " " + audit_mod._text(inner))
        if "mentions" in probe or "legal" in probe or "impressum" in probe:
            return absolute
    return ""


def _site_names(html_text: str) -> list[str]:
    metas = audit_mod._metas(html_text)
    m = audit_mod._TITLE_RE.search(html_text[:200_000])
    title = audit_mod._text(m.group(1)) if m else ""
    out = [audit_mod._meta_content(metas, "og:site_name"), title]
    out += [part for part in re.split(r"\s[|\-–—·:]\s", title) if part]
    return [x for x in out if x]


def find_site(company: dict[str, Any]) -> dict[str, Any] | None:
    """Site de l'entreprise, vérifié. None si on ne le trouve pas avec certitude."""
    siren = company["siren"]
    tried: set[str] = set()
    for slug, distinctive in _slugs(company["names"]):
        tlds = TLDS_ALL + (TLDS_BRAND if distinctive and "-" not in slug else ())
        for tld in tlds:
            host = slug + tld
            if host in tried or not _resolves(host):
                continue
            tried.add(host)
            page = audit_mod.fetch_page("https://" + host, timeout=10)
            if page.error or (page.status or 0) >= 400:
                page = audit_mod.fetch_page("http://" + host, timeout=10)
            if page.error or not page.html or (page.status or 0) >= 400:
                continue
            final_host = urllib.parse.urlsplit(page.final_url).hostname or host
            if audit_mod.platform_of(final_host) or any(registrable(final_host) == p for p in PARKING_HOSTS):
                continue
            if registrable(final_host) != registrable(host) and _alnum(slug) not in _alnum(final_host):
                continue  # renvoie vers le site de quelqu'un d'autre
            low = page.html.lower()
            if any(h in low[:60_000] for h in audit_mod._PLACEHOLDER_HINTS) and len(low) < 20_000:
                continue  # domaine parqué ou en construction
            if _contains_siren(page.html, siren):
                return {"url": page.final_url, "host": final_host, "matched_by": "siren"}
            legal_url = _legal_page(page.html, page.final_url)
            legal_html = ""
            if legal_url:
                legal = audit_mod.fetch_page(legal_url, timeout=10)
                legal_html = "" if legal.error else legal.html
                if legal_html and _contains_siren(legal_html, siren):
                    return {"url": page.final_url, "host": final_host, "matched_by": "siren"}
            # Pas de SIREN trouvé : on accepte le nom seulement s'il est distinctif, présent dans le titre du site,
            # et si le site n'affiche pas le numéro d'une autre entreprise.
            if not distinctive:
                continue
            other = _sirens_in(page.html) | _sirens_in(legal_html)
            if other and siren not in other:
                continue
            if not _is_french(page.html):
                continue  # même nom, mais une entreprise d'un autre pays
            core = _alnum(slug)
            if any(core and core in _alnum(n) for n in _site_names(page.html)):
                return {"url": page.final_url, "host": final_host, "matched_by": "name"}
    return None


# --------------------------------------------------------------------------- Est-ce une agence web ?

def _visible(html_text: str) -> str:
    stripped = re.sub(r"<(script|style|noscript|svg)\b.*?</\1>", " ", html_text[:900_000], flags=re.I | re.S)
    return " " + fold(audit_mod._text(stripped)) + " "


def _recruit_page(html_text: str, base_url: str) -> tuple[str, str]:
    best: tuple[int, str, str] = (0, "", "")
    base_host = audit_mod.host_key(urllib.parse.urlsplit(base_url).hostname or "")
    for h1, h2, inner in audit_mod._LINK_RE.findall(html_text[:900_000]):
        href = (h1 or h2).strip()
        if href.lower().startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        absolute = urllib.parse.urljoin(base_url, href)
        host = audit_mod.host_key(urllib.parse.urlsplit(absolute).hostname or "")
        if host != base_host and not host.endswith("welcometothejungle.com"):
            continue
        label = audit_mod._text(inner)[:60]
        probe = fold(urllib.parse.unquote(urllib.parse.urlsplit(absolute).path) + " " + label)
        for hint, weight in RECRUIT_HINTS:
            if re.search(r"(?<![a-z])" + re.escape(hint), probe) and weight > best[0]:
                best = (weight, absolute, label or hint)
    return best[1], best[2]


def rank_emails(emails: list[str], site_host: str, names: list[str] | None = None) -> list[str]:
    """E-mails du plus adapté (contact@ du domaine de l'agence) au moins adapté.

    Retire les adresses à éviter (RGPD, comptabilité…), les exemples laissés par un thème, et celles d'un autre
    domaine, sauf messagerie gratuite (gmail, orange…) ou domaine qui porte le nom de l'entreprise.
    """
    domain = audit_mod.host_key(site_host)
    root = registrable(domain)
    keys = [k for k in (_alnum(re.sub(r"\(.*?\)", " ", n)) for n in (names or [])) if len(k) >= 3]

    def ours(addr: str) -> bool:
        dom = addr.partition("@")[2]
        if dom == domain or registrable(dom) == root or dom in FREE_MAIL:
            return True
        label = _alnum(registrable(dom).split(".")[0])
        return any(label and (label in k or k in label) for k in keys)

    def score(addr: str) -> int:
        local, _, dom = addr.partition("@")
        s = 0
        if dom == domain or dom.endswith("." + root) or dom == root:
            s += 4
        if local in EMAIL_PREFERRED or any(local.startswith(p) for p in EMAIL_PREFERRED):
            s += 3
        if any(w in local for w in ("recrutement", "jobs", "rh", "career", "emploi")):
            s -= 1
        return s

    usable = [e for e in emails if ours(e) and not any(w in e.partition("@")[0] for w in EMAIL_AVOID)
              and not any(w in e for w in PLACEHOLDER_EMAILS)]
    return sorted(dict.fromkeys(usable), key=score, reverse=True)


def qualify(url: str, registry: dict[str, Any] | None = None) -> dict[str, Any]:
    """Visite le site d'une agence : agence web ou non, spécialités, contact, page recrutement, note de 0 à 10.

    Même forme de résultat que `audit.audit_site`, pour être enregistré par `store.save_audit`.
    """
    registry = dict(registry or {})
    result: dict[str, Any] = {
        "url": url, "final_url": "", "host": "", "checked_at": audit_mod.utcnow_iso(), "kind": "agency",
        "status": None, "response_ms": None, "title": "", "description": "", "https": {"state": "unknown", "days_left": None},
        "tech": {}, "defects": [], "notes": [],
        "contacts": {"emails": [], "phones": [], "whatsapp": [], "social": {}, "contact_page": "", "legal_page": ""},
        "platform": "", "opportunity": 0, "agency": registry,
    }
    try:
        full, host = audit_mod.normalize_url(url)
    except ValueError as e:
        result.update(kind="dead")
        result["notes"].append(str(e))
        return result
    page = audit_mod.fetch_page(full)
    if page.error and full.startswith("https://"):
        page = audit_mod.fetch_page("http://" + full[8:], verify=False)
    if page.error:
        reset = page.error.startswith(("RemoteDisconnected", "ConnectionResetError", "ConnectionAbortedError"))
        result.update(kind="blocked" if reset else "dead")
        result["notes"].append("Le site a coupé la connexion à la visite automatique : à vérifier à la main." if reset
                               else f"Le site ne répond pas ({page.error}).")
        return result
    if page.status in (401, 403, 406, 429, 503):
        result.update(kind="blocked", status=page.status, final_url=page.final_url)
        result["notes"].append(f"Le site a refusé la visite automatique (code {page.status}) : à vérifier à la main.")
        return result

    final_host = urllib.parse.urlsplit(page.final_url).hostname or host
    metas = audit_mod._metas(page.html)
    m = audit_mod._TITLE_RE.search(page.html[:200_000])
    result.update(
        status=page.status, final_url=page.final_url, host=final_host, response_ms=page.ttfb_ms,
        title=audit_mod._text(m.group(1))[:160] if m else "",
        description=(audit_mod._meta_content(metas, "description") or audit_mod._meta_content(metas, "og:description"))[:300],
    )
    tech = audit_mod.detect_tech(page.html, page.headers, metas)
    result["tech"] = tech

    text = _visible(page.html) + " " + fold(result["title"] + " " + result["description"]) + " "
    families = [fam for fam, words in FAMILIES.items() if any(w in text for w in words)]
    specialties = [label for label, words in SPECIALTIES.items()
                   if any((w in text) if " " in w else re.search(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", text) for w in words)]
    own_cms = tech.get("cms") or ""
    recruit_url, recruit_label = _recruit_page(page.html, page.final_url)

    contacts = audit_mod.extract_contacts(page.html, page.final_url)
    email_sources: dict[str, str] = {e: page.final_url for e in contacts["emails"]}
    if not rank_emails(contacts["emails"], final_host, registry.get("names")):
        for extra in (contacts["contact_page"], _legal_page(page.html, page.final_url) or contacts["legal_page"]):
            if not extra:
                continue
            sub = audit_mod.fetch_page(extra, timeout=8)
            if sub.error:
                continue
            sub_url = sub.final_url or extra
            more = audit_mod.extract_contacts(sub.html, sub_url)
            for e in more["emails"]:
                email_sources.setdefault(e, sub_url)
            for key in ("emails", "phones", "whatsapp"):
                contacts[key] = list(dict.fromkeys(contacts[key] + more[key]))[:6]
            if rank_emails(contacts["emails"], final_host, registry.get("names")):
                break
    contacts["emails"] = rank_emails(contacts["emails"], final_host, registry.get("names"))[:5]
    contacts["email_source_url"] = email_sources.get(contacts["emails"][0], "") if contacts["emails"] else ""
    result["contacts"] = contacts

    # Nom tel que l'agence l'écrit sur son site (casse correcte), s'il correspond à celui du registre.
    site_name = ""
    reg_keys = [_alnum(n) for n in registry.get("names") or [registry.get("name") or ""] if _alnum(n)]
    for cand in _site_names(page.html):
        cand = cand.strip()
        if 2 <= len(cand) <= 40 and cand != cand.upper() and any(k and (_alnum(cand) == k or _alnum(cand) in k and len(_alnum(cand)) >= 4) for k in reg_keys):
            site_name = cand
            break

    is_agency = (len(families) >= 3 or ("création de sites" in families and len(families) >= 2)
                 or len(CMS_SPECIALTIES & set(specialties)) >= 2)
    registry.update(
        families=families, specialties=specialties, own_cms=own_cms, recruit_page=recruit_url,
        recruit_label=recruit_label, site_name=site_name,
    )
    result["agency"] = registry

    self_service = any(w in fold(result["title"]) for w in SELF_SERVICE_TITLES)
    if self_service:
        result["kind"] = "not_agency"
        result["notes"].append("Hébergeur ou outil de création de sites en libre-service, pas une agence.")
        return result
    if not is_agency:
        result["kind"] = "not_agency"
        found = ", ".join(families) or "aucun"
        result["notes"].append(f"Sa page d'accueil ne parle pas de création de sites (thèmes trouvés : {found}) : sans doute un éditeur de logiciel, une ESN ou une agence de publicité.")
        return result

    score = 5
    if "WordPress" in specialties or own_cms == "WordPress":
        score += 2
    if SHOP_SPECIALTIES & set(specialties):
        score += 1
    if registry.get("effectif") in ("02", "03", "11", "12"):
        score += 1
    if recruit_url:
        score += 1
    if not contacts["emails"]:
        score -= 2
        result["notes"].append("Aucune adresse e-mail trouvée sur le site : passe par sa page contact.")
    if registry.get("matched_by") == "name":
        result["notes"].append("Site reconnu à son nom, sans numéro SIREN affiché : vérifie que c'est bien la même entreprise avant d'écrire.")
    result["opportunity"] = max(0, min(10, score))
    return result


def candidate(company: dict[str, Any], site: dict[str, Any], *, origin: str = ORIGIN, playbook_id: str = "agences-web") -> dict[str, Any]:
    """Fiche prête pour `store.add_candidates`."""
    url, host = audit_mod.normalize_url(site["url"])
    return {
        "name": company["name"], "website": url, "host_key": audit_mod.site_key(url), "origin": origin,
        "osm_ref": f"siren:{company['siren']}", "address": company["address"], "phone": "", "email": "",
        "country": "fr", "locale": "fr-FR", "playbook_id": playbook_id,
        "source_url": f"https://annuaire-entreprises.data.gouv.fr/entreprise/{company['siren']}",
    }
