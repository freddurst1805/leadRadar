"""Turismo de Portugal (RNET) : registre officiel des empreendimentos turísticos au Portugal.

Données ouvertes (dadosabertos.turismodeportugal.pt), CSV national mis à jour régulièrement :
hôtels, pousadas, aparthotels, turismo rural / habitação, aldeamentos, campings, avec site web
ET adresse e-mail directement dans le fichier.

Le fichier est téléchargé une fois dans `data/portugal-rnt/`, puis rafraîchi après 30 jours.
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

CSV_URL = "https://dadosabertos.turismodeportugal.pt/api/download/v1/items/84912bbcfc7041eba5722a6f52b6bddf/csv?layers=0"
SOURCE_URL = "https://dadosabertos.turismodeportugal.pt/maps/turismoportugal::empreendimentos-tur%C3%ADsticos-existentes"
USER_AGENT = "LeadRadar/1.0"
MAX_AGE_DAYS = 30
MAX_DOWNLOAD_BYTES = 40_000_000
FILE_NAME = "empreendimentos_turisticos.csv"
ORIGIN = "portugal-rnt"
CHAIN_MIN = 3

log = logging.getLogger("leadradar.prospection.portugal_rnt")

TRADES: dict[str, set[str]] = {
    "hotel": {
        "hotel", "hotel apartamento", "hotelapartamento", "pousada", "estabelecimento hoteleiro",
        "estabelecimentohoteleiro", "aldeamento turistico", "aldeamentoturistico",
        "apartamento turistico", "apartamentoturistico", "conjunto turistico", "conjuntoturistico",
        "turismo de habitacao", "turismodehabitacao", "casa de campo", "casadecampo",
        "agroturismo", "hotel rural", "hotelrural",
    },
    "camping": {
        "parque de campismo", "parque de campismo e de caravanismo", "parquedecampismo",
        "parquedecampismoedecaravanismo", "campismo",
    },
}


class PortugalRNTError(Exception):
    pass


def ensure_file(folder: Path, force: bool = False) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / FILE_NAME
    fresh = target.exists() and (time.time() - target.stat().st_mtime) < MAX_AGE_DAYS * 86400
    if fresh and not force:
        return target
    tmp = target.with_suffix(".part")
    try:
        req = urllib.request.Request(CSV_URL, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
        with urllib.request.urlopen(req, timeout=90) as resp, open(tmp, "wb") as fh:
            total = 0
            while chunk := resp.read(1 << 16):
                total += len(chunk)
                if total > MAX_DOWNLOAD_BYTES:
                    raise PortugalRNTError("Le fichier Turismo de Portugal est trop volumineux.")
                fh.write(chunk)
        head = tmp.read_bytes()[:2000].decode("utf-8-sig", errors="replace")
        if "Denominacao" not in head or "Concelho" not in head:
            tmp.unlink(missing_ok=True)
            raise PortugalRNTError("Le fichier Turismo de Portugal a changé de format.")
        tmp.replace(target)
        log.info("Registre Turismo de Portugal téléchargé (%d octets)", total)
    except PortugalRNTError:
        if not target.exists():
            raise
    except Exception as e:
        tmp.unlink(missing_ok=True)
        if not target.exists():
            raise PortugalRNTError(f"Téléchargement impossible ({type(e).__name__}).") from e
        log.warning("Rafraîchissement Turismo de Portugal impossible, ancien fichier conservé : %s", e)
    return target


def _type_matches(raw_type: str, allowed: set[str], trade_id: str) -> bool:
    t = fold(raw_type).replace("-", " ")
    compact = t.replace(" ", "")
    if t in allowed or compact in allowed:
        return True
    if trade_id == "camping":
        return "campism" in compact or "caravan" in compact
    if trade_id == "hotel":
        return any(k in compact for k in ("hotel", "pousada", "turism", "casadecampo", "aldeament", "apartament", "quinta"))
    return False


def parse_rows(text: str, trade_id: str, place_name: str) -> list[dict[str, Any]]:
    types = TRADES.get(trade_id)
    if not types:
        return []
    wanted = fold(place_name)
    if not wanted:
        return []

    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    rows = list(reader)

    sites: list[tuple[str, str]] = []
    host_counts: Counter[str] = Counter()
    for r in rows:
        raw_site = re.sub(r"\s+", "", r.get("Website") or "")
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
        concelho = fold(r.get("Concelho") or "")
        localidade = fold(r.get("LocalidadeCP") or "")
        distrito = fold(r.get("Distrito") or "")
        if wanted not in (concelho, localidade, distrito):
            continue
        if not _type_matches(r.get("TipologiaET") or "", types, trade_id):
            continue
        if hk and hk in chains:
            continue
        nr = (r.get("NrRNET") or "").strip()
        ref = f"rnet:{nr}" if nr else ""
        name = pretty_name((r.get("Denominacao") or "").strip())[:120]
        if not name:
            continue
        ident = hk or ref or fold(name)
        if ident in seen:
            continue
        seen.add(ident)
        addr = " ".join(x for x in ((r.get("Endereco") or "").strip(), (r.get("CodigoPostal") or "").strip(), (r.get("LocalidadeCP") or "").strip()) if x)
        out.append({
            "name": name,
            "website": website,
            "host_key": hk,
            "phone": "",
            "email": normalize_email(r.get("Email") or ""),
            "address": addr[:160],
            "place": pretty_name((r.get("Concelho") or place_name).strip()),
            "osm_ref": ref,
            "origin": ORIGIN,
            "country": "pt",
            "locale": "pt-PT",
            "playbook_id": "hotellerie-tourisme",
            "source_url": SOURCE_URL,
        })
    return out


def find_businesses(folder: Path, trade_id: str, place_name: str) -> list[dict[str, Any]]:
    if trade_id not in TRADES:
        return []
    path = ensure_file(folder)
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    return parse_rows(text, trade_id, place_name)
