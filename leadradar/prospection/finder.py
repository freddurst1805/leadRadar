"""Recherche de commerces par métier et par ville dans OpenStreetMap (données libres, API publiques).

Deux appels par recherche : Nominatim pour situer la ville, Overpass pour lister les commerces.
Aucune page n'est aspirée : on lit seulement les fiches déjà publiées dans OpenStreetMap.
"""
from __future__ import annotations

import csv
import io
import json
import logging
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .audit import normalize_url, site_key
from .deliverability import normalize_email

log = logging.getLogger("leadradar.prospection.finder")

OSM_USER_AGENT = "LeadRadar/1.0"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
OVERPASS_URLS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]

# Métiers proposés : libellé affiché → filtres OpenStreetMap.
TRADES: list[dict[str, Any]] = [
    {"id": "hotel", "label": "Hôtels, pousadas, chambres d'hôtes", "filters": ['["tourism"~"^(hotel|guest_house|hostel|motel|chalet|apartment)$"]']},
    {"id": "camping", "label": "Campings", "filters": ['["tourism"~"^(camp_site|caravan_site)$"]']},
    {"id": "restaurant", "label": "Restaurants", "filters": ['["amenity"="restaurant"]']},
    {"id": "cafe", "label": "Cafés et bars", "filters": ['["amenity"~"^(cafe|bar|pub)$"]']},
    {"id": "travel", "label": "Agences de voyage et d'excursions", "filters": ['["shop"="travel_agency"]', '["office"="travel_agent"]']},
    {"id": "dive", "label": "Plongée, surf, loisirs nautiques", "filters": ['["sport"~"scuba_diving|surfing|kitesurfing|sailing"]["name"]', '["shop"~"^(scuba_diving|surf)$"]']},
    {"id": "plumber", "label": "Plombiers et chauffagistes", "filters": ['["craft"~"^(plumber|hvac|heating_engineer)$"]']},
    {"id": "electrician", "label": "Électriciens", "filters": ['["craft"="electrician"]']},
    {"id": "carpenter", "label": "Menuisiers et charpentiers", "filters": ['["craft"~"^(carpenter|joiner|cabinet_maker)$"]']},
    {"id": "builder", "label": "Maçons, couvreurs, peintres", "filters": ['["craft"~"^(builder|roofer|painter|tiler|plasterer|stonemason)$"]']},
    {"id": "craft", "label": "Tous les artisans", "filters": ['["craft"]']},
    {"id": "garage", "label": "Garages automobiles", "filters": ['["shop"~"^(car_repair|car|tyres|motorcycle)$"]']},
    {"id": "hairdresser", "label": "Coiffeurs et instituts de beauté", "filters": ['["shop"~"^(hairdresser|beauty)$"]']},
    {"id": "bakery", "label": "Boulangeries, pâtisseries, traiteurs", "filters": ['["shop"~"^(bakery|pastry|deli|confectionery)$"]', '["craft"="caterer"]']},
    {"id": "florist", "label": "Fleuristes et jardineries", "filters": ['["shop"~"^(florist|garden_centre)$"]']},
    {"id": "estate", "label": "Agences immobilières", "filters": ['["office"="estate_agent"]']},
    {"id": "lawyer", "label": "Avocats et notaires", "filters": ['["office"~"^(lawyer|notary)$"]']},
    {"id": "accountant", "label": "Comptables et assureurs", "filters": ['["office"~"^(accountant|insurance|tax_advisor)$"]']},
    {"id": "health", "label": "Médecins, dentistes, kinés", "filters": ['["amenity"~"^(doctors|dentist|clinic)$"]', '["healthcare"~"^(physiotherapist|dentist|doctor|alternative|psychotherapist)$"]']},
    {"id": "vet", "label": "Vétérinaires", "filters": ['["amenity"="veterinary"]']},
    {"id": "optician", "label": "Opticiens", "filters": ['["shop"="optician"]']},
    {"id": "fitness", "label": "Salles de sport et studios", "filters": ['["leisure"~"^(fitness_centre|sports_centre|dance)$"]["name"]']},
    {"id": "driving", "label": "Auto-écoles", "filters": ['["amenity"="driving_school"]']},
    {"id": "winery", "label": "Domaines viticoles et caves", "filters": ['["craft"="winery"]', '["shop"~"^(wine|alcohol)$"]']},
    {"id": "shop", "label": "Tous les commerces", "filters": ['["shop"]']},
]
TRADE_BY_ID = {t["id"]: t for t in TRADES}

# Langue et variante régionale du message selon le pays et la région (codes ISO).
LOCALE_BY_COUNTRY = {
    "fr": "fr-FR", "lu": "fr-FR", "mc": "fr-FR",
    "be": "fr-BE",
    "ch": "fr-CH",
    "ca": "en",
    "br": "pt-BR",
    "pt": "pt-PT", "ao": "pt-PT", "mz": "pt-PT",
    "es": "es-ES",
    "cl": "es-LATAM", "ar": "es-LATAM", "mx": "es-LATAM", "co": "es-LATAM", "pe": "es-LATAM",
    "uy": "es-LATAM", "py": "es-LATAM", "bo": "es-LATAM", "ec": "es-LATAM", "ve": "es-LATAM",
    "cr": "es-LATAM", "pa": "es-LATAM", "do": "es-LATAM", "gt": "es-LATAM",
}
LANG_BY_COUNTRY = {k: v.split("-", 1)[0] for k, v in LOCALE_BY_COUNTRY.items()}

# Cantons suisses francophones (ou bilingues à majorité FR : FR, VS).
# Les autres cantons (alémaniques dont Berne, et le Tessin italophone) reçoivent l'anglais.
CH_FR_CANTONS = frozenset({"ge", "vd", "ne", "ju", "fr", "vs"})

# Régions dont la langue diffère du reste du pays (codes ISO pays-région, tels que les donne OpenStreetMap).
# Seul le Québec est francophone au Canada. La Flandre parle néerlandais : l'anglais y est mieux reçu.
LOCALE_BY_REGION = {"ca-qc": "fr-CA", "be-vlg": "en", "be-wal": "fr-BE", "be-bru": "fr-BE"}
LANG_BY_REGION = {k: v.split("-", 1)[0] for k, v in LOCALE_BY_REGION.items()}


def message_locale(country: str, region: str = "") -> tuple[str, str]:
    """Retourne `(lang, locale)` d'après le pays et la région ISO."""
    c = (country or "").strip().lower()
    r = (region or "").strip().lower()
    if c == "ch" and r:
        loc = "fr-CH" if r in CH_FR_CANTONS else "en"
    else:
        loc = LOCALE_BY_REGION.get(f"{c}-{r}") or LOCALE_BY_COUNTRY.get(c, "en")
    return loc.split("-", 1)[0], loc


def message_lang(country: str, region: str = "") -> str:
    """Langue du message de prospection pour une ville, d'après son pays et sa région."""
    return message_locale(country, region)[0]


class FinderError(Exception):
    """Erreur lisible par l'utilisateur (ville introuvable, service saturé…)."""


def _http_json(url: str, data: bytes | None = None, timeout: int = 30) -> Any:
    # En-têtes volontairement simples : overpass-api.de répond 406 à un User-Agent « Mozilla/5.0 (compatible…) »
    # et coupe la connexion sans en-tête Accept.
    req = urllib.request.Request(url, data=data, headers={"User-Agent": OSM_USER_AGENT, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def geocode(place: str) -> dict[str, Any]:
    """Situe une ville. Retourne nom complet, pays, langue, et la zone de recherche Overpass."""
    q = (place or "").strip()
    if len(q) < 2:
        raise FinderError("Indique une ville (par exemple « Angers » ou « Búzios, Brésil »).")
    params = urllib.parse.urlencode({"q": q, "format": "jsonv2", "limit": 5, "addressdetails": 1, "accept-language": "fr"})
    try:
        rows = _http_json(f"{NOMINATIM_URL}?{params}", timeout=20)
    except (OSError, ValueError) as e:
        raise FinderError(f"Le service de localisation n'a pas répondu ({type(e).__name__}). Réessaie dans une minute.") from e
    if not rows:
        raise FinderError(f"Ville introuvable : « {q} ». Ajoute le pays ou le département pour préciser.")

    # On préfère une limite administrative (une vraie ville) à un simple point sur la carte.
    rows.sort(key=lambda r: (0 if r.get("osm_type") == "relation" else 1, -float(r.get("importance") or 0)))
    best = rows[0]
    country = ((best.get("address") or {}).get("country_code") or "").lower()
    bbox = best.get("boundingbox") or []
    if best.get("osm_type") == "relation":
        zone = {"area_id": 3_600_000_000 + int(best["osm_id"])}
    elif len(bbox) == 4:
        south, north, west, east = (float(x) for x in bbox)
        zone = {"bbox": (south, west, north, east)}
    else:
        raise FinderError(f"Impossible de délimiter « {q} » sur la carte.")
    # Code de région ISO (« BR-RJ ») : sert à ne pas confondre deux communes homonymes dans un registre national.
    region = str((best.get("address") or {}).get("ISO3166-2-lvl4") or "")
    region = region.split("-", 1)[1] if "-" in region else ""
    lang, locale = message_locale(country, region)
    return {
        "query": q,
        "name": (best.get("name") or q),
        "display_name": best.get("display_name") or q,
        "country": country,
        "region": region,
        "lang": lang,
        "locale": locale,
        "zone": zone,
    }


def _build_query(filters: list[str], zone: dict[str, Any], limit: int) -> str:
    if "area_id" in zone:
        head = f"area({zone['area_id']})->.zone;"
        scope = "(area.zone)"
    else:
        s, w, n, e = zone["bbox"]
        head = ""
        scope = f"({s},{w},{n},{e})"
    body = "".join(f"nwr{f}{scope};" for f in filters)
    return f"[out:json][timeout:60];{head}({body});out tags center {int(limit)};"


def _first(tags: dict[str, str], *keys: str) -> str:
    for k in keys:
        v = (tags.get(k) or "").strip()
        if v:
            return v.split(";")[0].strip()
    return ""


def find_businesses(trade_id: str, place: dict[str, Any], limit: int = 400, quick: bool = False) -> list[dict[str, Any]]:
    """Liste les commerces d'un métier dans une zone. Les grandes enseignes sont écartées."""
    trade = TRADE_BY_ID.get(trade_id)
    if not trade:
        raise FinderError("Métier inconnu.")
    query = _build_query(trade["filters"], place["zone"], limit)
    payload = urllib.parse.urlencode({"data": query}).encode("utf-8")
    data = None
    last_err = ""
    # Le serveur principal est souvent saturé quelques secondes : on le retente avant de passer aux miroirs.
    attempts = [(OVERPASS_URLS[0], 0), (OVERPASS_URLS[0], 6), (OVERPASS_URLS[0], 15)] + [(u, 0) for u in OVERPASS_URLS[1:]]
    if quick:  # simple complément d'une autre source : deux essais, pas plus
        attempts = [(OVERPASS_URLS[0], 0), (OVERPASS_URLS[1], 0)]
    for endpoint, wait in attempts:
        if wait:
            time.sleep(wait)
        try:
            answer = _http_json(endpoint, data=payload, timeout=30 if quick else 75)
            if isinstance(answer, dict) and "elements" in answer:
                data = answer
                break
            last_err = "réponse inattendue"
        except urllib.error.HTTPError as e:
            last_err = f"code {e.code}"
        except ValueError:
            last_err = "réponse illisible"  # page d'erreur HTML renvoyée avec un code 200
        except OSError as e:
            last_err = type(e).__name__
        log.warning("Overpass %s indisponible : %s", endpoint, last_err)
    if data is None:
        raise FinderError(f"OpenStreetMap est saturé pour le moment ({last_err}). Réessaie dans quelques minutes.")

    out: list[dict[str, Any]] = []
    for el in data.get("elements") or []:
        tags = el.get("tags") or {}
        name = (tags.get("name") or "").strip()
        if not name:
            continue
        if tags.get("brand") or tags.get("brand:wikidata") or tags.get("operator:wikidata"):
            continue  # chaîne ou franchise : pas notre cible
        website = _first(tags, "website", "contact:website", "url")
        host = ""
        if website:
            try:
                website, _ = normalize_url(website)
                host = site_key(website)
            except ValueError:
                website = ""
        if not website:
            social = _first(tags, "contact:facebook", "facebook", "contact:instagram", "instagram")
            if social and "." in social and " " not in social:
                try:
                    website, _ = normalize_url(social)
                    host = site_key(website)
                except ValueError:
                    website = ""
        street = " ".join(x for x in (tags.get("addr:housenumber", ""), tags.get("addr:street", "")) if x).strip()
        city = tags.get("addr:city", "")
        osm_ref = f"{el.get('type', 'node')}/{el.get('id')}"
        out.append({
            "name": name[:120],
            "website": website,
            "host_key": host,
            "phone": _first(tags, "phone", "contact:phone", "contact:mobile", "mobile"),
            "email": _first(tags, "email", "contact:email").lower(),
            "address": ", ".join(x for x in (street, city) if x)[:160],
            "osm_ref": osm_ref,
            "source_url": f"https://www.openstreetmap.org/{osm_ref}",
        })

    # Un même site sur trois fiches ou plus = un réseau d'agences, pas un commerce indépendant.
    counts: dict[str, int] = {}
    for b in out:
        if b["host_key"]:
            counts[b["host_key"]] = counts.get(b["host_key"], 0) + 1
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for b in out:
        hk = b["host_key"]
        if hk and counts[hk] >= 3:
            continue
        key = hk or b["osm_ref"]
        if key in seen:
            continue
        seen.add(key)
        unique.append(b)
    return unique


def parse_pasted(text: str) -> list[dict[str, Any]]:
    """Lit une liste collée : une adresse par ligne, éventuellement « Nom ; adresse » ou « Nom, adresse »."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name = ""
        candidate = line
        for sep in (";", "\t", "|", ","):
            if sep in line:
                parts = [p.strip() for p in line.split(sep) if p.strip()]
                with_dot = [p for p in parts if "." in p and " " not in p]
                if with_dot:
                    candidate = with_dot[-1]
                    name = next((p for p in parts if p != candidate), "")
                    break
        try:
            url, _ = normalize_url(candidate)
        except ValueError:
            continue
        hk = site_key(url)
        if hk in seen:
            continue
        seen.add(hk)
        out.append({
            "name": (name or hk)[:120], "website": url, "host_key": hk,
            "phone": "", "email": "", "address": "", "osm_ref": "",
        })
    return out


_CSV_ALIASES: dict[str, tuple[str, ...]] = {
    "name": ("name", "nom", "entreprise", "societe", "company", "raison sociale", "nome", "empresa", "nombre", "enseigne", "etablissement", "title", "business", "comercio"),
    "website": ("website", "site", "site web", "url", "web", "domain", "domaine", "homepage", "site internet", "sitio", "sitio web", "pagina web", "link"),
    "email": ("email", "e mail", "mail", "courriel", "correo", "adresse email", "adresse mail", "correo electronico"),
    "phone": ("phone", "telephone", "tel", "telefone", "telefono", "mobile", "whatsapp", "celular", "telemovel"),
    "trade": ("trade", "metier", "secteur", "activite", "activity", "category", "categorie", "niche", "ramo", "sector", "industry", "rubro"),
    "place": ("place", "ville", "city", "cidade", "ciudad", "lieu", "commune", "localite", "localisation", "location"),
    "country": ("country", "pays", "pais", "code pays", "country code"),
    "region": ("region", "canton", "province", "state", "etat", "estado", "departement"),
    "address": ("address", "adresse", "endereco", "direccion", "rua", "rue"),
    "source_url": ("source url", "source", "origine", "url source", "lien source", "reference"),
    "notes": ("notes", "note", "commentaire", "commentaires", "observacao", "observacoes", "remarks", "comentario"),
}

_COUNTRY_NAMES: dict[str, str] = {
    "france": "fr", "suisse": "ch", "switzerland": "ch", "schweiz": "ch", "belgique": "be", "belgium": "be",
    "belgie": "be", "luxembourg": "lu", "monaco": "mc", "canada": "ca", "quebec": "ca", "bresil": "br",
    "brasil": "br", "brazil": "br", "portugal": "pt", "espagne": "es", "espana": "es", "spain": "es",
    "chili": "cl", "chile": "cl", "argentine": "ar", "argentina": "ar", "mexique": "mx", "mexico": "mx",
    "colombie": "co", "colombia": "co", "perou": "pe", "peru": "pe", "uruguay": "uy",
}


def _fold_header(raw: str) -> str:
    s = unicodedata.normalize("NFKD", (raw or "").strip().lower())
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _detect_delimiter(sample: str) -> str:
    first_lines = "\n".join(sample.splitlines()[:10])
    try:
        dialect = csv.Sniffer().sniff(first_lines, delimiters=";,\t|")
        return dialect.delimiter
    except csv.Error:
        counts = {d: first_lines.count(d) for d in (";", ",", "\t", "|")}
        best = max(counts, key=counts.get)
        return best if counts[best] > 0 else ","


def _norm_country(raw: str) -> tuple[str, str]:
    """Retourne `(country_iso2, implied_region)` depuis un nom de pays ou code ISO."""
    folded = _fold_header(raw)
    if not folded:
        return "", ""
    if folded == "quebec":
        return "ca", "qc"
    if len(folded) == 2 and folded.isalpha():
        return folded, ""
    return _COUNTRY_NAMES.get(folded, ""), ""


def parse_csv(text: str) -> tuple[list[dict[str, Any]], int]:
    """Lit un export CSV (séparateur `,`, `;`, tabulation ou `|`, en-têtes FR/EN/ES/PT).

    Retourne `(items, skipped)`. Si aucune colonne n'est reconnue, tente `parse_pasted`.
    """
    cleaned = (text or "").lstrip("\ufeff").strip()
    if not cleaned:
        return [], 0
    delim = _detect_delimiter(cleaned)
    rows = list(csv.reader(io.StringIO(cleaned), delimiter=delim))
    if not rows:
        return [], 0

    header_map: dict[str, int] = {}
    first = rows[0]
    for idx, col in enumerate(first):
        folded = _fold_header(col)
        for field, aliases in _CSV_ALIASES.items():
            if field not in header_map and folded in aliases:
                header_map[field] = idx
                break

    if not header_map or not ({"website", "email", "name"} & set(header_map)):
        # Pas d'en-tête reconnu : on essaie le parseur de lignes collées.
        pasted = parse_pasted(cleaned)
        if pasted:
            return pasted, max(0, len([r for r in rows if any(c.strip() for c in r)]) - len(pasted))
        return [], len(rows)

    def cell(row: list[str], field: str) -> str:
        idx = header_map.get(field)
        if idx is None or idx >= len(row):
            return ""
        return (row[idx] or "").strip()

    out: list[dict[str, Any]] = []
    skipped = 0
    seen_hosts: set[str] = set()
    seen_emails: set[str] = set()

    for row in rows[1:]:
        if not any((c or "").strip() for c in row):
            continue
        raw_site = cell(row, "website")
        website = ""
        hk = ""
        if raw_site:
            try:
                website, _ = normalize_url(re.sub(r"\s+", "", raw_site))
                hk = site_key(website)
            except ValueError:
                website = ""
        email = normalize_email(cell(row, "email"))
        name = cell(row, "name") or hk
        if not website and not (name and email):
            skipped += 1
            continue
        if (hk and hk in seen_hosts) or (email and email in seen_emails):
            skipped += 1
            continue
        if hk:
            seen_hosts.add(hk)
        if email:
            seen_emails.add(email)

        country, implied_region = _norm_country(cell(row, "country"))
        region = cell(row, "region") or implied_region
        item: dict[str, Any] = {
            "name": name[:120],
            "website": website,
            "host_key": hk,
            "email": email,
            "phone": cell(row, "phone")[:80],
            "trade": cell(row, "trade")[:80],
            "place": cell(row, "place")[:100],
            "address": cell(row, "address")[:160],
            "source_url": cell(row, "source_url")[:500],
            "notes": cell(row, "notes")[:1000],
            "osm_ref": "",
            "origin": "csv",
        }
        if country:
            item["country"] = country
            if region:
                it_lang, it_loc = message_locale(country, region)
            else:
                it_lang, it_loc = message_locale(country, "")
            item["lang"] = it_lang
            item["locale"] = it_loc
        out.append(item)
    return out, skipped
