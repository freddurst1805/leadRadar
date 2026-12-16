"""Base de l'outil Prospection : un fichier SQLite à part (`data/prospection.db`).

Séparée de la base du radar exprès : un prospect froid ne périme pas au bout de trois semaines
comme une annonce, et rien ici ne doit pouvoir abîmer les leads existants.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from .audit import site_key
from .deliverability import normalize_domain, normalize_email
from .playbooks import DEFAULT_PLAYBOOK_BY_ID, DEFAULT_PLAYBOOKS

STATUSES = ["new", "shortlist", "contacted", "replied", "client", "dropped"]
SUPPRESSION_REASONS = ("opt_out", "bounce", "client", "manual")
JOB_STATUSES = ("pending", "running", "paused", "done", "failed", "cancelled")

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

-- Liste globale d'exclusion (opt-out, rebonds, clients, ajouts manuels) : jamais re-prospectés.
CREATE TABLE IF NOT EXISTS suppression_list (
    value TEXT PRIMARY KEY,
    kind TEXT NOT NULL DEFAULT 'email',
    reason TEXT NOT NULL DEFAULT 'manual',
    created_at TEXT NOT NULL
);

-- Playbooks (secteur × offre × critères de qualification IA).
CREATE TABLE IF NOT EXISTS playbooks (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    sector TEXT NOT NULL DEFAULT '',
    countries_json TEXT NOT NULL DEFAULT '[]',
    trade_ids_json TEXT NOT NULL DEFAULT '[]',
    offer_pitch TEXT NOT NULL DEFAULT '',
    target_criteria TEXT NOT NULL DEFAULT '',
    exclude_criteria TEXT NOT NULL DEFAULT '',
    signal_hints_json TEXT NOT NULL DEFAULT '[]',
    tone TEXT NOT NULL DEFAULT '',
    sequence_days_json TEXT NOT NULL DEFAULT '[0, 5, 12]',
    min_score INTEGER NOT NULL DEFAULT 3,
    enabled INTEGER NOT NULL DEFAULT 1,
    builtin INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

-- File persistante de tâches (reprise possible après redémarrage ou coupure).
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending',
    done INTEGER NOT NULL DEFAULT 0,
    total INTEGER NOT NULL DEFAULT 0,
    current TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    started_at TEXT NOT NULL DEFAULT '',
    finished_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status, created_at);

-- Séquences d'envoi (J+0, J+5, J+12) : rien n'est envoyé tant que `status != 'approved'`.
CREATE TABLE IF NOT EXISTS outreach_messages (
    id TEXT PRIMARY KEY,
    prospect_id TEXT NOT NULL,
    step INTEGER NOT NULL,
    delay_days INTEGER NOT NULL DEFAULT 0,
    subject TEXT NOT NULL DEFAULT '',
    body TEXT NOT NULL DEFAULT '',
    to_email TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'draft',
    scheduled_at TEXT NOT NULL DEFAULT '',
    sent_at TEXT NOT NULL DEFAULT '',
    message_id TEXT NOT NULL DEFAULT '',
    channel TEXT NOT NULL DEFAULT 'smtp',
    error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(prospect_id, step)
);
CREATE INDEX IF NOT EXISTS idx_outreach_status ON outreach_messages(status, scheduled_at);
CREATE INDEX IF NOT EXISTS idx_outreach_prospect ON outreach_messages(prospect_id, step);
CREATE INDEX IF NOT EXISTS idx_outreach_msgid ON outreach_messages(message_id);

-- Journal des événements d'envoi / réception (envois, brouillons IMAP, réponses, rebonds, opt-out).
CREATE TABLE IF NOT EXISTS outreach_events (
    id TEXT PRIMARY KEY,
    prospect_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_prospect ON outreach_events(prospect_id, created_at DESC);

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
MAIL_BOOL_KEYS = ("mail_enabled", "mail_weekdays_only")
MAIL_INT_BOUNDS: dict[str, tuple[int, int, int]] = {
    "mail_smtp_port": (1, 65535, 465),
    "mail_imap_port": (1, 65535, 993),
    "mail_daily_limit": (1, 100, 15),
    "mail_min_gap_min": (1, 180, 8),
    "mail_max_gap_min": (1, 240, 20),
    "mail_hour_start": (0, 23, 9),
    "mail_hour_end": (1, 24, 17),
}
MAIL_SETTING_KEYS = (
    "mail_enabled", "mail_from_name", "mail_from_email",
    "mail_smtp_host", "mail_smtp_port",
    "mail_imap_host", "mail_imap_port",
    "mail_username", "mail_password",
    "mail_drafts_folder", "mail_sent_folder",
    "mail_daily_limit", "mail_min_gap_min", "mail_max_gap_min",
    "mail_hour_start", "mail_hour_end", "mail_weekdays_only",
    "mail_next_send_at", "mail_imap_last_check",
)
MAIL_DEFAULTS: dict[str, str] = {
    "mail_enabled": "0",
    "mail_from_name": "",
    "mail_from_email": "",
    "mail_smtp_host": "",
    "mail_smtp_port": "465",
    "mail_imap_host": "",
    "mail_imap_port": "993",
    "mail_username": "",
    "mail_password": "",
    "mail_drafts_folder": "INBOX/Drafts",
    "mail_sent_folder": "INBOX/Sent",
    "mail_daily_limit": "15",
    "mail_min_gap_min": "8",
    "mail_max_gap_min": "20",
    "mail_hour_start": "9",
    "mail_hour_end": "17",
    "mail_weekdays_only": "1",
    "mail_next_send_at": "",
    "mail_imap_last_check": "",
}
SETTING_KEYS = (
    *SIGNATURE_KEYS, "use_ai", "site_price", "monthly_price",
    "nightly_enabled", "nightly_limit", "nightly_min_score", "nightly_autostart_ai",
    "auto_qualify_after_search",
    "google_places_api_key",
    *MAIL_SETTING_KEYS,
)

def _scope_clause(scope: str, *, include_not_agency: bool = True, alias: str = "") -> str:
    """Clause SQL séparant « agencies » (agences web) et « sites » (clients directs)."""
    p = f"{alias}." if alias else ""
    ag = f"({p}kind IN ('agency', 'not_agency') OR {p}playbook_id = 'agences-web' OR {p}origin = 'registre-agences')"
    if scope == "agencies":
        return ag if include_not_agency else f"({ag} AND {p}kind != 'not_agency')"
    if scope == "sites":
        return f"NOT {ag}"
    return ""


EDITABLE = {
    "status", "notes", "follow_up_date", "lang", "locale", "country",
    "email", "email_status", "email_checked_at", "phone", "name", "message", "subject",
    "source_url", "domain_warning", "playbook_id",
}

_MIGRATIONS: tuple[tuple[str, str], ...] = (
    ("email_norm", "TEXT NOT NULL DEFAULT ''"),
    ("email_status", "TEXT NOT NULL DEFAULT ''"),
    ("email_checked_at", "TEXT NOT NULL DEFAULT ''"),
    ("country", "TEXT NOT NULL DEFAULT ''"),
    ("locale", "TEXT NOT NULL DEFAULT ''"),
    ("source_url", "TEXT NOT NULL DEFAULT ''"),
    ("collected_at", "TEXT NOT NULL DEFAULT ''"),
    ("domain_warning", "TEXT NOT NULL DEFAULT ''"),
    ("playbook_id", "TEXT NOT NULL DEFAULT ''"),
    ("signals_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("crawled_at", "TEXT NOT NULL DEFAULT ''"),
    ("ai_score", "INTEGER"),
    ("ai_fit", "TEXT NOT NULL DEFAULT ''"),
    ("ai_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("ai_status", "TEXT NOT NULL DEFAULT ''"),
    ("ai_engine", "TEXT NOT NULL DEFAULT ''"),
    ("ai_analyzed_at", "TEXT NOT NULL DEFAULT ''"),
    ("subject", "TEXT NOT NULL DEFAULT ''"),
)


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def prospect_id(key: str) -> str:
    return hashlib.sha1(key.strip().lower().encode("utf-8")).hexdigest()[:16]


class ProspectStore:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._tls = threading.local()
        with self._connect() as conn:
            conn.executescript(SCHEMA)
            self._migrate(conn)

    @property
    def last_add_stats(self) -> dict[str, int]:
        return dict(getattr(self._tls, "add_stats", {"new": 0, "existing": 0, "dup_email": 0, "suppressed": 0}))

    @staticmethod
    def _migrate(conn: sqlite3.Connection) -> None:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(prospects)")}
        for name, ddl in _MIGRATIONS:
            if name not in cols:
                conn.execute(f"ALTER TABLE prospects ADD COLUMN {name} {ddl}")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_prospects_email_norm ON prospects(email_norm)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_prospects_country ON prospects(country)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_prospects_ai ON prospects(ai_status, ai_fit, ai_score DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_prospects_playbook ON prospects(playbook_id)")
        conn.execute("UPDATE prospects SET collected_at = created_at WHERE collected_at = ''")
        rows = conn.execute("SELECT id, email FROM prospects WHERE email != '' AND email_norm = ''").fetchall()
        if rows:
            updates = [(normalize_email(r["email"]), r["id"]) for r in rows]
            updates = [(en, pid) for en, pid in updates if en]
            if updates:
                conn.executemany("UPDATE prospects SET email_norm = ? WHERE id = ?", updates)
        conn.execute("UPDATE prospects SET country = 'br', locale = COALESCE(NULLIF(locale, ''), 'pt-BR') WHERE country = '' AND origin = 'cadastur'")
        conn.execute("UPDATE prospects SET country = 'fr', locale = COALESCE(NULLIF(locale, ''), 'fr-FR') WHERE country = '' AND origin IN ('registre-agences', 'atout-france')")
        # Seed idempotent des playbooks par défaut (sans écraser les modifications de l'utilisateur).
        now = now_iso()
        for pb in DEFAULT_PLAYBOOKS:
            conn.execute(
                """INSERT OR IGNORE INTO playbooks
                   (id, name, sector, countries_json, trade_ids_json, offer_pitch, target_criteria,
                    exclude_criteria, signal_hints_json, tone, sequence_days_json, min_score, enabled, builtin, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)""",
                (
                    pb["id"], pb["name"], pb["sector"],
                    json.dumps(pb["countries"], ensure_ascii=False),
                    json.dumps(pb["trade_ids"], ensure_ascii=False),
                    pb["offer_pitch"], pb["target_criteria"], pb["exclude_criteria"],
                    json.dumps(pb["signal_hints"], ensure_ascii=False),
                    pb["tone"], json.dumps(pb["sequence_days"]),
                    int(pb["min_score"]), 1 if pb["enabled"] else 0, now,
                ),
            )

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    @staticmethod
    def _row(row: sqlite3.Row, full: bool = False) -> dict[str, Any]:
        d = dict(row)
        d["defects"] = json.loads(d.pop("defects_json") or "[]")
        audit = json.loads(d.pop("audit_json") or "{}")
        raw_warn = d.get("domain_warning") or ""
        try:
            d["domain_warning"] = json.loads(raw_warn) if raw_warn else None
        except ValueError:
            d["domain_warning"] = None
        signals_raw = d.pop("signals_json", "{}") or "{}"
        ai_raw = d.pop("ai_json", "{}") or "{}"
        try:
            signals = json.loads(signals_raw)
        except ValueError:
            signals = {}
        try:
            ai_data = json.loads(ai_raw)
        except ValueError:
            ai_data = {}
        if full:
            d["audit"] = audit
            d["signals"] = signals
            d["ai"] = ai_data
        else:
            d["tech"] = audit.get("tech") or {}
            d["final_url"] = audit.get("final_url") or ""
            d["signal_count"] = len(signals.get("signals") or [])
            d["ai_summary"] = str(ai_data.get("summary_fr") or "")[:180]
            if audit.get("agency"):
                info = audit["agency"]
                d["agency"] = {k: info.get(k) for k in ("specialties", "own_cms", "effectif_label", "matched_by", "recruit_page")}
            d.pop("message", None)
        today = date.today().isoformat()
        d["follow_up_due"] = bool(d["follow_up_date"]) and d["follow_up_date"] <= today and d["status"] in ("contacted", "replied", "shortlist")
        return d

    # ------------------------------------------------------------------ Playbooks

    @staticmethod
    def _pb_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "name": row["name"],
            "sector": row["sector"],
            "countries": json.loads(row["countries_json"] or "[]"),
            "trade_ids": json.loads(row["trade_ids_json"] or "[]"),
            "offer_pitch": row["offer_pitch"],
            "target_criteria": row["target_criteria"],
            "exclude_criteria": row["exclude_criteria"],
            "signal_hints": json.loads(row["signal_hints_json"] or "[]"),
            "tone": row["tone"],
            "sequence_days": json.loads(row["sequence_days_json"] or "[0, 5, 12]"),
            "min_score": int(row["min_score"] or 0),
            "enabled": bool(row["enabled"]),
            "builtin": bool(row["builtin"]),
            "updated_at": row["updated_at"],
        }

    def list_playbooks(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM playbooks ORDER BY builtin DESC, name COLLATE NOCASE").fetchall()
        return [self._pb_row(r) for r in rows]

    def get_playbook(self, pid: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM playbooks WHERE id = ?", (pid,)).fetchone()
        return self._pb_row(row) if row else None

    def save_playbook(self, data: dict[str, Any]) -> dict[str, Any]:
        import re as _re
        name = str(data.get("name") or "").strip()[:100]
        if not name:
            raise ValueError("Le nom du playbook est obligatoire.")
        raw_id = str(data.get("id") or "").strip().lower()
        pid = _re.sub(r"[^a-z0-9-]+", "-", raw_id or name.lower()).strip("-")[:48]
        if not pid:
            pid = prospect_id(name)

        def _str_list(val: Any, upper: int = 30) -> list[str]:
            if isinstance(val, str):
                val = [x.strip() for x in val.split(",") if x.strip()]
            return [str(x).strip()[:40] for x in (val or []) if str(x).strip()][:upper]

        raw_days = data.get("sequence_days", [0, 5, 12])
        if isinstance(raw_days, str):
            raw_days = [x.strip() for x in raw_days.split(",") if x.strip()]
        try:
            days = sorted({max(0, min(60, int(x))) for x in (raw_days or [0, 5, 12])})[:3] or [0, 5, 12]
        except ValueError:
            days = [0, 5, 12]

        now = now_iso()
        with self._lock, self._connect() as conn:
            existing = conn.execute("SELECT builtin FROM playbooks WHERE id = ?", (pid,)).fetchone()
            builtin = int(existing["builtin"]) if existing else 0
            conn.execute(
                """INSERT INTO playbooks
                   (id, name, sector, countries_json, trade_ids_json, offer_pitch, target_criteria,
                    exclude_criteria, signal_hints_json, tone, sequence_days_json, min_score, enabled, builtin, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name, sector = excluded.sector, countries_json = excluded.countries_json,
                    trade_ids_json = excluded.trade_ids_json, offer_pitch = excluded.offer_pitch,
                    target_criteria = excluded.target_criteria, exclude_criteria = excluded.exclude_criteria,
                    signal_hints_json = excluded.signal_hints_json, tone = excluded.tone,
                    sequence_days_json = excluded.sequence_days_json, min_score = excluded.min_score,
                    enabled = excluded.enabled, updated_at = excluded.updated_at""",
                (
                    pid, name, str(data.get("sector") or "").strip()[:200],
                    json.dumps([c.lower() for c in _str_list(data.get("countries"))]),
                    json.dumps(_str_list(data.get("trade_ids"))),
                    str(data.get("offer_pitch") or "").strip()[:1600],
                    str(data.get("target_criteria") or "").strip()[:1600],
                    str(data.get("exclude_criteria") or "").strip()[:1200],
                    json.dumps(_str_list(data.get("signal_hints"))),
                    str(data.get("tone") or "").strip()[:400],
                    json.dumps(days),
                    max(0, min(10, int(data.get("min_score") or 0))),
                    1 if data.get("enabled", True) else 0,
                    builtin,
                    now,
                ),
            )
        return self.get_playbook(pid)  # type: ignore[return-value]

    def reset_playbook(self, pid: str) -> dict[str, Any]:
        default = DEFAULT_PLAYBOOK_BY_ID.get(pid)
        if not default:
            raise ValueError("Ce playbook n'est pas un modèle d'origine.")
        return self.save_playbook(default)

    def delete_playbook(self, pid: str) -> bool:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT builtin FROM playbooks WHERE id = ?", (pid,)).fetchone()
            if not row:
                return False
            if row["builtin"]:
                raise ValueError("Un playbook d'origine ne peut pas être supprimé (désactive-le ou réinitialise-le).")
            conn.execute("UPDATE prospects SET playbook_id = '' WHERE playbook_id = ?", (pid,))
            return conn.execute("DELETE FROM playbooks WHERE id = ?", (pid,)).rowcount > 0

    # ------------------------------------------------------------------ File de tâches persistante

    @staticmethod
    def _job_row(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        try:
            d["payload"] = json.loads(d.pop("payload_json") or "{}")
        except ValueError:
            d["payload"] = {}
        return d

    def enqueue_job(self, kind: str, label: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        now = now_iso()
        import time as _time
        jid = prospect_id(f"job|{kind}|{label}|{_time.time_ns()}")
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO jobs (id, kind, label, payload_json, status, created_at, updated_at)
                   VALUES (?, ?, ?, ?, 'pending', ?, ?)""",
                (jid, kind, (label or kind)[:140], json.dumps(payload or {}, ensure_ascii=False), now, now),
            )
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (jid,)).fetchone()
        return self._job_row(row)

    def claim_next_job(self) -> dict[str, Any] | None:
        now = now_iso()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM jobs WHERE status = 'pending' ORDER BY created_at ASC, rowid ASC LIMIT 1"
            ).fetchone()
            if not row:
                return None
            conn.execute(
                "UPDATE jobs SET status = 'running', started_at = ?, error = '', updated_at = ? WHERE id = ?",
                (now, now, row["id"]),
            )
            updated = conn.execute("SELECT * FROM jobs WHERE id = ?", (row["id"],)).fetchone()
        return self._job_row(updated)

    def update_job(
        self,
        jid: str,
        *,
        status: str | None = None,
        done: int | None = None,
        total: int | None = None,
        current: str | None = None,
        summary: str | None = None,
        error: str | None = None,
    ) -> None:
        fields: dict[str, Any] = {"updated_at": now_iso()}
        if status is not None:
            fields["status"] = status
            if status in ("done", "failed", "cancelled"):
                fields["finished_at"] = fields["updated_at"]
        if done is not None:
            fields["done"] = int(done)
        if total is not None:
            fields["total"] = int(total)
        if current is not None:
            fields["current"] = str(current)[:200]
        if summary is not None:
            fields["summary"] = str(summary)[:800]
        if error is not None:
            fields["error"] = str(error)[:500]
        sets = ", ".join(f"{k} = ?" for k in fields)
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE jobs SET {sets} WHERE id = ?", (*fields.values(), jid))

    def pause_stale_jobs(self) -> int:
        now = now_iso()
        with self._lock, self._connect() as conn:
            return conn.execute(
                "UPDATE jobs SET status = 'paused', updated_at = ? WHERE status = 'running'",
                (now,),
            ).rowcount

    def resume_job(self, jid: str) -> bool:
        now = now_iso()
        with self._lock, self._connect() as conn:
            return conn.execute(
                "UPDATE jobs SET status = 'pending', error = '', updated_at = ? WHERE id = ? AND status IN ('paused', 'failed', 'cancelled')",
                (now, jid),
            ).rowcount > 0

    def cancel_job(self, jid: str) -> str:
        """Annule une tâche en attente/pause, ou retourne 'running' si le worker doit l'interrompre."""
        now = now_iso()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT status FROM jobs WHERE id = ?", (jid,)).fetchone()
            if not row:
                return "missing"
            if row["status"] == "running":
                return "running"
            if row["status"] in ("pending", "paused"):
                conn.execute(
                    "UPDATE jobs SET status = 'cancelled', finished_at = ?, updated_at = ? WHERE id = ?",
                    (now, now, jid),
                )
                return "cancelled"
            return row["status"]

    def list_jobs(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM jobs ORDER BY created_at DESC, rowid DESC LIMIT ?", (int(limit),)).fetchall()
        return [self._job_row(r) for r in rows]

    def job_counts(self) -> dict[str, int]:
        with self._connect() as conn:
            return {r["status"]: r["n"] for r in conn.execute("SELECT status, COUNT(*) AS n FROM jobs GROUP BY status")}

    # ------------------------------------------------------------------ Liste d'exclusion

    @staticmethod
    def _is_suppressed_conn(conn: sqlite3.Connection, email: str = "", domain: str = "") -> dict[str, Any] | None:
        candidates: list[str] = []
        en = normalize_email(email)
        if en:
            candidates.append(en)
            ed = en.rsplit("@", 1)[1]
            if ed:
                candidates.append(ed)
        dn = normalize_domain(domain)
        if dn and dn not in candidates:
            candidates.append(dn)
        if not candidates:
            return None
        placeholders = ",".join("?" for _ in candidates)
        row = conn.execute(
            f"SELECT value, kind, reason, created_at FROM suppression_list WHERE value IN ({placeholders}) LIMIT 1",
            candidates,
        ).fetchone()
        return dict(row) if row else None

    def is_suppressed(self, email: str = "", domain: str = "") -> dict[str, Any] | None:
        with self._connect() as conn:
            return self._is_suppressed_conn(conn, email=email, domain=domain)

    def add_suppression(self, value: str, reason: str = "manual", *, drop_existing: bool = True) -> dict[str, Any]:
        raw = (value or "").strip()
        if "@" in raw:
            norm = normalize_email(raw)
            kind = "email"
            if not norm:
                raise ValueError("Adresse e-mail invalide.")
        else:
            norm = normalize_domain(raw)
            kind = "domain"
            if not norm:
                raise ValueError("Nom de domaine invalide.")
        clean_reason = (reason or "manual").strip()[:80] or "manual"
        now = now_iso()
        affected = 0
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO suppression_list (value, kind, reason, created_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(value) DO UPDATE SET reason = excluded.reason, created_at = excluded.created_at",
                (norm, kind, clean_reason, now),
            )
            if drop_existing:
                if kind == "email":
                    cur = conn.execute(
                        "UPDATE prospects SET status = CASE WHEN status IN ('new', 'shortlist') THEN 'dropped' ELSE status END, "
                        "email_status = 'suppressed', updated_at = ? WHERE email_norm = ?",
                        (now, norm),
                    )
                    conn.execute(
                        "UPDATE outreach_messages SET status = 'cancelled', error = ?, updated_at = ? "
                        "WHERE status IN ('draft', 'approved', 'pending_prev') AND prospect_id IN (SELECT id FROM prospects WHERE email_norm = ?)",
                        (f"Exclu ({clean_reason})", now, norm),
                    )
                else:
                    cur = conn.execute(
                        "UPDATE prospects SET status = CASE WHEN status IN ('new', 'shortlist') THEN 'dropped' ELSE status END, "
                        "email_status = CASE WHEN email_norm LIKE ? THEN 'suppressed' ELSE email_status END, updated_at = ? "
                        "WHERE host_key = ? OR email_norm LIKE ?",
                        (f"%@{norm}", now, norm, f"%@{norm}"),
                    )
                    conn.execute(
                        "UPDATE outreach_messages SET status = 'cancelled', error = ?, updated_at = ? "
                        "WHERE status IN ('draft', 'approved', 'pending_prev') AND prospect_id IN (SELECT id FROM prospects WHERE host_key = ? OR email_norm LIKE ?)",
                        (f"Exclu ({clean_reason})", now, norm, f"%@{norm}"),
                    )
                affected = cur.rowcount
        return {"value": norm, "kind": kind, "reason": clean_reason, "created_at": now, "affected": affected}

    def remove_suppression(self, value: str) -> bool:
        raw = (value or "").strip()
        norm = normalize_email(raw) if "@" in raw else normalize_domain(raw)
        if not norm:
            return False
        now = now_iso()
        with self._lock, self._connect() as conn:
            removed = conn.execute("DELETE FROM suppression_list WHERE value = ?", (norm,)).rowcount > 0
            if removed:
                if "@" in norm:
                    conn.execute("UPDATE prospects SET email_status = '', updated_at = ? WHERE email_norm = ? AND email_status = 'suppressed'", (now, norm))
                else:
                    conn.execute("UPDATE prospects SET email_status = '', updated_at = ? WHERE email_norm LIKE ? AND email_status = 'suppressed'", (now, f"%@{norm}"))
        return removed

    def list_suppressions(self, limit: int = 500) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT value, kind, reason, created_at FROM suppression_list ORDER BY created_at DESC LIMIT ?", (int(limit),)).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------ Écriture

    def add_candidates(
        self,
        items: list[dict[str, Any]],
        *,
        trade: str,
        place: str,
        campaign: str,
        lang: str,
        origin: str,
        country: str = "",
        locale: str = "",
    ) -> tuple[list[str], int]:
        """Ajoute des commerces trouvés. Retourne (ids à diagnostiquer, nombre de nouveaux).

        Un commerce déjà connu garde son suivi (statut, notes) : on ne le recrée pas.
        Les e-mails/domaines présents dans `suppression_list` et les doublons d'e-mail sont écartés.
        Le détail chiffré est exposé via `self.last_add_stats`.
        """
        ids: list[str] = []
        stats = {"new": 0, "existing": 0, "dup_email": 0, "suppressed": 0}
        seen_emails: set[str] = set()
        now = now_iso()
        with self._lock, self._connect() as conn:
            for it in items:
                it_email_raw = (it.get("email") or "").strip()
                it_email_norm = normalize_email(it_email_raw)
                it_email = it_email_norm or it_email_raw.lower()
                it_host = (it.get("host_key") or "").strip().lower()
                if self._is_suppressed_conn(conn, email=it_email_norm, domain=it_host or it.get("website") or ""):
                    stats["suppressed"] += 1
                    continue

                it_place = (it.get("place") or place or "").strip()
                it_trade = (it.get("trade") or trade or "").strip()
                it_country = (it.get("country") or country or "").strip().lower()[:4]
                it_locale = (it.get("locale") or locale or "").strip()
                it_lang = (it.get("lang") or (it_locale.split("-", 1)[0] if it_locale else "") or lang or "fr").strip().lower()
                it_source = (it.get("source_url") or "").strip()[:500]
                it_collected = (it.get("collected_at") or now).strip()
                it_notes = (it.get("notes") or "").strip()[:1000]
                it_playbook = (it.get("playbook_id") or "").strip()[:48]

                key = it_host or it.get("osm_ref") or it_email_norm or f"{it.get('name')}|{it_place}"
                pid = prospect_id(key)
                exists = conn.execute("SELECT status, email_norm FROM prospects WHERE id = ?", (pid,)).fetchone()
                if exists:
                    stats["existing"] += 1
                    if exists["email_norm"]:
                        seen_emails.add(exists["email_norm"])
                    if exists["status"] != "dropped":
                        ids.append(pid)
                    continue

                if it_email_norm:
                    if it_email_norm in seen_emails or conn.execute("SELECT 1 FROM prospects WHERE email_norm = ? LIMIT 1", (it_email_norm,)).fetchone():
                        stats["dup_email"] += 1
                        continue
                    seen_emails.add(it_email_norm)

                conn.execute(
                    """INSERT INTO prospects (id, name, website, host_key, trade, place, campaign, lang, locale, country,
                                              origin, osm_ref, phone, email, email_norm, address, source_url, collected_at,
                                              notes, playbook_id, kind, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        pid, (it.get("name") or key)[:120], it.get("website") or "", it_host, it_trade, it_place,
                        campaign, it_lang, it_locale, it_country, it.get("origin") or origin, it.get("osm_ref") or "",
                        (it.get("phone") or "").strip()[:80], it_email, it_email_norm, (it.get("address") or "").strip()[:160],
                        it_source, it_collected, it_notes, it_playbook, "pending" if it.get("website") else "no_site", now, now,
                    ),
                )
                ids.append(pid)
                stats["new"] += 1
        self._tls.add_stats = stats
        return ids, stats["new"]

    def save_audit(
        self,
        pid: str,
        audit: dict[str, Any],
        *,
        email_check: dict[str, Any] | None = None,
        domain_warning: dict[str, str] | None = None,
    ) -> None:
        contacts = audit.get("contacts") or {}
        now = now_iso()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT email, email_norm, email_status, email_checked_at, phone, source_url, status, notes FROM prospects WHERE id = ?",
                (pid,),
            ).fetchone()
            if not row:
                return
            discovered = (contacts.get("emails") or [""])[0]
            had_email = bool(row["email"])
            email_raw = row["email"] or discovered
            en = normalize_email(email_raw)
            email = en or email_raw.strip().lower()

            notes_list = list(audit.get("notes") or [])
            status = row["status"]
            e_status = row["email_status"]
            e_checked = row["email_checked_at"]

            sup = self._is_suppressed_conn(conn, email=en) if en else None
            if sup:
                e_status = "suppressed"
                e_checked = now
                if status == "new":
                    status = "dropped"
                warn_msg = f"Adresse ou domaine présent dans la liste d'exclusion ({sup['reason']})."
                if warn_msg not in notes_list:
                    notes_list.append(warn_msg)
            elif email_check is not None:
                e_status = str(email_check.get("status") or "")
                e_checked = str(email_check.get("checked_at") or now)

            if en:
                dup = conn.execute(
                    "SELECT name FROM prospects WHERE email_norm = ? AND id != ? LIMIT 1",
                    (en, pid),
                ).fetchone()
                if dup:
                    dup_msg = f"Même adresse e-mail que « {dup['name']} » : évite d'envoyer deux fois."
                    if dup_msg not in notes_list:
                        notes_list.append(dup_msg)

            source_url = row["source_url"]
            email_src = str(contacts.get("email_source_url") or "").strip()
            if not had_email and discovered and email_src:
                source_url = email_src[:500]
            elif not source_url:
                source_url = (email_src or str(audit.get("final_url") or audit.get("url") or "")).strip()[:500]

            audit_to_save = dict(audit, notes=notes_list)
            warn_json = json.dumps(domain_warning, ensure_ascii=False) if domain_warning else ""
            phone = row["phone"] or (contacts.get("phones") or contacts.get("whatsapp") or [""])[0]
            conn.execute(
                """UPDATE prospects SET kind = ?, opportunity = ?, defects_json = ?, audit_json = ?, audited_at = ?,
                                        email = ?, email_norm = ?, email_status = ?, email_checked_at = ?,
                                        phone = ?, source_url = ?, domain_warning = ?, status = ?,
                                        message = '', message_engine = '', updated_at = ?
                   WHERE id = ?""",
                (
                    audit.get("kind") or "site", int(audit.get("opportunity") or 0),
                    json.dumps(audit.get("defects") or [], ensure_ascii=False),
                    json.dumps(audit_to_save, ensure_ascii=False), audit.get("checked_at") or now,
                    email, en, e_status, e_checked, phone, source_url, warn_json, status, now, pid,
                ),
            )

    def save_email_check(self, pid: str, email_check: dict[str, Any]) -> None:
        now = now_iso()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT email_norm, status FROM prospects WHERE id = ?", (pid,)).fetchone()
            if not row:
                return
            if row["email_norm"] and self._is_suppressed_conn(conn, email=row["email_norm"]):
                conn.execute("UPDATE prospects SET email_status = 'suppressed', email_checked_at = ?, updated_at = ? WHERE id = ?", (now, now, pid))
                return
            conn.execute(
                "UPDATE prospects SET email_status = ?, email_checked_at = ?, updated_at = ? WHERE id = ?",
                (str(email_check.get("status") or ""), str(email_check.get("checked_at") or now), now, pid),
            )

    def save_signals(
        self,
        pid: str,
        signals: dict[str, Any],
        *,
        email_check: dict[str, Any] | None = None,
    ) -> None:
        """Enregistre le crawl multi-pages (signaux métier) et complète l'e-mail si découvert."""
        now = now_iso()
        contacts = signals.get("contacts") or {}
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT email, phone, source_url, email_status FROM prospects WHERE id = ?", (pid,)).fetchone()
            if not row:
                return
            fields: dict[str, Any] = {
                "signals_json": json.dumps(signals, ensure_ascii=False),
                "crawled_at": str(signals.get("crawled_at") or now),
                "updated_at": now,
            }
            discovered = (contacts.get("emails") or [""])[0]
            if not row["email"] and discovered:
                en = normalize_email(discovered)
                fields["email"] = en or discovered.lower()
                fields["email_norm"] = en
                if en and self._is_suppressed_conn(conn, email=en):
                    fields["email_status"] = "suppressed"
                    fields["email_checked_at"] = now
                elif email_check is not None:
                    fields["email_status"] = str(email_check.get("status") or "")
                    fields["email_checked_at"] = str(email_check.get("checked_at") or now)
                email_src = str(contacts.get("email_source_url") or "").strip()
                if email_src:
                    fields["source_url"] = email_src[:500]
            if not row["phone"]:
                ph = (contacts.get("phones") or contacts.get("whatsapp") or [""])[0]
                if ph:
                    fields["phone"] = str(ph)[:80]
            sets = ", ".join(f"{k} = ?" for k in fields)
            conn.execute(f"UPDATE prospects SET {sets} WHERE id = ?", (*fields.values(), pid))

    # ------------------------------------------------------------------ Séquences d'envoi & événements

    def _add_event_conn(self, conn: sqlite3.Connection, pid: str, kind: str, detail: str = "") -> None:
        clean_detail = str(detail or "").strip()[:300]
        if kind in ("replied", "bounced", "opt_out") and clean_detail:
            exists = conn.execute(
                "SELECT 1 FROM outreach_events WHERE prospect_id = ? AND kind = ? AND detail = ? LIMIT 1",
                (pid, kind, clean_detail),
            ).fetchone()
            if exists:
                return
        import time as _time
        eid = prospect_id(f"ev|{pid}|{kind}|{_time.time_ns()}")
        conn.execute(
            "INSERT INTO outreach_events (id, prospect_id, kind, detail, created_at) VALUES (?, ?, ?, ?, ?)",
            (eid, pid, kind[:40], clean_detail, now_iso()),
        )

    def _sync_sequence_drafts_conn(self, conn: sqlite3.Connection, pid: str, steps: list[dict[str, Any]], to_email: str, signature: str = "") -> None:
        now = now_iso()
        sig = (signature or "").strip()
        for idx, st_item in enumerate(steps[:3], 1):
            body = str(st_item.get("body") or "").strip()
            subj = str(st_item.get("subject") or "").strip()[:200]
            if not body:
                continue
            if sig and sig not in body:
                body = body + "\n\n" + sig
            delay = max(0, min(60, int(st_item.get("day", st_item.get("delay_days", 0)) or 0)))
            step = int(st_item.get("step") or idx)
            existing = conn.execute(
                "SELECT id, status FROM outreach_messages WHERE prospect_id = ? AND step = ?",
                (pid, step),
            ).fetchone()
            if existing and existing["status"] in ("approved", "pending_prev", "sent", "imap_draft"):
                continue
            mid = existing["id"] if existing else prospect_id(f"om|{pid}|{step}")
            conn.execute(
                """INSERT INTO outreach_messages (id, prospect_id, step, delay_days, subject, body, to_email, status, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 'draft', ?, ?)
                   ON CONFLICT(prospect_id, step) DO UPDATE SET
                    delay_days = excluded.delay_days, subject = excluded.subject, body = excluded.body,
                    to_email = excluded.to_email, status = 'draft', error = '', updated_at = excluded.updated_at""",
                (mid, pid, step, delay, subj, body, to_email, now, now),
            )

    def get_sequence(self, pid: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM outreach_messages WHERE prospect_id = ? ORDER BY step ASC",
                (pid,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_events(self, pid: str, limit: int = 30) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM outreach_events WHERE prospect_id = ? ORDER BY created_at DESC LIMIT ?",
                (pid, int(limit)),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_outreach_message(self, msg_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM outreach_messages WHERE id = ?", (msg_id,)).fetchone()
        return dict(row) if row else None

    def ensure_sequence_drafts(self, pid: str, *, fallback_subject: str = "", fallback_body: str = "", signature: str = "") -> list[dict[str, Any]]:
        """Crée les brouillons dans `outreach_messages` depuis `ai_json.sequence` (ou J0 modèle) si absents."""
        existing = self.get_sequence(pid)
        if existing:
            return existing
        p = self.get(pid)
        if not p:
            return []
        ai_seq = (p.get("ai") or {}).get("sequence") or []
        to_email = p.get("email_norm") or p.get("email") or ""
        if ai_seq:
            with self._lock, self._connect() as conn:
                self._sync_sequence_drafts_conn(conn, pid, ai_seq, to_email, signature=signature)
        elif fallback_body or p.get("message"):
            body = (fallback_body or p.get("message") or "").strip()
            subj = (fallback_subject or p.get("subject") or "").strip()
            with self._lock, self._connect() as conn:
                self._sync_sequence_drafts_conn(conn, pid, [{"step": 1, "day": 0, "subject": subj, "body": body}], to_email, signature="")
        return self.get_sequence(pid)

    def already_sent_to_email(self, email_norm: str, exclude_pid: str = "") -> bool:
        en = normalize_email(email_norm)
        if not en:
            return False
        with self._connect() as conn:
            row = conn.execute(
                """SELECT 1 FROM outreach_messages m
                   JOIN prospects p ON p.id = m.prospect_id
                   WHERE m.status IN ('sent', 'imap_draft', 'approved') AND p.email_norm = ? AND p.id != ? LIMIT 1""",
                (en, exclude_pid),
            ).fetchone()
        return row is not None

    def approve_sequence(
        self,
        pid: str,
        steps: list[dict[str, Any]],
        *,
        first_scheduled_at: str = "",
        to_email_override: str = "",
    ) -> list[dict[str, Any]]:
        """Valide explicitement une séquence : étape 1 -> `approved`, étapes suivantes -> `pending_prev`."""
        now = now_iso()
        sched = first_scheduled_at or now
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT id, email, email_norm, email_status, host_key, status FROM prospects WHERE id = ?", (pid,)).fetchone()
            if not row:
                raise KeyError(pid)
            raw_to = to_email_override or row["email"]
            en = normalize_email(raw_to)
            if not en:
                raise ValueError("Adresse e-mail invalide ou absente.")
            if row["email_status"] in ("no_mx", "invalid", "disposable", "suppressed"):
                raise ValueError(f"Envoi bloqué : e-mail marqué « {row['email_status']} ».")
            sup = self._is_suppressed_conn(conn, email=en, domain=row["host_key"] or "")
            if sup:
                raise ValueError(f"Envoi bloqué : présent dans la liste d'exclusion ({sup['reason']}).")
            dup = conn.execute(
                """SELECT p.name FROM outreach_messages m JOIN prospects p ON p.id = m.prospect_id
                   WHERE m.status IN ('sent', 'approved') AND p.email_norm = ? AND p.id != ? LIMIT 1""",
                (en, pid),
            ).fetchone()
            if dup:
                raise ValueError(f"Un envoi est déjà approuvé ou parti vers {en} (fiche « {dup['name']} »).")

            cleaned = []
            for idx, it in enumerate(steps[:3], 1):
                if it.get("enabled", True) is False:
                    continue
                body = str(it.get("body") or "").strip()
                subj = str(it.get("subject") or "").strip()[:200]
                if not body:
                    continue
                step = int(it.get("step") or idx)
                delay = max(0, min(60, int(it.get("delay_days", it.get("day", 0)) or 0)))
                cleaned.append((step, delay, subj, body))
            if not cleaned:
                raise ValueError("Au moins un message (J+0) avec un texte non vide est requis.")
            cleaned.sort(key=lambda x: x[0])

            kept_steps = {s[0] for s in cleaned}
            conn.execute(
                f"UPDATE outreach_messages SET status = 'cancelled', updated_at = ? "
                f"WHERE prospect_id = ? AND status IN ('draft', 'approved', 'pending_prev') AND step NOT IN ({','.join('?' for _ in kept_steps)})",
                (now, pid, *kept_steps),
            )

            first_unsent_seen = False
            for step, delay, subj, body in cleaned:
                existing = conn.execute("SELECT id, status FROM outreach_messages WHERE prospect_id = ? AND step = ?", (pid, step)).fetchone()
                if existing and existing["status"] == "sent":
                    continue
                mid = existing["id"] if existing else prospect_id(f"om|{pid}|{step}")
                if not first_unsent_seen:
                    st_val = "approved"
                    st_sched = sched
                    first_unsent_seen = True
                else:
                    st_val = "pending_prev"
                    st_sched = ""
                conn.execute(
                    """INSERT INTO outreach_messages (id, prospect_id, step, delay_days, subject, body, to_email, status, scheduled_at, error, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?)
                       ON CONFLICT(prospect_id, step) DO UPDATE SET
                        delay_days = excluded.delay_days, subject = excluded.subject, body = excluded.body,
                        to_email = excluded.to_email, status = excluded.status, scheduled_at = excluded.scheduled_at,
                        error = '', updated_at = excluded.updated_at""",
                    (mid, pid, step, delay, subj, body, en, st_val, st_sched, now, now),
                )
            s0_subj, s0_body = cleaned[0][2], cleaned[0][3]
            new_status = "shortlist" if row["status"] == "new" else row["status"]
            conn.execute(
                "UPDATE prospects SET subject = ?, message = ?, status = ?, email = ?, email_norm = ?, updated_at = ? WHERE id = ?",
                (s0_subj, s0_body, new_status, en, en, now, pid),
            )
            self._add_event_conn(conn, pid, "approved", f"Séquence approuvée ({len(cleaned)} étape(s)) vers {en}")
        return self.get_sequence(pid)

    def mark_step_sent(
        self,
        msg_id: str,
        *,
        message_id: str = "",
        channel: str = "smtp",
        sent_at: str = "",
        next_scheduled_at_fn: Any | None = None,
    ) -> dict[str, Any] | None:
        now = sent_at or now_iso()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM outreach_messages WHERE id = ?", (msg_id,)).fetchone()
            if not row:
                return None
            pid = row["prospect_id"]
            conn.execute(
                "UPDATE outreach_messages SET status = 'sent', sent_at = ?, message_id = ?, channel = ?, error = '', updated_at = ? WHERE id = ?",
                (now, message_id[:250], channel[:20], now, msg_id),
            )
            nxt = conn.execute(
                "SELECT * FROM outreach_messages WHERE prospect_id = ? AND step > ? AND status = 'pending_prev' ORDER BY step ASC LIMIT 1",
                (pid, row["step"]),
            ).fetchone()
            follow_date = (datetime.now(timezone.utc) + timedelta(days=7)).strftime("%Y-%m-%d")
            if nxt:
                delta_days = max(1, int(nxt["delay_days"] or 0) - int(row["delay_days"] or 0))
                if next_scheduled_at_fn is not None:
                    nxt_sched = next_scheduled_at_fn(pid, delta_days)
                else:
                    nxt_sched = (datetime.now(timezone.utc) + timedelta(days=delta_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
                conn.execute(
                    "UPDATE outreach_messages SET status = 'approved', scheduled_at = ?, updated_at = ? WHERE id = ?",
                    (nxt_sched, now, nxt["id"]),
                )
                follow_date = nxt_sched[:10]
            p = conn.execute("SELECT status, contacted_at FROM prospects WHERE id = ?", (pid,)).fetchone()
            if p:
                new_st = "contacted" if p["status"] in ("new", "shortlist") else p["status"]
                contacted_at = p["contacted_at"] or now
                conn.execute(
                    "UPDATE prospects SET status = ?, contacted_at = ?, follow_up_date = ?, updated_at = ? WHERE id = ?",
                    (new_st, contacted_at, follow_date, now, pid),
                )
            self._add_event_conn(conn, pid, "sent", f"Étape {row['step']} (J+{row['delay_days']}) envoyée via {channel} à {row['to_email']}")
            updated = conn.execute("SELECT * FROM outreach_messages WHERE id = ?", (msg_id,)).fetchone()
        return dict(updated) if updated else None

    def mark_step_imap_draft(self, msg_id: str, *, message_id: str = "") -> dict[str, Any] | None:
        now = now_iso()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM outreach_messages WHERE id = ?", (msg_id,)).fetchone()
            if not row:
                return None
            conn.execute(
                "UPDATE outreach_messages SET status = 'imap_draft', message_id = ?, channel = 'imap_draft', error = '', updated_at = ? WHERE id = ?",
                (message_id[:250], now, msg_id),
            )
            conn.execute(
                "UPDATE prospects SET status = CASE WHEN status = 'new' THEN 'shortlist' ELSE status END, updated_at = ? WHERE id = ?",
                (now, row["prospect_id"]),
            )
            self._add_event_conn(conn, row["prospect_id"], "imap_draft", f"Étape {row['step']} déposée en brouillon Thunderbird ({row['to_email']})")
            updated = conn.execute("SELECT * FROM outreach_messages WHERE id = ?", (msg_id,)).fetchone()
        return dict(updated) if updated else None

    def mark_step_failed(self, msg_id: str, error: str) -> None:
        now = now_iso()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT prospect_id, step FROM outreach_messages WHERE id = ?", (msg_id,)).fetchone()
            if not row:
                return
            conn.execute(
                "UPDATE outreach_messages SET status = 'failed', error = ?, updated_at = ? WHERE id = ?",
                (str(error)[:400], now, msg_id),
            )
            self._add_event_conn(conn, row["prospect_id"], "failed", f"Échec étape {row['step']} : {str(error)[:200]}")

    def cancel_sequence(self, pid: str, reason: str = "cancelled", detail: str = "") -> int:
        now = now_iso()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE outreach_messages SET status = 'cancelled', updated_at = ? "
                "WHERE prospect_id = ? AND status IN ('draft', 'approved', 'pending_prev')",
                (now, pid),
            )
            if cur.rowcount or detail:
                self._add_event_conn(conn, pid, reason, detail or "Séquence arrêtée manuellement")
        return cur.rowcount

    def record_inbound_outcome(self, pid: str, kind: str, detail: str, *, email_addr: str = "") -> bool:
        """Traite une réponse, un rebond ou un opt-out détecté en IMAP. Retourne True si nouvel événement."""
        now = now_iso()
        clean_detail = str(detail or "").strip()[:300]
        with self._lock, self._connect() as conn:
            dup = conn.execute(
                "SELECT 1 FROM outreach_events WHERE prospect_id = ? AND kind = ? AND detail = ? LIMIT 1",
                (pid, kind, clean_detail),
            ).fetchone()
            if dup:
                return False
            row = conn.execute("SELECT status, email_norm, notes FROM prospects WHERE id = ?", (pid,)).fetchone()
            if not row:
                return False
            conn.execute(
                "UPDATE outreach_messages SET status = 'cancelled', updated_at = ? "
                "WHERE prospect_id = ? AND status IN ('draft', 'approved', 'pending_prev')",
                (now, pid),
            )
            label = {"replied": "Réponse IMAP", "bounced": "Rebond IMAP", "opt_out": "Opt-out IMAP"}.get(kind, kind)
            day = now[:10]
            note_line = f"[{day}] {label} : {clean_detail}"
            notes = (row["notes"] + "\n" + note_line).strip() if row["notes"] else note_line
            new_status = row["status"]
            new_em_status = None
            target_email = normalize_email(email_addr) or row["email_norm"]
            if kind == "replied" and new_status != "client":
                new_status = "replied"
            elif kind in ("bounced", "opt_out"):
                reason = "bounce" if kind == "bounced" else "opt_out"
                if target_email:
                    conn.execute(
                        "INSERT INTO suppression_list (value, kind, reason, created_at) VALUES (?, 'email', ?, ?) "
                        "ON CONFLICT(value) DO UPDATE SET reason = excluded.reason, created_at = excluded.created_at",
                        (target_email, reason, now),
                    )
                if new_status not in ("client", "replied"):
                    new_status = "dropped"
                new_em_status = "suppressed"
            if new_em_status:
                conn.execute(
                    "UPDATE prospects SET status = ?, email_status = ?, notes = ?, updated_at = ? WHERE id = ?",
                    (new_status, new_em_status, notes[:4000], now, pid),
                )
            else:
                conn.execute(
                    "UPDATE prospects SET status = ?, notes = ?, updated_at = ? WHERE id = ?",
                    (new_status, notes[:4000], now, pid),
                )
            self._add_event_conn(conn, pid, kind, clean_detail)
        return True

    def validation_queue(self, limit: int = 80, *, scope: str = "") -> list[dict[str, Any]]:
        """Prospects qualifiés prêts à passer dans la file de validation humaine (non encore approuvés/envoyés)."""
        sc = _scope_clause(scope, include_not_agency=False, alias="p")
        sc_and = f"\n              AND {sc}" if sc else ""
        sql = f"""
            SELECT p.* FROM prospects p
            WHERE p.status IN ('new', 'shortlist')
              AND p.email_norm != ''
              AND p.email_status NOT IN ('no_mx', 'invalid', 'disposable', 'suppressed'){sc_and}
              AND (
                  p.ai_fit IN ('yes', 'maybe')
                  OR EXISTS (SELECT 1 FROM outreach_messages m WHERE m.prospect_id = p.id AND m.status = 'draft')
              )
              AND NOT EXISTS (
                  SELECT 1 FROM outreach_messages m
                  WHERE m.prospect_id = p.id AND m.status IN ('approved', 'pending_prev', 'sent', 'imap_draft')
              )
            ORDER BY CASE p.ai_fit WHEN 'yes' THEN 0 WHEN 'maybe' THEN 1 ELSE 2 END,
                     COALESCE(p.ai_score, p.opportunity) DESC,
                     p.created_at DESC
            LIMIT ?
        """
        with self._connect() as conn:
            rows = conn.execute(sql, (int(limit),)).fetchall()
            out = []
            for r in rows:
                item = self._row(r, full=True)
                en = item.get("email_norm") or ""
                if self._is_suppressed_conn(conn, email=en, domain=item.get("host_key") or ""):
                    continue
                item["sequence_rows"] = [
                    dict(m) for m in conn.execute("SELECT * FROM outreach_messages WHERE prospect_id = ? ORDER BY step ASC", (item["id"],))
                ]
                item["duplicate_emails"] = [
                    dict(d) for d in conn.execute("SELECT id, name, status FROM prospects WHERE email_norm = ? AND id != ?", (en, item["id"]))
                ] if en else []
                out.append(item)
        return out

    def due_outreach_messages(self, now_utc: str, limit: int = 20) -> list[dict[str, Any]]:
        sql = """
            SELECT m.*, p.name AS prospect_name, p.country, p.locale, p.host_key, p.status AS prospect_status,
                   p.email_norm AS prospect_email_norm, p.email_status AS prospect_email_status
            FROM outreach_messages m
            JOIN prospects p ON p.id = m.prospect_id
            WHERE m.status = 'approved'
              AND (m.scheduled_at = '' OR m.scheduled_at <= ?)
            ORDER BY m.scheduled_at ASC, m.step ASC, m.created_at ASC
            LIMIT ?
        """
        with self._connect() as conn:
            rows = conn.execute(sql, (now_utc, int(limit))).fetchall()
        return [dict(r) for r in rows]

    def previous_message_id(self, pid: str, step: int) -> str:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT message_id FROM outreach_messages WHERE prospect_id = ? AND step < ? AND message_id != '' ORDER BY step DESC LIMIT 1",
                (pid, int(step)),
            ).fetchone()
        return row["message_id"] if row else ""

    def sent_today_count(self) -> int:
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        with self._connect() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM outreach_messages WHERE status = 'sent' AND sent_at LIKE ?", (day + "%",)).fetchone()[0])

    def contacted_lookup(self) -> tuple[dict[str, str], dict[str, str]]:
        """Retourne `(email_norm -> prospect_id, message_id -> prospect_id)` pour la veille IMAP."""
        with self._connect() as conn:
            by_email: dict[str, str] = {}
            for r in conn.execute(
                """SELECT id, email_norm FROM prospects
                   WHERE email_norm != '' AND (status IN ('contacted', 'shortlist', 'replied')
                     OR EXISTS (SELECT 1 FROM outreach_messages m WHERE m.prospect_id = prospects.id AND m.status IN ('sent', 'imap_draft', 'approved')))
                   ORDER BY CASE status WHEN 'contacted' THEN 0 ELSE 1 END, updated_at DESC"""
            ):
                by_email.setdefault(r["email_norm"], r["id"])
            by_msgid = {
                r["message_id"].strip("<>").lower(): r["prospect_id"]
                for r in conn.execute("SELECT prospect_id, message_id FROM outreach_messages WHERE message_id != ''")
            }
        return by_email, by_msgid

    def outreach_summary(self) -> dict[str, Any]:
        now = now_iso()
        settings = self.get_settings()
        with self._connect() as conn:
            approved_due = conn.execute("SELECT COUNT(*) FROM outreach_messages WHERE status = 'approved' AND (scheduled_at = '' OR scheduled_at <= ?)", (now,)).fetchone()[0]
            approved_later = conn.execute("SELECT COUNT(*) FROM outreach_messages WHERE status = 'approved' AND scheduled_at > ?", (now,)).fetchone()[0]
            pending_prev = conn.execute("SELECT COUNT(*) FROM outreach_messages WHERE status = 'pending_prev'").fetchone()[0]
            sent_total = conn.execute("SELECT COUNT(*) FROM outreach_messages WHERE status = 'sent'").fetchone()[0]
            failed = conn.execute("SELECT COUNT(*) FROM outreach_messages WHERE status = 'failed'").fetchone()[0]
            imap_drafts = conn.execute("SELECT COUNT(*) FROM outreach_messages WHERE status = 'imap_draft'").fetchone()[0]
        return {
            "sent_today": self.sent_today_count(),
            "sent_total": sent_total,
            "daily_limit": int(settings.get("mail_daily_limit") or 15),
            "approved_due": approved_due,
            "approved_later": approved_later,
            "pending_prev": pending_prev,
            "imap_drafts": imap_drafts,
            "failed": failed,
            "queue_count": len(self.validation_queue(limit=500)),
            "mail_enabled": settings.get("mail_enabled") == "1",
            "mail_configured": bool(settings.get("mail_smtp_host") and settings.get("mail_username") and settings.get("mail_password_set")),
            "next_send_at": settings.get("mail_next_send_at") or "",
            "imap_last_check": settings.get("mail_imap_last_check") or "",
        }

    def save_ai_result(
        self,
        pid: str,
        ai_data: dict[str, Any],
        *,
        playbook_id: str = "",
        engine: str = "",
        j0_subject: str = "",
        j0_body: str = "",
        locale: str = "",
        signature: str = "",
    ) -> None:
        """Enregistre le résultat JSON structuré de qualification IA + met à jour J0 et la séquence brouillon."""
        now = now_iso()
        fit = str(ai_data.get("fit") or "")
        score = ai_data.get("score")
        score_val = max(0, min(10, int(score))) if score is not None else None
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT message_engine, lang, locale, playbook_id, email, email_norm FROM prospects WHERE id = ?", (pid,)).fetchone()
            if not row:
                return
            fields: dict[str, Any] = {
                "ai_score": score_val,
                "ai_fit": fit,
                "ai_json": json.dumps(ai_data, ensure_ascii=False),
                "ai_status": "done",
                "ai_engine": engine[:80],
                "ai_analyzed_at": now,
                "playbook_id": playbook_id or row["playbook_id"],
                "updated_at": now,
            }
            if locale:
                fields["locale"] = locale
                fields["lang"] = locale.split("-", 1)[0].lower()
            if j0_body and row["message_engine"] != "edited":
                fields["message"] = j0_body
                fields["subject"] = j0_subject[:200]
                fields["message_engine"] = "ai"
            sets = ", ".join(f"{k} = ?" for k in fields)
            conn.execute(f"UPDATE prospects SET {sets} WHERE id = ?", (*fields.values(), pid))
            seq = ai_data.get("sequence") or []
            if fit in ("yes", "maybe") and seq:
                self._sync_sequence_drafts_conn(conn, pid, seq, row["email_norm"] or row["email"] or "", signature=signature)

    def save_ai_error(self, pid: str, error: str) -> None:
        now = now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE prospects SET ai_status = 'error', ai_json = ?, ai_analyzed_at = ?, updated_at = ? WHERE id = ?",
                (json.dumps({"error": str(error)[:400]}, ensure_ascii=False), now, now, pid),
            )

    def qualify_candidate_ids(
        self,
        *,
        campaign: str = "",
        min_score: int = 3,
        limit: int = 25,
        force: bool = False,
    ) -> list[str]:
        """Sélectionne les prospects à qualifier par l'IA (priorité shortlist, puis note d'opportunité)."""
        where = [
            "status IN ('new', 'shortlist')",
            "kind NOT IN ('pending', 'not_agency')",
            "email_status NOT IN ('no_mx', 'invalid', 'disposable', 'suppressed')",
            "(website != '' OR email_norm != '')",
        ]
        args: list[Any] = []
        if not force:
            where.append("ai_status != 'done'")
        if campaign:
            where.append("campaign = ?")
            args.append(campaign)
        if min_score > 0:
            where.append("(status = 'shortlist' OR kind = 'agency' OR opportunity >= ?)")
            args.append(int(min_score))
        sql = (
            f"SELECT id FROM prospects WHERE {' AND '.join(where)} "
            "ORDER BY CASE status WHEN 'shortlist' THEN 0 ELSE 1 END, opportunity DESC, created_at DESC LIMIT ?"
        )
        with self._connect() as conn:
            return [r["id"] for r in conn.execute(sql, (*args, int(limit)))]

    def set_no_site_score(self, pid: str) -> None:
        """Commerce sans site connu : cible pour un site en abonnement, à vérifier à la main."""
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE prospects SET kind = 'no_site', opportunity = 5, audited_at = ?, updated_at = ? WHERE id = ?",
                (now_iso(), now_iso(), pid),
            )

    def swap_website(self, pid: str, new_url: str) -> dict[str, Any] | None:
        """Remplace l'adresse du site (ex. ancien domaine abandonné) et remet le diagnostic en attente."""
        hk = site_key(new_url)
        if not hk:
            raise ValueError("Adresse de site invalide.")
        now = now_iso()
        with self._lock, self._connect() as conn:
            exists = conn.execute("SELECT 1 FROM prospects WHERE id = ?", (pid,)).fetchone()
            if not exists:
                return None
            conn.execute(
                "UPDATE prospects SET website = ?, host_key = ?, kind = 'pending', domain_warning = '', "
                "crawled_at = '', signals_json = '{}', ai_status = '', ai_fit = '', ai_score = NULL, "
                "message = '', subject = '', message_engine = '', updated_at = ? WHERE id = ?",
                (new_url, hk, now, pid),
            )
        return self.get(pid)

    def update(self, pid: str, fields: dict[str, Any]) -> dict[str, Any] | None:
        clean = {k: v for k, v in fields.items() if k in EDITABLE}
        if "status" in clean and clean["status"] not in STATUSES:
            raise ValueError("Statut inconnu")
        extra: dict[str, Any] = {}
        if clean.get("status") == "contacted":
            extra["contacted_at"] = now_iso()
        if "locale" in clean:
            loc = str(clean["locale"] or "").strip()
            clean["locale"] = loc
            if loc and "lang" not in clean:
                clean["lang"] = loc.split("-", 1)[0].lower()
        if "country" in clean:
            clean["country"] = str(clean["country"] or "").strip().lower()[:4]
        if "email" in clean:
            raw_e = str(clean["email"] or "").strip()
            en = normalize_email(raw_e)
            clean["email"] = en or raw_e.lower()
            extra["email_norm"] = en
            if "email_status" not in clean:
                extra["email_status"] = ""
                extra["email_checked_at"] = ""
        if "domain_warning" in clean and isinstance(clean["domain_warning"], dict):
            clean["domain_warning"] = json.dumps(clean["domain_warning"], ensure_ascii=False)
        elif "domain_warning" in clean and not clean["domain_warning"]:
            clean["domain_warning"] = ""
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
            if not row:
                return None
            item = self._row(row, full=True)
            en = item.get("email_norm") or ""
            if en:
                dups = conn.execute(
                    "SELECT id, name, status, campaign, host_key FROM prospects WHERE email_norm = ? AND id != ? ORDER BY name COLLATE NOCASE",
                    (en, pid),
                ).fetchall()
                item["duplicate_emails"] = [dict(r) for r in dups]
            else:
                item["duplicate_emails"] = []
            sup = self._is_suppressed_conn(conn, email=en, domain=item.get("host_key") or "")
            item["suppressed"] = sup
            item["sequence_rows"] = [
                dict(m) for m in conn.execute("SELECT * FROM outreach_messages WHERE prospect_id = ? ORDER BY step ASC", (pid,))
            ]
            item["events"] = [
                dict(e) for e in conn.execute("SELECT * FROM outreach_events WHERE prospect_id = ? ORDER BY created_at DESC LIMIT 20", (pid,))
            ]
        return item

    def list(self, *, status: str = "", campaign: str = "", min_score: int = 0, search: str = "", kind: str = "", email_filter: str = "", ai_filter: str = "", playbook: str = "", scope: str = "", include_not_agency: bool = True, limit: int = 500) -> list[dict[str, Any]]:
        where = ["1=1"]
        args: list[Any] = []
        sc = _scope_clause(scope, include_not_agency=include_not_agency)
        if sc:
            where.append(sc)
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
        if playbook:
            where.append("playbook_id = ?")
            args.append(playbook)
        if min_score:
            where.append("opportunity >= ?")
            args.append(int(min_score))
        if email_filter == "ok":
            where.append("email_status = 'ok'")
        elif email_filter == "bad":
            where.append("email_status IN ('no_mx', 'invalid', 'disposable', 'suppressed')")
        elif email_filter == "unchecked":
            where.append("email_norm != '' AND email_status = ''")
        elif email_filter == "dup":
            where.append("email_norm != '' AND email_norm IN (SELECT email_norm FROM prospects WHERE email_norm != '' GROUP BY email_norm HAVING COUNT(*) > 1)")
        if ai_filter == "fit":
            where.append("ai_fit IN ('yes', 'maybe')")
        elif ai_filter == "yes":
            where.append("ai_fit = 'yes'")
        elif ai_filter == "no":
            where.append("ai_fit = 'no'")
        elif ai_filter == "pending":
            where.append("ai_status != 'done'")
        if search:
            where.append("(name LIKE ? OR host_key LIKE ? OR email LIKE ? OR notes LIKE ? OR address LIKE ?)")
            args.extend([f"%{search}%"] * 5)
        sql = (
            f"SELECT * FROM prospects WHERE {' AND '.join(where)} "
            "ORDER BY CASE WHEN ai_fit = 'yes' THEN 0 WHEN ai_fit = 'maybe' THEN 1 WHEN ai_fit = '' THEN 2 ELSE 3 END, "
            "COALESCE(ai_score, opportunity) DESC, opportunity DESC, name COLLATE NOCASE LIMIT ?"
        )
        with self._connect() as conn:
            dup_set = {
                r["email_norm"]
                for r in conn.execute("SELECT email_norm FROM prospects WHERE email_norm != '' GROUP BY email_norm HAVING COUNT(*) > 1")
            }
            rows = conn.execute(sql, (*args, int(limit))).fetchall()
        out = []
        for r in rows:
            item = self._row(r)
            item["has_email_dup"] = bool(item.get("email_norm") and item["email_norm"] in dup_set)
            out.append(item)
        return out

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

    def unchecked_email_ids(self, *, limit: int = 1000, include_dropped: bool = False) -> list[str]:
        sql = "SELECT id FROM prospects WHERE email != '' AND email_status IN ('', 'error')"
        if not include_dropped:
            sql += " AND status != 'dropped'"
        sql += " ORDER BY opportunity DESC LIMIT ?"
        with self._connect() as conn:
            return [r["id"] for r in conn.execute(sql, (int(limit),))]

    def counts(self, *, scope: str = "", include_not_agency: bool = True) -> dict[str, Any]:
        today = date.today().isoformat()
        sc = _scope_clause(scope, include_not_agency=include_not_agency)
        w_and = f" AND {sc}" if sc else ""
        w_where = f" WHERE {sc}" if sc else ""
        sites_sql = _scope_clause("sites")
        ag_sql = _scope_clause("agencies", include_not_agency=False)
        ag_all_sql = _scope_clause("agencies", include_not_agency=True)
        with self._connect() as conn:
            by_status = {r["status"]: r["n"] for r in conn.execute(f"SELECT status, COUNT(*) AS n FROM prospects{w_where} GROUP BY status")}
            serious = conn.execute(f"SELECT COUNT(*) FROM prospects WHERE opportunity >= 4 AND status = 'new'{w_and}").fetchone()[0]
            due = conn.execute(
                f"SELECT COUNT(*) FROM prospects WHERE follow_up_date != '' AND follow_up_date <= ? AND status IN ('contacted','replied','shortlist'){w_and}",
                (today,),
            ).fetchone()[0]
            suppressed = conn.execute("SELECT COUNT(*) FROM suppression_list").fetchone()[0]
            email_bad = conn.execute(f"SELECT COUNT(*) FROM prospects WHERE status != 'dropped' AND email_status IN ('no_mx', 'invalid', 'disposable', 'suppressed'){w_and}").fetchone()[0]
            email_unchecked = conn.execute("SELECT COUNT(*) FROM prospects WHERE status != 'dropped' AND email != '' AND email_status IN ('', 'error')").fetchone()[0]
            email_dup_groups = conn.execute("SELECT COUNT(*) FROM (SELECT email_norm FROM prospects WHERE status != 'dropped' AND email_norm != '' GROUP BY email_norm HAVING COUNT(*) > 1)").fetchone()[0]
            ai_done = conn.execute("SELECT COUNT(*) FROM prospects WHERE status != 'dropped' AND ai_status = 'done'").fetchone()[0]
            ai_yes = conn.execute("SELECT COUNT(*) FROM prospects WHERE status != 'dropped' AND ai_fit = 'yes'").fetchone()[0]
            ai_pending = conn.execute(
                "SELECT COUNT(*) FROM prospects WHERE status IN ('new','shortlist') AND kind NOT IN ('pending','not_agency') "
                "AND email_status NOT IN ('no_mx','invalid','disposable','suppressed') AND ai_status != 'done' AND (website != '' OR email_norm != '')"
            ).fetchone()[0]
            campaigns = [
                {"campaign": r["campaign"], "total": r["n"]}
                for r in conn.execute(f"SELECT campaign, COUNT(*) AS n, MAX(created_at) AS last FROM prospects{w_where} GROUP BY campaign ORDER BY last DESC")
            ]
            # Totaux globaux par espace (pour les pastilles de la barre latérale)
            s_row = conn.execute(
                f"SELECT COUNT(*) AS total, SUM(status != 'dropped') AS active, SUM(opportunity >= 4 AND status = 'new') AS serious_new "
                f"FROM prospects WHERE {sites_sql}"
            ).fetchone()
            a_row = conn.execute(
                f"SELECT COUNT(*) AS total, SUM(status != 'dropped') AS active, SUM(opportunity >= 4 AND status = 'new') AS serious_new "
                f"FROM prospects WHERE {ag_sql}"
            ).fetchone()
            not_ag = conn.execute(
                f"SELECT COUNT(*) FROM prospects WHERE {ag_all_sql} AND kind = 'not_agency' AND status != 'dropped'"
            ).fetchone()[0]
        total = sum(by_status.values())
        return {
            "total": total, "by_status": by_status, "serious_new": serious, "follow_up_due": due,
            "suppressed": suppressed, "email_bad": email_bad, "email_unchecked": email_unchecked,
            "email_dup_groups": email_dup_groups, "ai_done": ai_done, "ai_yes": ai_yes, "ai_pending": ai_pending,
            "campaigns": campaigns,
            "not_agency": int(not_ag or 0),
            "scopes": {
                "sites": {
                    "total": int(s_row["total"] or 0),
                    "active": int(s_row["active"] or 0),
                    "serious_new": int(s_row["serious_new"] or 0),
                },
                "agencies": {
                    "total": int(a_row["total"] or 0),
                    "active": int(a_row["active"] or 0),
                    "serious_new": int(a_row["serious_new"] or 0),
                    "not_agency": int(not_ag or 0),
                },
            },
        }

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

    def campaign_names(self) -> list[str]:
        with self._connect() as conn:
            return [r[0] for r in conn.execute("SELECT DISTINCT campaign FROM prospects WHERE campaign != ''")]

    def list_searches(self, *, scope: str = "") -> list[dict[str, Any]]:
        ag_sql = _scope_clause("agencies", include_not_agency=True)
        with self._connect() as conn:
            rows = [dict(r) for r in conn.execute("SELECT * FROM searches ORDER BY COALESCE(NULLIF(last_run_at, ''), created_at) DESC")]
            stats = {
                r["campaign"]: dict(r)
                for r in conn.execute(
                    f"""SELECT campaign, COUNT(*) AS total,
                               SUM(opportunity >= 4 AND status != 'dropped') AS serious,
                               SUM(status = 'new') AS untouched,
                               SUM(status IN ('contacted', 'replied', 'client')) AS contacted,
                               SUM({ag_sql}) AS agency_rows,
                               SUM(kind = 'not_agency') AS not_agency_rows,
                               SUM(kind = 'agency') AS confirmed_agency_rows
                        FROM prospects GROUP BY campaign"""
                )
            }
        out = []
        for row in rows:
            s = stats.get(row["label"]) or {}
            total = int(s.get("total") or 0)
            ag_rows = int(s.get("agency_rows") or 0)
            site_rows = total - ag_rows
            is_agency = (
                row.get("kind") == "agencies"
                or row.get("trade_id") == "agences-web"
                or (row.get("kind") == "naf" and row.get("trade_id") in ("", "agences"))
                or (ag_rows > 0 and ag_rows >= site_rows)
            )
            row_scope = "agencies" if is_agency else "sites"
            row.update(
                total=total,
                serious=int(s.get("serious") or 0),
                untouched=int(s.get("untouched") or 0),
                contacted=int(s.get("contacted") or 0),
                not_agency=int(s.get("not_agency_rows") or 0),
                confirmed_agencies=int(s.get("confirmed_agency_rows") or 0),
                scope=row_scope,
            )
            if not scope or row_scope == scope:
                out.append(row)
        return out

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

    def get_settings(self) -> dict[str, Any]:
        """Retourne les réglages sûrs pour l'API/UI (`mail_password` est toujours masqué)."""
        with self._connect() as conn:
            stored = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings")}
        out: dict[str, Any] = {key: stored.get(key, MAIL_DEFAULTS.get(key, "")) for key in SETTING_KEYS}
        out["use_ai"] = stored.get("use_ai", "1")
        out["nightly_enabled"] = stored.get("nightly_enabled", "1")
        out["nightly_limit"] = stored.get("nightly_limit", "25")
        out["nightly_min_score"] = stored.get("nightly_min_score", "3")
        out["nightly_autostart_ai"] = stored.get("nightly_autostart_ai", "1")
        out["auto_qualify_after_search"] = stored.get("auto_qualify_after_search", "1")
        out["mail_password_set"] = bool(stored.get("mail_password"))
        out["mail_password"] = ""
        out["google_places_key_set"] = bool(stored.get("google_places_api_key"))
        out["google_places_api_key"] = ""
        return out

    def get_google_places_key(self) -> str:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = 'google_places_api_key'").fetchone()
        return str(row["value"]) if row else ""

    def get_mail_config(self) -> dict[str, Any]:
        """Usage interne uniquement (SMTP/IMAP) : inclut le mot de passe stocké."""
        with self._connect() as conn:
            stored = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings")}
        cfg: dict[str, Any] = {key: stored.get(key, MAIL_DEFAULTS.get(key, "")) for key in MAIL_SETTING_KEYS}
        cfg["mail_enabled"] = cfg["mail_enabled"] == "1"
        cfg["mail_weekdays_only"] = cfg["mail_weekdays_only"] == "1"
        for k, (lo, hi, default) in MAIL_INT_BOUNDS.items():
            try:
                cfg[k] = max(lo, min(hi, int(cfg[k] or default)))
            except (TypeError, ValueError):
                cfg[k] = default
        return cfg

    def signature_for(self, lang: str, locale: str = "") -> str:
        """Signature dans la langue du message, sinon la signature par défaut."""
        settings = self.get_settings()
        base = (locale.split("-", 1)[0] if locale else lang or "").lower()
        return str(settings.get(f"signature_{base}") or settings.get(f"signature_{lang}") or settings["signature"] or "")

    def set_settings(self, values: dict[str, Any]) -> dict[str, Any]:
        before = self.get_settings()
        with self._lock, self._connect() as conn:
            if values.get("mail_password_clear"):
                conn.execute("DELETE FROM settings WHERE key = 'mail_password'")
            if values.get("google_places_key_clear"):
                conn.execute("DELETE FROM settings WHERE key = 'google_places_api_key'")
            for key in SETTING_KEYS:
                if key not in values:
                    continue
                val = values[key]
                if key in ("mail_password", "google_places_api_key"):
                    # Ne jamais écraser un secret enregistré si le champ est laissé vide à l'écran.
                    if not str(val or ""):
                        continue
                    conn.execute(
                        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (key, str(val).strip()[:300]),
                    )
                    continue
                if key in ("use_ai", "nightly_enabled", "nightly_autostart_ai", "auto_qualify_after_search", *MAIL_BOOL_KEYS):
                    val = "1" if val in (True, "1", 1, "true") else "0"
                elif key == "nightly_limit":
                    try:
                        val = str(max(1, min(200, int(val))))
                    except (TypeError, ValueError):
                        val = "25"
                elif key == "nightly_min_score":
                    try:
                        val = str(max(0, min(10, int(val))))
                    except (TypeError, ValueError):
                        val = "3"
                elif key in MAIL_INT_BOUNDS:
                    lo, hi, default = MAIL_INT_BOUNDS[key]
                    try:
                        val = str(max(lo, min(hi, int(val))))
                    except (TypeError, ValueError):
                        val = str(default)
                limit = 600 if key in SIGNATURE_KEYS else 160 if key in MAIL_SETTING_KEYS else 40
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, str(val).strip()[:limit]),
                )
            after = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings")}
            if any(after.get(k, "") != before.get(k, "") for k in (*SIGNATURE_KEYS, "site_price", "monthly_price")):
                # Les brouillons pas encore envoyés seront réécrits avec la nouvelle signature et les nouveaux prix.
                conn.execute("UPDATE prospects SET message = '', message_engine = '' WHERE status = 'new' AND message_engine = 'template'")
        return self.get_settings()
