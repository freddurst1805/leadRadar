"""Annuaire & Canaux : la liste des communautés, annuaires et canaux, modifiable depuis la page.

La liste d'origine reste dans le code (`COMMUNITY_DIRECTORY`). Ce que l'utilisateur change est enregistré à part,
dans `data/directory.json` : ses liens ajoutés, ses retouches sur les liens d'origine, ceux qu'il a retirés et
l'ordre d'affichage. Un lien d'origine jamais retouché suit donc les mises à jour du code, et un nouveau lien
d'origine apparaît tout seul à la fin de son groupe.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
from pathlib import Path
from typing import Any

from .config import COMMUNITY_DIRECTORY, DATA_DIR

FIELDS = ("name", "url", "lang", "group", "mode", "tip")
LIMITS = {"name": 120, "url": 500, "lang": 5, "group": 80, "mode": 60, "tip": 400}
DEFAULT_GROUP = "Mes liens"
DEFAULT_MODE = "Manuel"
ID_RE = r"[dc]-[a-f0-9]{10}"


def default_id(entry: dict[str, Any]) -> str:
    """Identifiant d'un lien d'origine : dérivé de son adresse, pour survivre à un changement de nom."""
    return "d-" + hashlib.sha1(str(entry.get("url", "")).strip().lower().encode("utf-8")).hexdigest()[:10]


def clean_entry(raw: dict[str, Any], base: dict[str, Any] | None = None) -> dict[str, str]:
    """Valide et nettoie un lien saisi. Lève ValueError avec un message lisible."""
    out = {k: str((base or {}).get(k, "")) for k in FIELDS}
    for key in FIELDS:
        if key in raw:
            out[key] = re.sub(r"\s+", " ", str(raw.get(key) or "")).strip()[: LIMITS[key]]
    if not out["name"]:
        raise ValueError("Donne un nom à ce lien.")
    url = out["url"]
    if url and not re.match(r"^[a-z][a-z0-9+.-]*:", url, re.I):
        url = "https://" + url
    if not re.match(r"^https?://[^\s/]+\.[^\s/]+", url, re.I):
        raise ValueError("L'adresse doit être un lien web (https://…).")
    out["url"] = url
    out["lang"] = re.sub(r"[^A-Za-z]", "", out["lang"]).upper()[:3] or "FR"
    out["group"] = out["group"] or DEFAULT_GROUP
    out["mode"] = out["mode"] or DEFAULT_MODE
    return out


class DirectoryStore:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else DATA_DIR / "directory.json"
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ Fichier

    def _load(self) -> dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        return {
            "overrides": dict(data.get("overrides") or {}),
            "custom": list(data.get("custom") or []),
            "removed": list(data.get("removed") or []),
            "order": list(data.get("order") or []),
        }

    def _save(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    # ------------------------------------------------------------------ Lecture

    def _entries(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        """Tous les liens visibles, dans l'ordre d'affichage (groupes contigus)."""
        removed = set(data["removed"])
        items: list[dict[str, Any]] = []
        for raw in COMMUNITY_DIRECTORY:
            eid = default_id(raw)
            if eid in removed:
                continue
            override = data["overrides"].get(eid)
            entry = {k: str((override or raw).get(k, "")) for k in FIELDS}
            entry.update(id=eid, origin="default", edited=bool(override))
            items.append(entry)
        for raw in data["custom"]:
            entry = {k: str(raw.get(k, "")) for k in FIELDS}
            entry.update(id=str(raw.get("id")), origin="custom", edited=False)
            items.append(entry)

        # Ordre choisi par l'utilisateur d'abord ; les liens qu'il n'a jamais rangés (nouveaux) viennent après.
        rank = {eid: i for i, eid in enumerate(data["order"])}
        items.sort(key=lambda e: rank.get(e["id"], len(rank)))
        # Regroupe : un groupe prend la place de son premier lien, ses autres liens le suivent.
        groups: dict[str, list[dict[str, Any]]] = {}
        for e in items:
            groups.setdefault(e["group"], []).append(e)
        return [e for members in groups.values() for e in members]

    def list(self) -> dict[str, Any]:
        with self._lock:
            data = self._load()
            entries = self._entries(data)
            known = {default_id(raw) for raw in COMMUNITY_DIRECTORY}
            return {
                "communities": entries,
                "removed_defaults": len([i for i in data["removed"] if i in known]),
                "customized": bool(data["overrides"] or data["custom"] or data["removed"] or data["order"]),
            }

    # ------------------------------------------------------------------ Écriture

    def _commit_order(self, data: dict[str, Any], entries: list[dict[str, Any]]) -> None:
        data["order"] = [e["id"] for e in entries]
        self._save(data)

    def add(self, raw: dict[str, Any]) -> dict[str, Any]:
        entry = clean_entry(raw)
        with self._lock:
            data = self._load()
            entries = self._entries(data)
            if any(e["url"].rstrip("/").lower() == entry["url"].rstrip("/").lower() for e in entries):
                raise ValueError("Ce lien est déjà dans l'annuaire.")
            seed = f"{entry['url']}|{len(data['custom'])}|{len(data['order'])}"
            entry["id"] = "c-" + hashlib.sha1(seed.encode("utf-8")).hexdigest()[:10]
            while any(c.get("id") == entry["id"] for c in data["custom"]):
                entry["id"] = "c-" + hashlib.sha1((entry["id"] + "x").encode("utf-8")).hexdigest()[:10]
            data["custom"].append(entry)
            # Rangé à la fin de son groupe (ou à la fin de la page si le groupe est nouveau).
            ids = [e["id"] for e in entries]
            same = [i for i, e in enumerate(entries) if e["group"] == entry["group"]]
            ids.insert(same[-1] + 1 if same else len(ids), entry["id"])
            data["order"] = ids
            self._save(data)
        return entry

    def update(self, eid: str, raw: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            data = self._load()
            current = next((e for e in self._entries(data) if e["id"] == eid), None)
            if not current:
                raise KeyError(eid)
            entry = clean_entry(raw, base=current)
            if current["origin"] == "custom":
                for c in data["custom"]:
                    if c.get("id") == eid:
                        c.update(entry)
            else:
                original = next(r for r in COMMUNITY_DIRECTORY if default_id(r) == eid)
                if all(entry[k] == str(original.get(k, "")) for k in FIELDS):
                    data["overrides"].pop(eid, None)  # revenu à l'identique : plus rien à mémoriser
                else:
                    data["overrides"][eid] = entry
            self._save(data)
        return {**entry, "id": eid}

    def remove(self, eid: str) -> bool:
        with self._lock:
            data = self._load()
            if eid.startswith("c-"):
                before = len(data["custom"])
                data["custom"] = [c for c in data["custom"] if c.get("id") != eid]
                if len(data["custom"]) == before:
                    return False
            elif any(default_id(r) == eid for r in COMMUNITY_DIRECTORY):
                if eid not in data["removed"]:
                    data["removed"].append(eid)
                data["overrides"].pop(eid, None)
            else:
                return False
            data["order"] = [i for i in data["order"] if i != eid]
            self._save(data)
        return True

    def move(self, eid: str, direction: str) -> bool:
        """Monte ou descend un lien d'un cran à l'intérieur de son groupe."""
        with self._lock:
            data = self._load()
            entries = self._entries(data)
            idx = next((i for i, e in enumerate(entries) if e["id"] == eid), -1)
            other = idx + (-1 if direction == "up" else 1)
            if idx < 0 or not 0 <= other < len(entries) or entries[other]["group"] != entries[idx]["group"]:
                return False
            entries[idx], entries[other] = entries[other], entries[idx]
            self._commit_order(data, entries)
        return True

    def move_group(self, group: str, direction: str) -> bool:
        with self._lock:
            data = self._load()
            entries = self._entries(data)
            names = list(dict.fromkeys(e["group"] for e in entries))
            if group not in names:
                return False
            idx = names.index(group)
            other = idx + (-1 if direction == "up" else 1)
            if not 0 <= other < len(names):
                return False
            names[idx], names[other] = names[other], names[idx]
            self._commit_order(data, [e for n in names for e in entries if e["group"] == n])
        return True

    def rename_group(self, old: str, new: str) -> int:
        new = re.sub(r"\s+", " ", str(new or "")).strip()[: LIMITS["group"]]
        if not new:
            raise ValueError("Donne un nom au groupe.")
        with self._lock:
            data = self._load()
            entries = self._entries(data)
            members = [e for e in entries if e["group"] == old]
            if not members:
                raise KeyError(old)
            if new == old:
                return 0
            for e in members:
                fields = {k: e[k] for k in FIELDS} | {"group": new}
                if e["origin"] == "custom":
                    for c in data["custom"]:
                        if c.get("id") == e["id"]:
                            c["group"] = new
                else:
                    data["overrides"][e["id"]] = fields
                e["group"] = new
            self._commit_order(data, entries)  # le groupe renommé garde sa place
        return len(members)

    def restore_removed(self) -> int:
        """Fait revenir les liens d'origine supprimés."""
        with self._lock:
            data = self._load()
            count = len(data["removed"])
            data["removed"] = []
            self._save(data)
        return count

    def reset(self) -> None:
        """Retour à l'annuaire d'origine : efface ajouts, retouches, suppressions et ordre."""
        with self._lock:
            self._save({"overrides": {}, "custom": [], "removed": [], "order": []})

    # ------------------------------------------------------------------ Routes HTTP

    def handle(self, method: str, path: str, body: dict[str, Any]) -> tuple[int, Any]:
        """Répond à une requête `/api/directory/...`. Retourne (code HTTP, contenu JSON)."""
        sub = path[len("/api/directory"):].strip("/")
        try:
            if method == "POST":
                if sub == "entries":
                    return 200, {"entry": self.add(body)}
                m = re.fullmatch(rf"entries/({ID_RE})", sub)
                if m:
                    return 200, {"entry": self.update(m.group(1), body)}
                m = re.fullmatch(rf"entries/({ID_RE})/move", sub)
                if m:
                    return 200, {"moved": self.move(m.group(1), str(body.get("direction") or "up"))}
                if sub == "groups/rename":
                    return 200, {"renamed": self.rename_group(str(body.get("from") or ""), str(body.get("to") or ""))}
                if sub == "groups/move":
                    return 200, {"moved": self.move_group(str(body.get("group") or ""), str(body.get("direction") or "up"))}
                if sub == "restore":
                    return 200, {"restored": self.restore_removed()}
                if sub == "reset":
                    self.reset()
                    return 200, {"reset": True}
            if method == "DELETE":
                m = re.fullmatch(rf"entries/({ID_RE})", sub)
                if m:
                    ok = self.remove(m.group(1))
                    return (200, {"deleted": True}) if ok else (404, {"error": "Lien introuvable"})
        except KeyError:
            return 404, {"error": "Introuvable"}
        except ValueError as e:
            return 400, {"error": str(e)}
        return 404, {"error": "Endpoint introuvable"}
