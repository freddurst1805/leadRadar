"""Recherche de commerces par métier et par ville dans OpenStreetMap (données libres, API publiques).

Deux appels par recherche : Nominatim pour situer la ville, Overpass pour lister les commerces.
Aucune page n'est aspirée : on lit seulement les fiches déjà publiées dans OpenStreetMap.
"""
from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .audit import normalize_url, site_key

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

# Langue du message selon le pays de la ville.
LANG_BY_COUNTRY = {
    "fr": "fr", "be": "fr", "ch": "fr", "lu": "fr", "mc": "fr", "ca": "en",
    "br": "pt", "pt": "pt", "ao": "pt", "mz": "pt",
    "es": "es", "cl": "es", "ar": "es", "mx": "es", "co": "es", "pe": "es", "uy": "es", "py": "es",
    "bo": "es", "ec": "es", "ve": "es", "cr": "es", "pa": "es", "do": "es", "gt": "es",
}
# Régions dont la langue n'est pas celle du reste du pays (codes ISO pays-région, tels que les donne OpenStreetMap).
# Seul le Québec est francophone au Canada. La Flandre parle néerlandais : un message en français y passe mal,
# l'anglais est mieux reçu.
LANG_BY_REGION = {"ca-qc": "fr", "be-vlg": "en"}


def message_lang(country: str, region: str) -> str:
    """Langue du message de prospection pour une ville, d'après son pays et sa région."""
    return LANG_BY_REGION.get(f"{country}-{region}".lower(), LANG_BY_COUNTRY.get(country, "en"))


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
    return {
        "query": q,
        "name": (best.get("name") or q),
        "display_name": best.get("display_name") or q,
        "country": country,
        "region": region,
        "lang": message_lang(country, region),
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
        out.append({
            "name": name[:120],
            "website": website,
            "host_key": host,
            "phone": _first(tags, "phone", "contact:phone", "contact:mobile", "mobile"),
            "email": _first(tags, "email", "contact:email").lower(),
            "address": ", ".join(x for x in (street, city) if x)[:160],
            "osm_ref": f"{el.get('type', 'node')}/{el.get('id')}",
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
