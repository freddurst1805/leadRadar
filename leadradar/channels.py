"""Listes des onglets « Discord / Slack » et « Accès rapides », modifiables depuis leurs pages.

Quatre choses étaient écrites en dur dans `config.py` : les mots-clés Slack, les recherches Discord, les listes de
liens d'« Accès rapides » et les modèles de messages d'approche. Les valeurs d'origine y restent. Ce que
l'utilisateur change est enregistré à part, dans `data/channels.json` : une valeur jamais retouchée suit donc les
mises à jour du code, et chaque liste peut revenir à son état d'origine.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
from pathlib import Path
from typing import Any

from .config import DATA_DIR, DISCORD_SEARCH_TEMPLATES, MANUAL_SOURCES_HUB, OUTREACH_TEMPLATES, SLACK_KEYWORDS

LINK_FIELDS = ("name", "url", "lang", "note")
QUERY_FIELDS = ("label", "query")
LIMITS = {"name": 120, "url": 600, "lang": 5, "note": 300, "label": 120, "query": 400}
TEMPLATE_KINDS = ("agency", "funding")
SLACK_MAX = 2000
TEMPLATE_BODY_MAX = 4000
DISCORD_KEY = "discord"
KEY_RE = r"[a-z_]{1,40}"
ID_RE = r"[A-Za-z0-9_-]{1,40}"


def _sha(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:10]


def list_specs() -> dict[str, dict[str, Any]]:
    """Les listes modifiables : leurs champs et leur contenu d'origine (chaque élément a un identifiant stable)."""
    specs: dict[str, dict[str, Any]] = {
        key: {"fields": LINK_FIELDS, "defaults": [dict(it) for it in items]}
        for key, items in MANUAL_SOURCES_HUB.items()
    }
    specs[DISCORD_KEY] = {
        "fields": QUERY_FIELDS,
        "defaults": [{**q, "id": "q-" + _sha(str(q.get("label", "")))} for q in DISCORD_SEARCH_TEMPLATES],
    }
    return specs


def clean_item(fields: tuple[str, ...], raw: dict[str, Any], base: dict[str, Any] | None = None) -> dict[str, str]:
    """Valide et nettoie un élément saisi. Lève ValueError avec un message lisible."""
    out = {k: str((base or {}).get(k, "")) for k in fields}
    for key in fields:
        if key in raw:
            out[key] = re.sub(r"\s+", " ", str(raw.get(key) or "")).strip()[: LIMITS[key]]
    if fields == QUERY_FIELDS:
        if not out["label"]:
            raise ValueError("Donne un nom à cette recherche.")
        if not out["query"]:
            raise ValueError("Écris la recherche à coller dans Discord.")
        return out
    if not out["name"]:
        raise ValueError("Donne un nom à ce lien.")
    url = out["url"]
    if url and not re.match(r"^[a-z][a-z0-9+.-]*:", url, re.I):
        url = "https://" + url
    if not re.match(r"^https?://[^\s/]+\.[^\s/]+", url, re.I):
        raise ValueError("L'adresse doit être un lien web (https://…).")
    out["url"] = url
    out["lang"] = re.sub(r"[^A-Za-z]", "", out["lang"]).upper()[:3] or "FR"
    return out


def clean_keywords(text: str) -> str:
    """Remet la liste de mots-clés au format attendu par Slack : séparés par des virgules, sans doublon."""
    seen: set[str] = set()
    words: list[str] = []
    for part in re.split(r"[,;\n]+", str(text or "")):
        word = re.sub(r"\s+", " ", part).strip()
        if word and word.lower() not in seen:
            seen.add(word.lower())
            words.append(word)
    if not words:
        raise ValueError("Garde au moins un mot-clé.")
    joined = ", ".join(words)
    if len(joined) > SLACK_MAX:
        raise ValueError(f"La liste est trop longue ({len(joined)} caractères, {SLACK_MAX} au plus).")
    return joined


class ChannelsStore:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else DATA_DIR / "channels.json"
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ Fichier

    def _load(self) -> dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        slack = data.get("slack_keywords")
        return {
            "lists": dict(data.get("lists") or {}),
            "slack_keywords": slack if isinstance(slack, str) and slack.strip() else None,
            "templates": dict(data.get("templates") or {}),
        }

    def _save(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    @staticmethod
    def _delta(data: dict[str, Any], key: str) -> dict[str, Any]:
        """Les changements enregistrés pour une liste (créés vides au besoin)."""
        raw = data["lists"].get(key) or {}
        delta = {
            "overrides": dict(raw.get("overrides") or {}),
            "custom": list(raw.get("custom") or []),
            "removed": list(raw.get("removed") or []),
            "order": list(raw.get("order") or []),
        }
        data["lists"][key] = delta
        return delta

    @staticmethod
    def _prune(data: dict[str, Any]) -> None:
        """Oublie les listes revenues à l'identique, pour que le fichier ne garde que de vrais changements."""
        data["lists"] = {k: d for k, d in data["lists"].items() if any(d.get(f) for f in ("overrides", "custom", "removed", "order"))}

    # ------------------------------------------------------------------ Lecture

    def _items(self, spec: dict[str, Any], delta: dict[str, Any]) -> list[dict[str, Any]]:
        fields = spec["fields"]
        removed = set(delta["removed"])
        items: list[dict[str, Any]] = []
        for raw in spec["defaults"]:
            if raw["id"] in removed:
                continue
            override = delta["overrides"].get(raw["id"])
            item = {k: str((override or raw).get(k, "")) for k in fields}
            item.update(id=raw["id"], origin="default", edited=bool(override))
            items.append(item)
        for raw in delta["custom"]:
            item = {k: str(raw.get(k, "")) for k in fields}
            item.update(id=str(raw.get("id")), origin="custom", edited=False)
            items.append(item)
        # Ordre choisi par l'utilisateur d'abord ; ce qu'il n'a jamais rangé (nouveautés du code) vient après.
        rank = {iid: i for i, iid in enumerate(delta["order"])}
        items.sort(key=lambda it: rank.get(it["id"], len(rank)))
        return items

    def _templates(self, data: dict[str, Any]) -> dict[str, dict[str, str]]:
        merged: dict[str, dict[str, str]] = {}
        for lang, original in OUTREACH_TEMPLATES.items():
            saved = data["templates"].get(lang) or {}
            merged[lang] = {k: str(saved.get(k) or v) for k, v in original.items()}
        return merged

    def snapshot(self) -> dict[str, Any]:
        """Tout ce que lisent les deux pages, avec ce qui a été changé par rapport à l'origine."""
        with self._lock:
            data = self._load()
            specs = list_specs()
            lists: dict[str, list[dict[str, Any]]] = {}
            meta: dict[str, dict[str, Any]] = {}
            for key, spec in specs.items():
                delta = self._delta(data, key)
                lists[key] = self._items(spec, delta)
                known = {d["id"] for d in spec["defaults"]}
                meta[key] = {
                    "customized": bool(delta["overrides"] or delta["custom"] or delta["removed"] or delta["order"]),
                    "removed": len([i for i in delta["removed"] if i in known]),
                }
            return {
                "manual_hub": {k: v for k, v in lists.items() if k != DISCORD_KEY},
                "discord_searches": lists[DISCORD_KEY],
                "slack_keywords": data["slack_keywords"] or SLACK_KEYWORDS,
                "outreach_templates": self._templates(data),
                "channels": {
                    "lists": meta,
                    "slack_customized": bool(data["slack_keywords"]),
                    "templates_customized": {
                        lang: {kind: any(f"{kind}_{part}" in (data["templates"].get(lang) or {}) for part in ("title", "body")) for kind in TEMPLATE_KINDS}
                        for lang in OUTREACH_TEMPLATES
                    },
                },
            }

    # ------------------------------------------------------------------ Listes

    def _open(self, key: str) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        spec = list_specs().get(key)
        if not spec:
            raise KeyError(key)
        data = self._load()
        return data, spec, self._delta(data, key)

    def _commit(self, data: dict[str, Any]) -> None:
        self._prune(data)
        self._save(data)

    def add_item(self, key: str, raw: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            data, spec, delta = self._open(key)
            item = clean_item(spec["fields"], raw)
            items = self._items(spec, delta)
            if spec["fields"] == QUERY_FIELDS:
                if any(it["query"].lower() == item["query"].lower() for it in items):
                    raise ValueError("Cette recherche est déjà dans la liste.")
            elif any(it["url"].rstrip("/").lower() == item["url"].rstrip("/").lower() for it in items):
                raise ValueError("Ce lien est déjà dans cette liste.")
            taken = {it["id"] for it in items} | {d["id"] for d in spec["defaults"]} | {c.get("id") for c in delta["custom"]}
            new_id = "u-" + _sha(f"{key}|{json.dumps(item, sort_keys=True)}|{len(delta['custom'])}")
            while new_id in taken:
                new_id = "u-" + _sha(new_id + "x")
            item["id"] = new_id
            delta["custom"].append(item)
            delta["order"] = [it["id"] for it in items] + [new_id]
            self._commit(data)
        return item

    def update_item(self, key: str, item_id: str, raw: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            data, spec, delta = self._open(key)
            fields = spec["fields"]
            current = next((it for it in self._items(spec, delta) if it["id"] == item_id), None)
            if not current:
                raise KeyError(item_id)
            item = clean_item(fields, raw, base=current)
            if current["origin"] == "custom":
                for c in delta["custom"]:
                    if c.get("id") == item_id:
                        c.update(item)
            else:
                original = next(d for d in spec["defaults"] if d["id"] == item_id)
                if all(item[k] == str(original.get(k, "")) for k in fields):
                    delta["overrides"].pop(item_id, None)  # revenu à l'identique : plus rien à mémoriser
                else:
                    delta["overrides"][item_id] = item
            self._commit(data)
        return {**item, "id": item_id}

    def remove_item(self, key: str, item_id: str) -> bool:
        with self._lock:
            data, spec, delta = self._open(key)
            if any(c.get("id") == item_id for c in delta["custom"]):
                delta["custom"] = [c for c in delta["custom"] if c.get("id") != item_id]
            elif any(d["id"] == item_id for d in spec["defaults"]):
                if item_id not in delta["removed"]:
                    delta["removed"].append(item_id)
                delta["overrides"].pop(item_id, None)
            else:
                return False
            delta["order"] = [i for i in delta["order"] if i != item_id]
            self._commit(data)
        return True

    def move_item(self, key: str, item_id: str, direction: str) -> bool:
        with self._lock:
            data, spec, delta = self._open(key)
            ids = [it["id"] for it in self._items(spec, delta)]
            if item_id not in ids:
                return False
            idx = ids.index(item_id)
            other = idx + (-1 if direction == "up" else 1)
            if not 0 <= other < len(ids):
                return False
            ids[idx], ids[other] = ids[other], ids[idx]
            delta["order"] = ids
            self._commit(data)
        return True

    def reset_list(self, key: str) -> None:
        """Retour à la liste d'origine : efface ajouts, retouches, suppressions et ordre."""
        with self._lock:
            data, _spec, _delta = self._open(key)
            data["lists"].pop(key, None)
            self._commit(data)

    # ------------------------------------------------------------------ Mots-clés Slack

    def set_slack(self, text: str) -> str:
        cleaned = clean_keywords(text)
        with self._lock:
            data = self._load()
            data["slack_keywords"] = None if cleaned == clean_keywords(SLACK_KEYWORDS) else cleaned
            self._commit(data)
        return cleaned

    def reset_slack(self) -> str:
        with self._lock:
            data = self._load()
            data["slack_keywords"] = None
            self._commit(data)
        return SLACK_KEYWORDS

    # ------------------------------------------------------------------ Modèles de messages

    def set_template(self, lang: str, kind: str, raw: dict[str, Any]) -> dict[str, str]:
        if lang not in OUTREACH_TEMPLATES or kind not in TEMPLATE_KINDS:
            raise KeyError(f"{lang}/{kind}")
        original = OUTREACH_TEMPLATES[lang]
        title = re.sub(r"\s+", " ", str(raw.get("title") or "")).strip()[:120]
        body = str(raw.get("body") or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        if not title:
            raise ValueError("Donne un titre à ce modèle.")
        if not body:
            raise ValueError("Le message ne peut pas être vide.")
        if len(body) > TEMPLATE_BODY_MAX:
            raise ValueError(f"Le message est trop long ({len(body)} caractères, {TEMPLATE_BODY_MAX} au plus).")
        with self._lock:
            data = self._load()
            saved = dict(data["templates"].get(lang) or {})
            for part, value in (("title", title), ("body", body)):
                field = f"{kind}_{part}"
                if value == str(original.get(field, "")).strip():
                    saved.pop(field, None)
                else:
                    saved[field] = value
            if saved:
                data["templates"][lang] = saved
            else:
                data["templates"].pop(lang, None)
            self._commit(data)
        return {"title": title, "body": body}

    def reset_template(self, lang: str, kind: str) -> None:
        if lang not in OUTREACH_TEMPLATES or kind not in TEMPLATE_KINDS:
            raise KeyError(f"{lang}/{kind}")
        with self._lock:
            data = self._load()
            saved = {k: v for k, v in (data["templates"].get(lang) or {}).items() if not k.startswith(kind + "_")}
            if saved:
                data["templates"][lang] = saved
            else:
                data["templates"].pop(lang, None)
            self._commit(data)

    # ------------------------------------------------------------------ Routes HTTP

    def handle(self, method: str, path: str, body: dict[str, Any]) -> tuple[int, Any]:
        """Répond à une requête `/api/channels...`. Retourne (code HTTP, contenu JSON)."""
        sub = path[len("/api/channels"):].strip("/")
        try:
            if method == "GET" and not sub:
                return 200, self.snapshot()
            if method == "POST":
                m = re.fullmatch(rf"lists/({KEY_RE})/items", sub)
                if m:
                    return 200, {"item": self.add_item(m.group(1), body)}
                m = re.fullmatch(rf"lists/({KEY_RE})/items/({ID_RE})", sub)
                if m:
                    return 200, {"item": self.update_item(m.group(1), m.group(2), body)}
                m = re.fullmatch(rf"lists/({KEY_RE})/items/({ID_RE})/move", sub)
                if m:
                    return 200, {"moved": self.move_item(m.group(1), m.group(2), str(body.get("direction") or "up"))}
                m = re.fullmatch(rf"lists/({KEY_RE})/reset", sub)
                if m:
                    self.reset_list(m.group(1))
                    return 200, {"reset": True}
                if sub == "slack":
                    return 200, {"slack_keywords": self.set_slack(str(body.get("keywords") or ""))}
                if sub == "slack/reset":
                    return 200, {"slack_keywords": self.reset_slack()}
                m = re.fullmatch(r"templates/([a-z]{2})/([a-z]+)", sub)
                if m:
                    return 200, {"template": self.set_template(m.group(1), m.group(2), body)}
                m = re.fullmatch(r"templates/([a-z]{2})/([a-z]+)/reset", sub)
                if m:
                    self.reset_template(m.group(1), m.group(2))
                    return 200, {"reset": True}
            if method == "DELETE":
                m = re.fullmatch(rf"lists/({KEY_RE})/items/({ID_RE})", sub)
                if m:
                    ok = self.remove_item(m.group(1), m.group(2))
                    return (200, {"deleted": True}) if ok else (404, {"error": "Élément introuvable"})
        except KeyError:
            return 404, {"error": "Introuvable"}
        except ValueError as e:
            return 400, {"error": str(e)}
        return 404, {"error": "Endpoint introuvable"}
