"""SIT Québec (Tourisme Québec / Données Québec) : hôtels et gîtes touristiques officiels.

Données ouvertes (CC BY 4.0) sur donneesquebec.ca, mises à jour en continu :
hôtels et gîtes touristiques avec municipalité, téléphone, site internet et courriel.
Chaque fiche conserve l'URL du jeu de données officiel dans `source_url` (conformité LCAP).

Les CSV sont téléchargés une fois dans `data/quebec-sit/`, puis rafraîchis après 30 jours.
"""
from __future__ import annotations

import csv
import io
import logging
import re
import time
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any

from .audit import normalize_url, site_key
from .cadastur import fold, pretty_name
from .deliverability import normalize_email

DATASETS: tuple[dict[str, str], ...] = (
    {
        "file": "sit-quebec-hotels.csv",
        "csv_url": "https://www.donneesquebec.ca/recherche/dataset/2125099f-486b-422d-bc23-f46864d9b41c/resource/8ea2fd71-b4e7-4cef-95fc-c36d4a0c44d3/download/sit-quebec-hotels.csv",
        "page_url": "https://www.donneesquebec.ca/recherche/dataset/hotels-sit-quebec",
    },
    {
        "file": "sit-quebec-gites-touristiques.csv",
        "csv_url": "https://www.donneesquebec.ca/recherche/dataset/4abae523-83b7-4591-868c-aee836d8e9bc/resource/e3a84482-a18c-48da-8302-4aa393b8a6cf/download/sit-quebec-gites-touristiques.csv",
        "page_url": "https://www.donneesquebec.ca/recherche/dataset/gites-touristiques-sit-quebec",
    },
)
USER_AGENT = "LeadRadar/1.0"
MAX_AGE_DAYS = 30
MAX_DOWNLOAD_BYTES = 25_000_000
ORIGIN = "quebec-sit"
TRADES = {"hotel"}
CHAIN_MIN = 3

log = logging.getLogger("leadradar.prospection.quebec_sit")


class QuebecSITError(Exception):
    pass


def _ensure_one(folder: Path, ds: dict[str, str], force: bool = False) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / ds["file"]
    fresh = target.exists() and (time.time() - target.stat().st_mtime) < MAX_AGE_DAYS * 86400
    if fresh and not force:
        return target
    tmp = target.with_suffix(".part")
    try:
        req = urllib.request.Request(ds["csv_url"], headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
        with urllib.request.urlopen(req, timeout=60) as resp, open(tmp, "wb") as fh:
            total = 0
            while chunk := resp.read(1 << 16):
                total += len(chunk)
                if total > MAX_DOWNLOAD_BYTES:
                    raise QuebecSITError("Fichier SIT Québec trop volumineux.")
                fh.write(chunk)
        head = tmp.read_bytes()[:2000].decode("utf-8-sig", errors="replace")
        if "NomEtablissement" not in head or "Municipalite" not in head:
            tmp.unlink(missing_ok=True)
            raise QuebecSITError("Format SIT Québec inattendu.")
        tmp.replace(target)
        log.info("Fichier SIT Québec téléchargé : %s (%d octets)", ds["file"], total)
    except QuebecSITError:
        if not target.exists():
            raise
    except Exception as e:
        tmp.unlink(missing_ok=True)
        if not target.exists():
            raise QuebecSITError(f"Téléchargement impossible ({type(e).__name__}).") from e
        log.warning("Rafraîchissement SIT Québec impossible, ancien fichier conservé : %s", e)
    return target


def parse_rows(text: str, place_name: str, *, source_url: str = "") -> list[dict[str, Any]]:
    wanted = fold(place_name)
    if not wanted:
        return []
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")), delimiter=";")
    rows = list(reader)

    sites: list[tuple[str, str]] = []
    host_counts: Counter[str] = Counter()
    for r in rows:
        raw_site = re.sub(r"\s+", "", r.get("SiteInternet") or "")
        website = ""
        hk = ""
        if "." in raw_site and "@" not in raw_site:
            try:
                website, _ = normalize_url(raw_site)
                hk = site_key(website)
                if hk:
                    host_counts[hk] += 1
            except ValueError:
                website = ""
        sites.append((website, hk))
    chains = {hk for hk, n in host_counts.items() if n >= CHAIN_MIN}

    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for r, (website, hk) in zip(rows, sites):
        muni = fold(r.get("Municipalite") or "")
        mrc = fold(r.get("MRC") or "")
        reg = fold(r.get("RegionTouristique") or "")
        if wanted not in (muni, mrc, reg):
            continue
        if hk and hk in chains:
            continue
        uid = (r.get("IdentifiantUnique") or "").strip()
        ref = f"sitqc:{uid}" if uid else ""
        name = pretty_name((r.get("NomEtablissement") or "").strip())[:120]
        if not name:
            continue
        ident = hk or ref or fold(name)
        if ident in seen:
            continue
        seen.add(ident)
        addr = " ".join(x for x in ((r.get("NumeroVoie") or "").strip(), (r.get("Municipalite") or "").strip(), (r.get("CodePostal") or "").strip()) if x)
        out.append({
            "name": name,
            "website": website,
            "host_key": hk,
            "phone": (r.get("TelephonePrincipal") or "").strip()[:80],
            "email": normalize_email(r.get("Courriel") or ""),
            "address": addr[:160],
            "place": (r.get("Municipalite") or place_name).strip(),
            "osm_ref": ref,
            "origin": ORIGIN,
            "country": "ca",
            "locale": "fr-CA",
            "playbook_id": "hotellerie-tourisme",
            "source_url": source_url or "https://www.donneesquebec.ca/",
        })
    return out


def find_businesses(folder: Path, trade_id: str, place_name: str) -> list[dict[str, Any]]:
    if trade_id not in TRADES:
        return []
    combined: list[dict[str, Any]] = []
    seen: set[str] = set()
    last_err: Exception | None = None
    for ds in DATASETS:
        try:
            path = _ensure_one(folder, ds)
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            for item in parse_rows(text, place_name, source_url=ds["page_url"]):
                key = item["host_key"] or item["osm_ref"] or fold(item["name"])
                if key not in seen:
                    seen.add(key)
                    combined.append(item)
        except QuebecSITError as e:
            last_err = e
    if not combined and last_err is not None:
        raise last_err
    return combined
