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

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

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
                        campaign, lang, origin, it.get("osm_ref") or "", it.get("phone") or "", it.get("email") or "",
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

    # ------------------------------------------------------------------ Réglages

    def get_settings(self) -> dict[str, str]:
        with self._connect() as conn:
            stored = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings")}
        return {"signature": stored.get("signature", ""), "use_ai": stored.get("use_ai", "1")}

    def set_settings(self, values: dict[str, Any]) -> dict[str, str]:
        with self._lock, self._connect() as conn:
            for key in ("signature", "use_ai"):
                if key in values:
                    val = values[key]
                    if key == "use_ai":
                        val = "1" if val in (True, "1", 1, "true") else "0"
                    conn.execute(
                        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (key, str(val)[:600]),
                    )
        return self.get_settings()
