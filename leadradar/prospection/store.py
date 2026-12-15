"""Base de l'outil Prospection : un fichier SQLite à part (`data/prospection.db`).

Séparée de la base du radar exprès : un prospect froid ne périme pas au bout de trois semaines
comme une annonce, et rien ici ne doit pouvoir abîmer les leads existants.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

STATUSES = ["new", "shortlist", "contacted", "replied", "client", "dropped"]

SCHEMA = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS prospects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    website TEXT NOT NULL DEFAULT '',
    host_key TEXT NOT NULL DEFAULT '',
    trade TEXT NOT NULL DEFAULT '',
    place TEXT NOT NULL DEFAULT '',
    campaign TEXT NOT NULL DEFAULT '',
    lang TEXT NOT NULL DEFAULT 'fr',
    origin TEXT NOT NULL DEFAULT 'manual',
    osm_ref TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'pending',
    opportunity INTEGER NOT NULL DEFAULT 0,
    defects_json TEXT NOT NULL DEFAULT '[]',
    audit_json TEXT NOT NULL DEFAULT '{}',
    audited_at TEXT NOT NULL DEFAULT '',
    message TEXT NOT NULL DEFAULT '',
    message_engine TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'new',
    notes TEXT NOT NULL DEFAULT '',
    follow_up_date TEXT NOT NULL DEFAULT '',
    contacted_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_prospects_score ON prospects(opportunity DESC, name);
CREATE INDEX IF NOT EXISTS idx_prospects_status ON prospects(status);
CREATE INDEX IF NOT EXISTS idx_prospects_campaign ON prospects(campaign);

-- Entreprises du registre déjà examinées sans résultat (pas de site trouvé) : pas cherchées à nouveau.
CREATE TABLE IF NOT EXISTS seen_refs (
    ref TEXT PRIMARY KEY,
    outcome TEXT NOT NULL DEFAULT '',
    checked_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- Historique : une ligne par recherche, pour la retrouver et la relancer sans rien retaper.
CREATE TABLE IF NOT EXISTS searches (
    id TEXT PRIMARY KEY,
    label TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL DEFAULT 'place',
    trade_id TEXT NOT NULL DEFAULT '',
    place TEXT NOT NULL DEFAULT '',
    include_no_site INTEGER NOT NULL DEFAULT 0,
    lang TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    runs INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    last_run_at TEXT NOT NULL DEFAULT ''
);
"""

# « signature » sert de signature par défaut ; « signature_fr », « signature_pt »… la remplacent dans leur langue.
SIGNATURE_LANGS = ("fr", "pt", "es", "en")
SIGNATURE_KEYS = ("signature", *(f"signature_{lang}" for lang in SIGNATURE_LANGS))
SETTING_KEYS = (*SIGNATURE_KEYS, "use_ai", "site_price", "monthly_price")

EDITABLE = {"status", "notes", "follow_up_date", "lang", "email", "phone", "name", "message"}


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def prospect_id(key: str) -> str:
    return hashlib.sha1(key.strip().lower().encode("utf-8")).hexdigest()[:16]


class ProspectStore:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        return conn

    @staticmethod
    def _row(row: sqlite3.Row, full: bool = False) -> dict[str, Any]:
        d = dict(row)
        d["defects"] = json.loads(d.pop("defects_json") or "[]")
        audit = json.loads(d.pop("audit_json") or "{}")
        if full:
            d["audit"] = audit
        else:
            d["tech"] = audit.get("tech") or {}
            d["final_url"] = audit.get("final_url") or ""
            if audit.get("agency"):
                info = audit["agency"]
                d["agency"] = {k: info.get(k) for k in ("specialties", "own_cms", "effectif_label", "matched_by", "recruit_page")}
            d.pop("message", None)
        today = date.today().isoformat()
        d["follow_up_due"] = bool(d["follow_up_date"]) and d["follow_up_date"] <= today and d["status"] in ("contacted", "replied", "shortlist")
        return d

    # ------------------------------------------------------------------ Écriture

    def add_candidates(self, items: list[dict[str, Any]], *, trade: str, place: str, campaign: str, lang: str, origin: str) -> tuple[list[str], int]:
        """Ajoute des commerces trouvés. Retourne (ids à diagnostiquer, nombre de nouveaux).

        Un commerce déjà connu garde son suivi (statut, notes) : on ne le recrée pas.
        """
        ids: list[str] = []
        new_count = 0
        now = now_iso()
        with self._lock, self._connect() as conn:
            for it in items:
                key = it.get("host_key") or it.get("osm_ref") or f"{it.get('name')}|{place}"
                pid = prospect_id(key)
                exists = conn.execute("SELECT status FROM prospects WHERE id = ?", (pid,)).fetchone()
                if exists:
                    if exists["status"] != "dropped":
                        ids.append(pid)
                    continue
                conn.execute(
                    """INSERT INTO prospects (id, name, website, host_key, trade, place, campaign, lang, origin, osm_ref,
                                              phone, email, address, kind, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        pid, it.get("name") or key, it.get("website") or "", it.get("host_key") or "", trade, place,
                        campaign, lang, it.get("origin") or origin, it.get("osm_ref") or "", it.get("phone") or "", it.get("email") or "",
                        it.get("address") or "", "pending" if it.get("website") else "no_site", now, now,
                    ),
                )
                ids.append(pid)
                new_count += 1
        return ids, new_count

    def save_audit(self, pid: str, audit: dict[str, Any]) -> None:
        contacts = audit.get("contacts") or {}
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT email, phone FROM prospects WHERE id = ?", (pid,)).fetchone()
            if not row:
                return
            email = row["email"] or (contacts.get("emails") or [""])[0]
            phone = row["phone"] or (contacts.get("phones") or contacts.get("whatsapp") or [""])[0]
            conn.execute(
                """UPDATE prospects SET kind = ?, opportunity = ?, defects_json = ?, audit_json = ?, audited_at = ?,
                                        email = ?, phone = ?, message = '', message_engine = '', updated_at = ?
                   WHERE id = ?""",
                (
                    audit.get("kind") or "site", int(audit.get("opportunity") or 0),
                    json.dumps(audit.get("defects") or [], ensure_ascii=False),
                    json.dumps(audit, ensure_ascii=False), audit.get("checked_at") or now_iso(),
                    email, phone, now_iso(), pid,
                ),
            )

    def set_no_site_score(self, pid: str) -> None:
        """Commerce sans site connu : cible pour un site en abonnement, à vérifier à la main."""
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE prospects SET kind = 'no_site', opportunity = 5, audited_at = ?, updated_at = ? WHERE id = ?",
                (now_iso(), now_iso(), pid),
            )

    def update(self, pid: str, fields: dict[str, Any]) -> dict[str, Any] | None:
        clean = {k: v for k, v in fields.items() if k in EDITABLE}
        if "status" in clean and clean["status"] not in STATUSES:
            raise ValueError("Statut inconnu")
        extra: dict[str, Any] = {}
        if clean.get("status") == "contacted":
            extra["contacted_at"] = now_iso()
        clean.update(extra)
        if "message_engine" in fields:
            clean["message_engine"] = str(fields["message_engine"])
        elif "message" in clean:
            clean["message_engine"] = "edited"  # retouché à la main : ne sera plus réécrit automatiquement
        if clean:
            clean["updated_at"] = now_iso()
            sets = ", ".join(f"{k} = ?" for k in clean)
            with self._lock, self._connect() as conn:
                conn.execute(f"UPDATE prospects SET {sets} WHERE id = ?", (*[str(v) for v in clean.values()], pid))
        return self.get(pid)

    def delete(self, pid: str) -> bool:
        with self._lock, self._connect() as conn:
            return conn.execute("DELETE FROM prospects WHERE id = ?", (pid,)).rowcount > 0

    def delete_campaign(self, campaign: str, only_untouched: bool = True) -> int:
        """Supprime une recherche entière ; par défaut, garde les prospects déjà travaillés."""
        sql = "DELETE FROM prospects WHERE campaign = ?"
        if only_untouched:
            sql += " AND status = 'new' AND notes = ''"
        with self._lock, self._connect() as conn:
            return conn.execute(sql, (campaign,)).rowcount

    # ------------------------------------------------------------------ Lecture

    def get(self, pid: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM prospects WHERE id = ?", (pid,)).fetchone()
        return self._row(row, full=True) if row else None

    def list(self, *, status: str = "", campaign: str = "", min_score: int = 0, search: str = "", kind: str = "", limit: int = 500) -> list[dict[str, Any]]:
        where = ["1=1"]
        args: list[Any] = []
        if status == "active":
            where.append("status != 'dropped'")
        elif status == "due":
            where.append("follow_up_date != '' AND follow_up_date <= ? AND status IN ('contacted','replied','shortlist')")
            args.append(date.today().isoformat())
        elif status:
            where.append("status = ?")
            args.append(status)
        if campaign:
            where.append("campaign = ?")
            args.append(campaign)
        if kind:
            where.append("kind = ?")
            args.append(kind)
        if min_score:
            where.append("opportunity >= ?")
            args.append(int(min_score))
        if search:
            where.append("(name LIKE ? OR host_key LIKE ? OR notes LIKE ? OR address LIKE ?)")
            args.extend([f"%{search}%"] * 4)
        sql = f"SELECT * FROM prospects WHERE {' AND '.join(where)} ORDER BY opportunity DESC, name COLLATE NOCASE LIMIT ?"
        with self._connect() as conn:
            rows = conn.execute(sql, (*args, int(limit))).fetchall()
        return [self._row(r) for r in rows]

    def known_refs(self, prefix: str) -> set[str]:
        """Références déjà en base qui commencent par `prefix` (par exemple « siren: »)."""
        with self._connect() as conn:
            return {r["osm_ref"] for r in conn.execute("SELECT osm_ref FROM prospects WHERE osm_ref LIKE ?", (prefix + "%",))}

    def seen_refs(self, prefix: str) -> set[str]:
        with self._connect() as conn:
            return {r["ref"] for r in conn.execute("SELECT ref FROM seen_refs WHERE ref LIKE ?", (prefix + "%",))}

    def mark_seen(self, refs: list[str], outcome: str) -> None:
        now = now_iso()
        with self._lock, self._connect() as conn:
            conn.executemany(
                "INSERT INTO seen_refs (ref, outcome, checked_at) VALUES (?, ?, ?) "
                "ON CONFLICT(ref) DO UPDATE SET outcome = excluded.outcome, checked_at = excluded.checked_at",
                [(r, outcome, now) for r in refs],
            )

    def pending_ids(self) -> list[str]:
        with self._connect() as conn:
            return [r["id"] for r in conn.execute("SELECT id FROM prospects WHERE kind = 'pending'")]

    def counts(self) -> dict[str, Any]:
        today = date.today().isoformat()
        with self._connect() as conn:
            by_status = {r["status"]: r["n"] for r in conn.execute("SELECT status, COUNT(*) AS n FROM prospects GROUP BY status")}
            serious = conn.execute("SELECT COUNT(*) FROM prospects WHERE opportunity >= 4 AND status = 'new'").fetchone()[0]
            due = conn.execute(
                "SELECT COUNT(*) FROM prospects WHERE follow_up_date != '' AND follow_up_date <= ? AND status IN ('contacted','replied','shortlist')",
                (today,),
            ).fetchone()[0]
            campaigns = [
                {"campaign": r["campaign"], "total": r["n"]}
                for r in conn.execute("SELECT campaign, COUNT(*) AS n, MAX(created_at) AS last FROM prospects GROUP BY campaign ORDER BY last DESC")
            ]
        total = sum(by_status.values())
        return {"total": total, "by_status": by_status, "serious_new": serious, "follow_up_due": due, "campaigns": campaigns}

    def ids_for_campaign(self, campaign: str) -> list[str]:
        with self._connect() as conn:
            return [r["id"] for r in conn.execute("SELECT id FROM prospects WHERE campaign = ? AND status != 'dropped'", (campaign,))]

    # ------------------------------------------------------------------ Historique des recherches

    def record_search(self, label: str, *, kind: str = "place", trade_id: str = "", place: str = "",
                      include_no_site: bool = False, lang: str = "", summary: str = "", count_run: bool = True) -> str:
        """Crée ou met à jour la fiche d'une recherche. `count_run=False` : fiche reconstituée, sans passage compté."""
        sid = prospect_id("search|" + label)
        now = now_iso()
        with self._lock, self._connect() as conn:
            if conn.execute("SELECT 1 FROM searches WHERE id = ?", (sid,)).fetchone():
                if count_run:
                    conn.execute(
                        """UPDATE searches SET runs = runs + 1, last_run_at = ?, summary = ?,
                                               include_no_site = CASE WHEN kind = 'place' THEN ? ELSE include_no_site END
                           WHERE id = ?""",
                        (now, summary, int(include_no_site), sid),
                    )
            else:
                first = conn.execute("SELECT MIN(created_at) AS c FROM prospects WHERE campaign = ?", (label,)).fetchone()["c"]
                conn.execute(
                    """INSERT INTO searches (id, label, kind, trade_id, place, include_no_site, lang, summary, runs, created_at, last_run_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (sid, label, kind, trade_id, place, int(include_no_site), lang, summary,
                     1 if count_run else 0, now if count_run else (first or now), now if count_run else (first or "")),
                )
        return sid

    def list_searches(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = [dict(r) for r in conn.execute("SELECT * FROM searches ORDER BY COALESCE(NULLIF(last_run_at, ''), created_at) DESC")]
            stats = {
                r["campaign"]: dict(r)
                for r in conn.execute(
                    """SELECT campaign, COUNT(*) AS total,
                              SUM(opportunity >= 4 AND status != 'dropped') AS serious,
                              SUM(status = 'new') AS untouched,
                              SUM(status IN ('contacted', 'replied', 'client')) AS contacted
                       FROM prospects GROUP BY campaign"""
                )
            }
        for row in rows:
            s = stats.get(row["label"]) or {}
            row.update(total=int(s.get("total") or 0), serious=int(s.get("serious") or 0),
                       untouched=int(s.get("untouched") or 0), contacted=int(s.get("contacted") or 0))
        return rows

    def delete_search(self, search_id: str, everything: bool = False) -> dict[str, int] | None:
        """Supprime une recherche et ses prospects jamais travaillés. `everything` : tous ses prospects.

        Tant qu'il reste des prospects travaillés, la recherche reste dans l'historique.
        """
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT label FROM searches WHERE id = ?", (search_id,)).fetchone()
            if not row:
                return None
            sql = "DELETE FROM prospects WHERE campaign = ?" + ("" if everything else " AND status = 'new' AND notes = ''")
            removed = conn.execute(sql, (row["label"],)).rowcount
            kept = conn.execute("SELECT COUNT(*) FROM prospects WHERE campaign = ?", (row["label"],)).fetchone()[0]
            if not kept:
                conn.execute("DELETE FROM searches WHERE id = ?", (search_id,))
        return {"removed": removed, "kept": kept}

    # ------------------------------------------------------------------ Réglages

    def get_settings(self) -> dict[str, str]:
        with self._connect() as conn:
            stored = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings")}
        out = {key: stored.get(key, "") for key in SETTING_KEYS}
        out["use_ai"] = stored.get("use_ai", "1")
        return out

    def signature_for(self, lang: str) -> str:
        """Signature dans la langue du message, sinon la signature par défaut."""
        settings = self.get_settings()
        return settings.get(f"signature_{lang}") or settings["signature"]

    def set_settings(self, values: dict[str, Any]) -> dict[str, str]:
        before = self.get_settings()
        with self._lock, self._connect() as conn:
            for key in SETTING_KEYS:
                if key in values:
                    val = values[key]
                    if key == "use_ai":
                        val = "1" if val in (True, "1", 1, "true") else "0"
                    limit = 600 if key in SIGNATURE_KEYS else 40
                    conn.execute(
                        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (key, str(val).strip()[:limit]),
                    )
            after = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings")}
            if any(after.get(k, "") != before.get(k, "") for k in (*SIGNATURE_KEYS, "site_price", "monthly_price")):
                # Les brouillons pas encore envoyés seront réécrits avec la nouvelle signature et les nouveaux prix.
                conn.execute("UPDATE prospects SET message = '', message_engine = '' WHERE status = 'new' AND message_engine = 'template'")
        return self.get_settings()
