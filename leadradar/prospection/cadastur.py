"""Cadastur : registre officiel brésilien des prestataires touristiques (ministère du Tourisme).

Données ouvertes (licence ODbL), un classeur national par activité publié chaque trimestre sur
dados.turismo.gov.br, avec pour chaque établissement son nom, sa ville, son téléphone, son e-mail et son
site déclarés. L'inscription est obligatoire pour les hébergements et les agences : c'est bien plus complet
qu'OpenStreetMap (346 hébergements à Búzios, contre 25 fiches avec site dans OpenStreetMap).

Classeurs utilisés, par métier de la prospection : hébergements, campings, agences de tourisme,
restaurants / cafés / bars (tous au même format). Chacun est téléchargé une fois dans `data/cadastur/`,
puis rafraîchi quand il a plus de 60 jours.
Il est lu avec la bibliothèque standard (un .xlsx est une archive zip de fichiers XML).
"""
from __future__ import annotations

import json
import logging
import re
import time
import unicodedata
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

from .audit import normalize_url, site_key

log = logging.getLogger("leadradar.prospection.cadastur")

PACKAGE_API = "https://dados.turismo.gov.br/api/3/action/package_show?id={package}"

# Métier de la prospection → classeur Cadastur (jeu de données, nom du fichier local, types gardés).
# Le classeur des restaurants mêle restaurants, bars et cafétérias : la colonne « Tipo » les sépare.
REGISTRIES: dict[str, dict[str, Any]] = {
    "hotel": {"package": "meios-de-hospedagem", "file": "meio-de-hospedagem", "label": "hébergements"},
    "camping": {"package": "acampamento-turistico", "file": "acampamento-turistico", "label": "campings"},
    "travel": {"package": "agencia-de-turismo", "file": "agencia-de-turismo", "label": "agences de tourisme"},
    "restaurant": {"package": "restaurantes-cafeterias-e-bares", "file": "restaurante", "label": "restaurants",
                   "kinds": {"restaurante", "similar"}},
    "cafe": {"package": "restaurantes-cafeterias-e-bares", "file": "restaurante", "label": "cafés et bars",
             "kinds": {"bar", "cafeteria"}},
}
USER_AGENT = "LeadRadar/1.0"
MAX_AGE_DAYS = 60
MAX_DOWNLOAD_BYTES = 40_000_000
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"

# En-têtes du classeur → noms internes. Comparés sans accents ni majuscules, pour survivre à une retouche.
COLUMNS = {
    "nome fantasia": "name",
    "situacao cadastral": "registration",
    "situacao da atividade": "activity",
    "endereco completo receita federal": "address",
    "uf": "uf",
    "municipio": "city",
    "telefone comercial": "phone",
    "e-mail comercial": "email",
    "website": "website",
    "tipo de hospedagem": "type",
    "numero de inscricao do cnpj": "cnpj",
    "tipo": "kind",
}
SMALL_WORDS = {"de", "da", "do", "das", "dos", "e", "del", "la", "le", "du", "di"}


class CadasturError(Exception):
    """Erreur lisible par l'utilisateur."""


def fold(text: str) -> str:
    """Minuscules sans accents : « Armação dos Búzios » → « armacao dos buzios »."""
    norm = unicodedata.normalize("NFKD", str(text or ""))
    return re.sub(r"\s+", " ", "".join(c for c in norm if not unicodedata.combining(c)).lower()).strip()


def pretty_name(raw: str) -> str:
    """Le registre écrit tout en capitales : « POUSADA DON QUIJOTE » → « Pousada Don Quijote »."""
    # Les micro-entrepreneurs sont inscrits sous « 41.400.117 Prénom Nom » : le numéro n'a rien à faire dans un message.
    raw = re.sub(r"^\d{2}\.\d{3}\.\d{3}\s+", "", (raw or "").strip())
    words = re.sub(r"\s+", " ", raw).strip().split(" ")
    if any(w != w.upper() for w in words):
        return " ".join(words)  # déjà en casse mixte : on n'y touche pas
    out = []
    for i, w in enumerate(words):
        low = w.lower()
        out.append(low if i and low in SMALL_WORDS else low[:1].upper() + low[1:])
    return " ".join(out)


# --------------------------------------------------------------------------- Téléchargement

def _latest_resource(package: str) -> dict[str, str]:
    req = urllib.request.Request(PACKAGE_API.format(package=package), headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    resources = [r for r in (data.get("result") or {}).get("resources") or [] if str(r.get("url", "")).lower().endswith(".xlsx")]
    if not resources:
        raise CadasturError("Le portail Cadastur ne propose plus de classeur .xlsx.")
    best = max(resources, key=lambda r: r.get("created") or "")
    url = str(best["url"])
    if not url.startswith("https://dados.turismo.gov.br/"):
        raise CadasturError("Adresse de téléchargement Cadastur inattendue.")
    return {"url": url, "name": str(best.get("name") or ""), "created": str(best.get("created") or "")}


def _cache_name(registry: dict[str, Any]) -> str:
    # Le cache des hébergements garde son ancien nom, pour ne pas relire le classeur déjà téléchargé.
    return "lodgings.json" if registry["file"] == "meio-de-hospedagem" else f"{registry['file']}.json"


def ensure_file(folder: Path, force: bool = False, registry: dict[str, Any] | None = None) -> Path:
    """Retourne le classeur local, en le téléchargeant s'il manque ou s'il a plus de 60 jours.

    Si le portail ne répond pas mais qu'un classeur existe déjà, on garde l'ancien.
    """
    registry = registry or REGISTRIES["hotel"]
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{registry['file']}.xlsx"
    fresh = target.exists() and (time.time() - target.stat().st_mtime) < MAX_AGE_DAYS * 86400
    if fresh and not force:
        return target
    try:
        res = _latest_resource(registry["package"])
        req = urllib.request.Request(res["url"], headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
        tmp = target.with_suffix(".part")
        with urllib.request.urlopen(req, timeout=120) as resp, open(tmp, "wb") as fh:
            total = 0
            while chunk := resp.read(1 << 16):
                total += len(chunk)
                if total > MAX_DOWNLOAD_BYTES:
                    raise CadasturError("Le classeur Cadastur est anormalement gros, téléchargement abandonné.")
                fh.write(chunk)
        with zipfile.ZipFile(tmp) as z:  # refuse un fichier qui n'est pas un classeur
            if "xl/workbook.xml" not in z.namelist():
                raise CadasturError("Le fichier Cadastur reçu n'est pas un classeur Excel.")
        tmp.replace(target)
        (folder / f"{registry['file']}.source.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        (folder / _cache_name(registry)).unlink(missing_ok=True)
        log.info("Classeur Cadastur téléchargé : %s", res["name"])
    except CadasturError:
        if not target.exists():
            raise
    except (OSError, ValueError, zipfile.BadZipFile) as e:
        log.warning("Téléchargement Cadastur impossible : %s", e)
        if not target.exists():
            raise CadasturError(f"Le registre Cadastur n'a pas pu être téléchargé ({type(e).__name__}).") from e
    return target


# --------------------------------------------------------------------------- Lecture du classeur

def _col_index(ref: str) -> int:
    n = 0
    for ch in ref:
        if not ch.isalpha():
            break
        n = n * 26 + (ord(ch.upper()) - 64)
    return n - 1


def read_rows(path: Path) -> list[dict[str, str]]:
    """Lit la première feuille : une liste de dictionnaires limités aux colonnes utiles."""
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            with z.open("xl/sharedStrings.xml") as fh:
                for _, el in ET.iterparse(fh):
                    if el.tag == NS + "si":
                        shared.append("".join(t.text or "" for t in el.iter(NS + "t")))
                        el.clear()
        sheets = sorted(n for n in names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n))
        if not sheets:
            raise CadasturError("Classeur Cadastur sans feuille de données.")
        mapping: dict[int, str] = {}
        rows: list[dict[str, str]] = []
        with z.open(sheets[0]) as fh:
            for _, el in ET.iterparse(fh):
                if el.tag != NS + "row":
                    continue
                cells: dict[int, str] = {}
                for c in el.iter(NS + "c"):
                    v = c.find(NS + "v")
                    kind = c.get("t")
                    if kind == "s" and v is not None and v.text:
                        val = shared[int(v.text)]
                    elif kind == "inlineStr":
                        val = "".join(x.text or "" for x in c.iter(NS + "t"))
                    else:
                        val = (v.text or "") if v is not None else ""
                    cells[_col_index(c.get("r") or "A")] = val.strip()
                el.clear()
                if not mapping:
                    found = {i: COLUMNS[fold(v)] for i, v in cells.items() if fold(v) in COLUMNS}
                    if {"name", "city", "website"} <= set(found.values()):
                        mapping = found
                    continue
                rows.append({key: cells.get(i, "") for i, key in mapping.items()})
        if not mapping:
            raise CadasturError("Le classeur Cadastur a changé de format : colonnes introuvables.")
        return rows


def load_rows(folder: Path, registry: dict[str, Any]) -> list[dict[str, str]]:
    """Toutes les lignes d'un classeur, avec un cache JSON pour ne lire le classeur qu'une fois."""
    xlsx = ensure_file(folder, registry=registry)
    cache = folder / _cache_name(registry)
    if cache.exists() and cache.stat().st_mtime >= xlsx.stat().st_mtime:
        try:
            return json.loads(cache.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    rows = read_rows(xlsx)
    cache.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    return rows


# --------------------------------------------------------------------------- Recherche

def load_lodgings(folder: Path) -> list[dict[str, str]]:
    return load_rows(folder, REGISTRIES["hotel"])


def find_lodgings(folder: Path, city: str, uf: str = "") -> list[dict[str, Any]]:
    """Hébergements en activité d'une commune (conservé pour les appels existants)."""
    return find_businesses(folder, "hotel", city, uf)


def find_businesses(folder: Path, trade_id: str, city: str, uf: str = "") -> list[dict[str, Any]]:
    """Établissements en activité d'une commune pour un métier, au format des commerces de `finder`."""
    registry = REGISTRIES[trade_id]
    kinds = registry.get("kinds")
    wanted = fold(city)
    uf = (uf or "").upper()
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for r in load_rows(folder, registry):
        if fold(r.get("city", "")) != wanted or (uf and r.get("uf", "").upper() != uf):
            continue
        if kinds and fold(r.get("kind", "")) not in kinds:
            continue
        if fold(r.get("registration", "regular")) != "regular" or "encerr" in fold(r.get("activity", "")):
            continue
        website = ""
        key = ""
        raw_site = re.sub(r"\s+", "", r.get("website") or "")  # « www.exemple .com.br » : espace de saisie
        if "." in raw_site.strip(".-") and "@" not in raw_site:
            try:
                website, _ = normalize_url(raw_site.lower() if raw_site.isupper() else raw_site)
                key = site_key(website)
            except ValueError:
                website = ""
        cnpj = re.sub(r"\D", "", r.get("cnpj", ""))
        ident = key or f"cadastur/{cnpj}"
        if ident in seen:
            continue  # maison mère et filiale partagent souvent le même site
        seen.add(ident)
        email = (r.get("email") or "").strip().lower()
        out.append({
            "name": pretty_name(r.get("name", ""))[:120] or ident,
            "website": website,
            "host_key": key,
            "phone": (r.get("phone") or "").strip() if r.get("phone", "-") != "-" else "",
            "email": email if "@" in email else "",
            "address": pretty_name(re.sub(r"\s+", " ", r.get("address", "")).strip())[:160],
            "osm_ref": f"cadastur/{cnpj}" if cnpj else "",
            "origin": "cadastur",
            "country": "br",
            "locale": "pt-BR",
            "source_url": "https://cadastur.turismo.gov.br/",
        })
    return out
