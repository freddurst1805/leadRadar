"""Atout France : liste officielle des hébergements touristiques classés en France.

Données ouvertes (Licence Ouverte), un fichier CSV national mis à jour chaque jour par Atout France et
référencé sur data.gouv.fr : hôtels, résidences de tourisme, villages de vacances, auberges collectives,
campings et parcs résidentiels de loisirs, avec leur commune et leur site internet (pas d'e-mail : le
diagnostic du site va le chercher sur ses pages de contact).

Le fichier est téléchargé une fois dans `data/atout-france/`, puis rafraîchi quand il a plus de 30 jours.
"""
from __future__ import annotations

import csv
import hashlib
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

log = logging.getLogger("leadradar.prospection.atout_france")

CSV_URL = "https://data.classement.atout-france.fr/static/exportHebergementsClasses/hebergements_classes.csv"
USER_AGENT = "LeadRadar/1.0"
MAX_AGE_DAYS = 30
MAX_DOWNLOAD_BYTES = 30_000_000
FILE_NAME = "hebergements_classes.csv"

# Métier de la prospection → typologies du fichier (comparées sans accents ni majuscules).
TRADES: dict[str, set[str]] = {
    "hotel": {"hotel de tourisme", "residence de tourisme", "village de vacances", "auberge collective"},
    "camping": {"camping", "parc residentiel de loisirs"},
}
# Un même site déclaré pour au moins ce nombre d'établissements en France est celui d'une chaîne
# (groupe hôtelier, réseau de campings) : pas une cible pour un développeur indépendant.
CHAIN_MIN = 3


class AtoutFranceError(Exception):
    """Erreur lisible par l'utilisateur."""


def ensure_file(folder: Path, force: bool = False) -> Path:
    """Retourne le CSV local, en le téléchargeant s'il manque ou s'il a plus de 30 jours.

    Si le site ne répond pas mais qu'un fichier existe déjà, on garde l'ancien.
    """
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / FILE_NAME
    fresh = target.exists() and (time.time() - target.stat().st_mtime) < MAX_AGE_DAYS * 86400
    if fresh and not force:
        return target
    try:
        req = urllib.request.Request(CSV_URL, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
        tmp = target.with_suffix(".part")
        with urllib.request.urlopen(req, timeout=120) as resp, open(tmp, "wb") as fh:
            total = 0
            while chunk := resp.read(1 << 16):
                total += len(chunk)
                if total > MAX_DOWNLOAD_BYTES:
                    raise AtoutFranceError("Le fichier Atout France est anormalement gros, téléchargement abandonné.")
                fh.write(chunk)
        head = tmp.read_bytes()[:2000].decode("utf-8-sig", errors="replace")
        if "NOM COMMERCIAL" not in head or "COMMUNE" not in head:
            tmp.unlink(missing_ok=True)
            raise AtoutFranceError("Le fichier Atout France a changé de format : colonnes introuvables.")
        tmp.replace(target)
        log.info("Liste Atout France téléchargée (%d octets)", total)
    except AtoutFranceError:
        if not target.exists():
            raise
    except OSError as e:
        log.warning("Téléchargement Atout France impossible : %s", e)
        if not target.exists():
            raise AtoutFranceError(f"La liste Atout France n'a pas pu être téléchargée ({type(e).__name__}).") from e
    return target


def _rows(path: Path) -> list[dict[str, str]]:
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")
    reader = csv.DictReader(io.StringIO(text), delimiter=";")
    # En-têtes comparés sans accents : « TYPOLOGIE ÉTABLISSEMENT » → « typologie etablissement »
    out = []
    for r in reader:
        out.append({fold(k): (v or "").strip() for k, v in r.items() if k})
    return out


def _website(raw: str) -> tuple[str, str]:
    raw = re.sub(r"\s+", "", raw or "")
    if raw in ("", "-") or "." not in raw.strip(".-") or "@" in raw:
        return "", ""
    try:
        url, _ = normalize_url(raw.lower() if raw.isupper() else raw)
        return url, site_key(url)
    except ValueError:
        return "", ""


def _commune(text: str) -> str:
    """« Saint-Tropez » et « SAINT TROPEZ » comparés de la même façon ; Paris, Lyon et Marseille sont
    inscrits par arrondissement (« MARSEILLE 1ER ARRONDISSEMENT ») : on les ramène à la ville."""
    name = re.sub(r"[\s\-']+", " ", fold(text)).strip()
    return re.sub(r" \d+ ?(er|e|eme)? arrondissement$", "", name)


def find_businesses(folder: Path, trade_id: str, city: str) -> list[dict[str, Any]]:
    """Établissements classés d'une commune pour un métier, au format des commerces de `finder`."""
    types = TRADES[trade_id]
    rows = _rows(ensure_file(folder))
    sites = [_website(r.get("site internet", "")) for r in rows]
    chains = {k for k, n in Counter(k for _, k in sites if k).items() if n >= CHAIN_MIN}
    wanted = _commune(city)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for r, (website, key) in zip(rows, sites):
        if _commune(r.get("commune", "")) != wanted or fold(r.get("typologie etablissement", "")) not in types:
            continue
        if key and key in chains:
            continue
        name = pretty_name(r.get("nom commercial", ""))[:120]
        address = " ".join(x for x in (r.get("adresse", ""), r.get("code postal", ""), pretty_name(r.get("commune", ""))) if x and x != "-")
        ref = "atout-france/" + hashlib.sha1(f"{name}|{address}".encode("utf-8")).hexdigest()[:12]
        ident = key or ref
        if ident in seen:
            continue
        seen.add(ident)
        out.append({
            "name": name or ident,
            "website": website,
            "host_key": key,
            "phone": "",
            "email": "",
            "address": address[:160],
            "osm_ref": ref,
            "origin": "atout-france",
            "country": "fr",
            "locale": "fr-FR",
            "source_url": "https://www.classement.atout-france.fr/",
        })
    return out
