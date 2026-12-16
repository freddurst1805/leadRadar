"""Connecteur Google Places API (New) — recherche transverse tous pays (bibliothèque standard).

Nécessite une clé Google Cloud avec « Places API (New) » activée (stockée masquée dans les réglages).
Un FieldMask strict est envoyé pour rester sur les champs utiles (nom, site, téléphone, adresse, statut, note).
Seuls les établissements `OPERATIONAL` sont retenus.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any, Callable

from .audit import normalize_url, site_key
from .finder import message_locale

ENDPOINT = "https://places.googleapis.com/v1/places:searchText"
FIELD_MASK = ",".join((
    "places.id",
    "places.displayName",
    "places.formattedAddress",
    "places.websiteUri",
    "places.internationalPhoneNumber",
    "places.businessStatus",
    "places.rating",
    "places.userRatingCount",
    "places.googleMapsUri",
    "places.addressComponents",
    "nextPageToken",
))
ORIGIN = "google-places"

_REGION_NORMALIZE = {
    "vlaams gewest": "vlg", "flanders": "vlg", "flandre": "vlg", "vlaanderen": "vlg",
    "wallonie": "wal", "wallonia": "wal", "région wallonne": "wal",
    "bruxelles": "bru", "brussels": "bru",
    "québec": "qc", "quebec": "qc",
}


class PlacesError(Exception):
    pass


def _extract_location(components: list[dict[str, Any]]) -> tuple[str, str, str]:
    """Retourne `(country_iso2, region_code, city)` depuis `addressComponents`."""
    country = ""
    region = ""
    city = ""
    for comp in components or []:
        types = set(comp.get("types") or [])
        short = str(comp.get("shortText") or "").strip()
        long_t = str(comp.get("longText") or "").strip()
        if "country" in types and short:
            country = short.lower()
        elif "administrative_area_level_1" in types and (short or long_t):
            low_l = long_t.lower()
            region = _REGION_NORMALIZE.get(low_l) or _REGION_NORMALIZE.get(short.lower()) or short.lower()
        elif not city and ("locality" in types or "postal_town" in types):
            city = long_t or short
    return country, region, city


def parse_places_response(
    places: list[dict[str, Any]],
    *,
    include_no_site: bool = False,
    fallback_place: str = "",
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for pl in places or []:
        status = str(pl.get("businessStatus") or "OPERATIONAL").upper()
        if status != "OPERATIONAL":
            continue
        name = str((pl.get("displayName") or {}).get("text") or "").strip()
        if not name:
            continue
        raw_site = str(pl.get("websiteUri") or "").strip()
        website = ""
        hk = ""
        if raw_site:
            try:
                website, _ = normalize_url(raw_site)
                hk = site_key(website)
            except ValueError:
                website = ""
        if not website and not include_no_site:
            continue
        pid = str(pl.get("id") or "").strip()
        ref = f"gplace:{pid}" if pid else ""
        dedup = hk or ref or name.lower()
        if dedup in seen:
            continue
        seen.add(dedup)
        country, region, city = _extract_location(pl.get("addressComponents") or [])
        lang, locale = message_locale(country, region) if country else ("en", "en")
        rating = pl.get("rating")
        rcount = pl.get("userRatingCount")
        note = ""
        if rating is not None:
            note = f"Google : {str(rating).replace('.', ',')}/5" + (f" ({rcount} avis)" if rcount else "")
        out.append({
            "name": name[:120],
            "website": website,
            "host_key": hk,
            "phone": str(pl.get("internationalPhoneNumber") or "").strip()[:80],
            "email": "",
            "address": str(pl.get("formattedAddress") or "").strip()[:160],
            "place": city or fallback_place,
            "country": country,
            "lang": lang,
            "locale": locale,
            "osm_ref": ref,
            "origin": ORIGIN,
            "source_url": str(pl.get("googleMapsUri") or "https://maps.google.com/")[:500],
            "notes": note,
        })
    return out


def search_places(
    query: str,
    api_key: str,
    *,
    max_results: int = 60,
    include_no_site: bool = False,
    language_code: str = "fr",
    should_stop: Callable[[], bool] = lambda: False,
) -> list[dict[str, Any]]:
    """Recherche textuelle Google Places API (New), paginée jusqu'à 60 résultats (3 × 20)."""
    q = (query or "").strip()
    key = (api_key or "").strip()
    if len(q) < 2:
        raise PlacesError("Indique une recherche (ex. « boutique hotel Porto » ou « agence web Genève »).")
    if not key:
        raise PlacesError("Renseigne d'abord ta clé Google Places API (New) dans les réglages.")

    max_pages = max(1, min(3, (int(max_results or 60) + 19) // 20))
    all_raw: list[dict[str, Any]] = []
    page_token = ""
    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": key,
        "X-Goog-FieldMask": FIELD_MASK,
        "User-Agent": "LeadRadar/1.0",
    }
    for page_idx in range(max_pages):
        if should_stop():
            break
        body: dict[str, Any] = {"textQuery": q, "pageSize": 20}
        if language_code:
            body["languageCode"] = language_code[:5]
        if page_token:
            body["pageToken"] = page_token
        req = urllib.request.Request(ENDPOINT, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as e:
            detail = e.read(300).decode("utf-8", errors="replace")
            if e.code in (401, 403):
                raise PlacesError("Clé Google Places refusée : vérifie la clé et que « Places API (New) » est activée.") from e
            if e.code == 429:
                raise PlacesError("Quota Google Places dépassé temporairement.") from e
            raise PlacesError(f"Erreur Google Places (HTTP {e.code}) : {detail[:160]}") from e
        except (OSError, ValueError) as e:
            raise PlacesError(f"Google Places injoignable ({type(e).__name__}).") from e

        all_raw.extend(data.get("places") or [])
        page_token = str(data.get("nextPageToken") or "").strip()
        if not page_token or page_idx + 1 >= max_pages:
            break
        time.sleep(0.4)

    return parse_places_response(all_raw, include_no_site=include_no_site)[:max_results]
