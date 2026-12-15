"""Base SQLite pour LeadRadar : leads, scoring heuristique & IA, CRM, brouillons et journaux."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .config import DB_PATH, ensure_dirs

CRM_STATUSES = (
    "new",        # Nouveau
    "todo",       # À répondre
    "replied",    # Répondu
    "talking",    # En discussion
    "proposal",   # Proposition envoyée
    "won",        # Gagné
    "ignored",    # Ignoré
)

CATEGORIES = (
    "web_project",
    "ai_rescue",
    "freelance",
    "audit_legacy",
    "automation_api",
    "agency_partner",
    "funding",
    "bounty_tender",
    "discussion",
)


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_lead_id(source_id: str, external_key: str) -> str:
    raw = f"{source_id}::{external_key.strip().lower()}".encode("utf-8")
    return hashlib.sha1(raw).hexdigest()[:20]


_SOURCE_PREFIX_RE = re.compile(r"^\s*\[[^\]]*\]\s*")


def title_key(title: str) -> str:
    """Titre comparable d'une source à l'autre : sans le préfixe « [pmp.lu] », les accents ni la ponctuation."""
    text = unicodedata.normalize("NFKD", _SOURCE_PREFIX_RE.sub("", title or ""))
    return re.sub(r"[^a-z0-9]+", "", "".join(c for c in text if not unicodedata.combining(c)).lower())


SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS leads (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL,
    source_name TEXT NOT NULL,
    source_type TEXT NOT NULL,
    source_group TEXT NOT NULL DEFAULT 'international',
    external_url TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    author TEXT NOT NULL DEFAULT '',
    lang TEXT NOT NULL DEFAULT 'en',
    published_at TEXT NOT NULL,
    first_seen_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    tags_json TEXT NOT NULL DEFAULT '[]',
    meta_json TEXT NOT NULL DEFAULT '{}',

    -- Scoring heuristique instantané
    heuristic_score INTEGER NOT NULL DEFAULT 0,
    heuristic_category TEXT NOT NULL DEFAULT 'discussion',
    heuristic_signals_json TEXT NOT NULL DEFAULT '[]',

    -- Analyse IA approfondie (locale Ajean ou API distante)
    ai_score INTEGER,
    ai_category TEXT,
    ai_urgency TEXT,
    ai_budget_signal TEXT,
    ai_summary_fr TEXT,
    ai_why_match TEXT,
    ai_proposed_offer TEXT,
    ai_reply_angle TEXT,
    ai_analyzed_at TEXT,
    ai_profile_hash TEXT,
    ai_retried INTEGER NOT NULL DEFAULT 0,

    -- Score effectif (IA si présent, sinon heuristique)
    effective_score INTEGER NOT NULL DEFAULT 0,
    effective_category TEXT NOT NULL DEFAULT 'discussion',

    -- Mini-CRM
    status TEXT NOT NULL DEFAULT 'new',
    notes TEXT NOT NULL DEFAULT '',
    estimated_value TEXT NOT NULL DEFAULT '',
    follow_up_date TEXT NOT NULL DEFAULT '',
    replied_at TEXT NOT NULL DEFAULT '',
    starred INTEGER NOT NULL DEFAULT 0,
    is_manual INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_leads_score ON leads(effective_score DESC, published_at DESC);
CREATE INDEX IF NOT EXISTS idx_leads_status ON leads(status, effective_score DESC);
CREATE INDEX IF NOT EXISTS idx_leads_source ON leads(source_id, published_at DESC);
CREATE INDEX IF NOT EXISTS idx_leads_lang ON leads(lang);
CREATE INDEX IF NOT EXISTS idx_leads_cat ON leads(effective_category);
CREATE INDEX IF NOT EXISTS idx_leads_published ON leads(published_at DESC);

CREATE TABLE IF NOT EXISTS source_runs (
    source_id TEXT PRIMARY KEY,
    source_name TEXT NOT NULL,
    source_type TEXT NOT NULL,
    last_run_at TEXT NOT NULL,
    status TEXT NOT NULL,
    fetched_count INTEGER NOT NULL DEFAULT 0,
    new_count INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS reply_drafts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    tone TEXT NOT NULL,
    lang TEXT NOT NULL,
    content TEXT NOT NULL,
    engine TEXT NOT NULL DEFAULT 'template',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_drafts_lead ON reply_drafts(lead_id, created_at DESC);
"""


SOURCE_HEALTH_COLUMNS = {
    "first_run_at": "TEXT NOT NULL DEFAULT ''",
    "last_ok_at": "TEXT NOT NULL DEFAULT ''",
    "last_nonempty_at": "TEXT NOT NULL DEFAULT ''",
    "consecutive_errors": "INTEGER NOT NULL DEFAULT 0",
    "consecutive_empty": "INTEGER NOT NULL DEFAULT 0",
}

# Une source qui échoue une seule fois est souvent un simple délai dépassé : on parle de panne au 2e échec d'affilée.
BROKEN_AFTER_ERRORS = 2
# Une source qui répond sans rien lire est « muette » après ce nombre de passages vides d'affilée...
SILENT_AFTER_EMPTY_RUNS = 3
# ... et si elle n'a rien lu depuis ce nombre de jours (réglable par source avec silent_after_days).
SILENT_AFTER_DAYS = 3


def _age_days(iso: str) -> float | None:
    if not iso:
        return None
    try:
        dt = datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return (datetime.now(timezone.utc) - dt).total_seconds() / 86400


def source_health(run: dict[str, Any] | None, silent_after_days: float = SILENT_AFTER_DAYS) -> dict[str, Any]:
    """État d'une source à partir de ses passages : ok, error (1er échec), broken (échecs répétés),
    silent (répond mais ne lit plus rien depuis des jours), never (jamais lancée).
    `since` est le dernier passage utile (dernier succès, ou dernière annonce lue)."""
    if not run:
        return {"state": "never", "since": "", "detail": ""}
    errors = int(run.get("consecutive_errors") or 0)
    if run.get("status") != "ok":
        state = "broken" if errors >= BROKEN_AFTER_ERRORS else "error"
        detail = f"{errors} échecs d'affilée" if errors > 1 else "1er échec"
        return {"state": state, "since": run.get("last_ok_at") or "", "detail": detail}
    empty = int(run.get("consecutive_empty") or 0)
    ref = run.get("last_nonempty_at") or run.get("first_run_at") or ""
    age = _age_days(ref)
    if empty >= SILENT_AFTER_EMPTY_RUNS and age is not None and age >= silent_after_days:
        return {"state": "silent", "since": run.get("last_nonempty_at") or "", "detail": f"{empty} passages sans annonce"}
    return {"state": "ok", "since": "", "detail": ""}


class LeadDB:
    """Accès thread-safe à la base SQLite de LeadRadar."""

    def __init__(self, db_path: Path | None = None):
        ensure_dirs()
        self.path = Path(db_path or DB_PATH)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(SCHEMA_SQL)
            # Suivi de santé des sources, ajouté après coup aux bases existantes
            have = {r["name"] for r in conn.execute("PRAGMA table_info(source_runs)").fetchall()}
            for col, decl in SOURCE_HEALTH_COLUMNS.items():
                if col not in have:
                    conn.execute(f"ALTER TABLE source_runs ADD COLUMN {col} {decl}")

    @staticmethod
    def _row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        d = dict(row)
        for key, out_key in (
            ("tags_json", "tags"),
            ("meta_json", "meta"),
            ("heuristic_signals_json", "heuristic_signals"),
        ):
            try:
                d[out_key] = json.loads(d.pop(key) or ("[]" if out_key != "meta" else "{}"))
            except (ValueError, TypeError):
                d[out_key] = [] if out_key != "meta" else {}
        d["starred"] = bool(d.get("starred"))
        d["is_manual"] = bool(d.get("is_manual"))
        return d

    @staticmethod
    def _collected_elsewhere(conn: sqlite3.Connection, it: dict[str, Any]) -> bool:
        """Appel d'offres déjà en base par une autre source : un marché luxembourgeois paraît sur pmp.lu et sur TED.
        Même date limite et même titre, l'un des deux pouvant être tronqué ; le premier arrivé est gardé."""
        deadline = str((it.get("meta") or {}).get("deadline") or "")
        key = title_key(it.get("title", ""))
        if not deadline or len(key) < 20:
            return False
        rows = conn.execute(
            "SELECT title FROM leads WHERE source_id != ? AND "
            "CASE WHEN json_valid(meta_json) THEN json_extract(meta_json, '$.deadline') END = ?",
            (it["source_id"], deadline),
        ).fetchall()
        for row in rows:
            short, long_ = sorted((key, title_key(row["title"])), key=len)
            if len(short) >= 20 and long_.startswith(short):
                return True
        return False

    def upsert_leads(self, items: list[dict[str, Any]]) -> tuple[int, int]:
        """Insère ou met à jour une liste de leads. Retourne (total_traités, nouveaux)."""
        if not items:
            return 0, 0
        now = utcnow_iso()
        new_count = 0
        with self._lock, self._connect() as conn:
            for it in items:
                lead_id = it["id"]
                existing = conn.execute(
                    "SELECT id, ai_score, ai_category, status FROM leads WHERE id = ?",
                    (lead_id,),
                ).fetchone()
                h_score = int(it.get("heuristic_score", 0))
                h_cat = it.get("heuristic_category", "discussion")
                tags_json = json.dumps(it.get("tags") or [], ensure_ascii=False)
                meta_json = json.dumps(it.get("meta") or {}, ensure_ascii=False)
                sig_json = json.dumps(it.get("heuristic_signals") or [], ensure_ascii=False)

                if existing is None:
                    if self._collected_elsewhere(conn, it):
                        continue
                    new_count += 1
                    conn.execute(
                        """
                        INSERT INTO leads (
                            id, source_id, source_name, source_type, source_group,
                            external_url, title, body, author, lang,
                            published_at, first_seen_at, updated_at,
                            tags_json, meta_json,
                            heuristic_score, heuristic_category, heuristic_signals_json,
                            effective_score, effective_category,
                            status, is_manual
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            lead_id,
                            it["source_id"],
                            it["source_name"],
                            it["source_type"],
                            it.get("source_group", "international"),
                            it["external_url"],
                            it["title"],
                            it.get("body", ""),
                            it.get("author", ""),
                            it.get("lang", "en"),
                            it.get("published_at") or now,
                            now,
                            now,
                            tags_json,
                            meta_json,
                            h_score,
                            h_cat,
                            sig_json,
                            h_score,
                            h_cat,
                            it.get("status", "new"),
                            1 if it.get("is_manual") else 0,
                        ),
                    )
                else:
                    eff_score = existing["ai_score"] if existing["ai_score"] is not None else h_score
                    eff_cat = existing["ai_category"] or h_cat
                    conn.execute(
                        """
                        UPDATE leads SET
                            title = ?,
                            body = CASE WHEN length(?) > length(body) THEN ? ELSE body END,
                            updated_at = ?,
                            tags_json = ?,
                            meta_json = ?,
                            heuristic_score = ?,
                            heuristic_category = ?,
                            heuristic_signals_json = ?,
                            effective_score = ?,
                            effective_category = ?
                        WHERE id = ?
                        """,
                        (
                            it["title"],
                            it.get("body", ""),
                            it.get("body", ""),
                            now,
                            tags_json,
                            meta_json,
                            h_score,
                            h_cat,
                            sig_json,
                            eff_score,
                            eff_cat,
                            lead_id,
                        ),
                    )
        return len(items), new_count

    def save_ai_result(self, lead_id: str, result: dict[str, Any], profile_hash: str) -> None:
        now = utcnow_iso()
        score = result.get("score")
        category = result.get("category")
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT heuristic_score, heuristic_category FROM leads WHERE id = ?",
                (lead_id,),
            ).fetchone()
            if row is None:
                return
            eff_score = int(score) if score is not None else int(row["heuristic_score"])
            eff_cat = category if category else row["heuristic_category"]
            conn.execute(
                """
                UPDATE leads SET
                    ai_score = ?,
                    ai_category = ?,
                    ai_urgency = ?,
                    ai_budget_signal = ?,
                    ai_summary_fr = ?,
                    ai_why_match = ?,
                    ai_proposed_offer = ?,
                    ai_reply_angle = ?,
                    ai_analyzed_at = ?,
                    ai_profile_hash = ?,
                    ai_retried = ?,
                    effective_score = ?,
                    effective_category = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    score,
                    category,
                    result.get("urgency"),
                    result.get("budget_signal"),
                    result.get("summary_fr"),
                    result.get("why_match"),
                    result.get("proposed_offer"),
                    result.get("reply_angle"),
                    now,
                    profile_hash,
                    1 if result.get("retried") else 0,
                    eff_score,
                    eff_cat,
                    now,
                    lead_id,
                ),
            )

    def rescore_heuristics(self, scorer: Any) -> tuple[int, int]:
        """Recalcule le score heuristique de tous les leads (après un changement des règles de notation).

        `scorer(lead_dict)` renvoie le dict de `score_lead_heuristic`. Le score effectif suit le nouveau score
        heuristique tant que l'IA n'a pas noté le lead. Retourne (leads traités, scores modifiés).
        """
        changed = 0
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT id, source_id, source_type, title, body, lang, is_manual, heuristic_score, "
                "heuristic_category, ai_score, ai_category FROM leads"
            ).fetchall()
            for r in rows:
                res = scorer(dict(r))
                h_score = int(res["heuristic_score"])
                h_cat = res["heuristic_category"]
                if h_score != r["heuristic_score"] or h_cat != r["heuristic_category"]:
                    changed += 1
                eff_score = r["ai_score"] if r["ai_score"] is not None else h_score
                eff_cat = r["ai_category"] or h_cat
                conn.execute(
                    """
                    UPDATE leads SET
                        heuristic_score = ?,
                        heuristic_category = ?,
                        heuristic_signals_json = ?,
                        effective_score = ?,
                        effective_category = ?
                    WHERE id = ?
                    """,
                    (
                        h_score,
                        h_cat,
                        json.dumps(res.get("heuristic_signals") or [], ensure_ascii=False),
                        eff_score,
                        eff_cat,
                        r["id"],
                    ),
                )
        return len(rows), changed

    def reset_ai_for_profile(self, new_profile_hash: str) -> int:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE leads SET
                    ai_score = NULL,
                    ai_analyzed_at = NULL,
                    ai_retried = 0,
                    effective_score = heuristic_score,
                    effective_category = heuristic_category
                WHERE ai_profile_hash IS NOT NULL
                  AND ai_profile_hash != ?
                  AND status IN ('new', 'todo')
                """,
                (new_profile_hash,),
            )
            return cur.rowcount

    def get_pending_for_ai(
        self,
        profile_hash: str,
        days: int = 14,
        min_heuristic: int = 3,
        limit: int = 120,
    ) -> list[dict[str, Any]]:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM leads
                WHERE (ai_score IS NULL OR ai_profile_hash IS NULL OR ai_profile_hash != ?)
                  AND ai_retried = 0
                  AND status IN ('new', 'todo')
                  AND (is_manual = 1 OR (published_at >= ? AND heuristic_score >= ?))
                ORDER BY is_manual DESC, heuristic_score DESC, published_at DESC
                LIMIT ?
                """,
                (profile_hash, cutoff, min_heuristic, limit),
            ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def list_leads(
        self,
        *,
        min_score: int = 0,
        lang: str = "",
        category: str = "",
        source_id: str = "",
        source_group: str = "",
        status: str = "",
        exclude_ignored: bool = True,
        days: int = 0,
        search: str = "",
        starred_only: bool = False,
        ai_only: bool = False,
        sort: str = "score",
        limit: int = 120,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        where: list[str] = []
        params: list[Any] = []

        if min_score > 0:
            where.append("effective_score >= ?")
            params.append(min_score)
        if lang:
            where.append("lang = ?")
            params.append(lang.lower())
        if category:
            where.append("effective_category = ?")
            params.append(category)
        if source_id:
            where.append("source_id = ?")
            params.append(source_id)
        if source_group:
            where.append("source_group = ?")
            params.append(source_group)
        if status:
            if status == "pipeline":
                where.append("status IN ('todo', 'replied', 'talking', 'proposal', 'won')")
            else:
                where.append("status = ?")
                params.append(status)
        elif exclude_ignored:
            where.append("status != 'ignored'")
        if days > 0:
            cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
            where.append("published_at >= ?")
            params.append(cutoff)
        if starred_only:
            where.append("starred = 1")
        if ai_only:
            where.append("ai_score IS NOT NULL")
        if search:
            q = f"%{search.strip()}%"
            where.append(
                "(title LIKE ? OR body LIKE ? OR author LIKE ? OR source_name LIKE ? "
                "OR COALESCE(ai_summary_fr,'') LIKE ? OR COALESCE(notes,'') LIKE ?)"
            )
            params.extend([q, q, q, q, q, q])

        where_sql = ("WHERE " + " AND ".join(where)) if where else ""
        order_sql = {
            "score": "effective_score DESC, published_at DESC",
            "date": "published_at DESC, effective_score DESC",
            "updated": "updated_at DESC",
        }.get(sort, "effective_score DESC, published_at DESC")

        with self._lock, self._connect() as conn:
            total = conn.execute(f"SELECT COUNT(*) FROM leads {where_sql}", params).fetchone()[0]
            rows = conn.execute(
                f"SELECT * FROM leads {where_sql} ORDER BY {order_sql} LIMIT ? OFFSET ?",
                params + [limit, offset],
            ).fetchall()
        return [self._row_to_dict(r) for r in rows], total

    def get_lead(self, lead_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
            lead = self._row_to_dict(row)
            if lead is not None:
                drafts = conn.execute(
                    "SELECT id, tone, lang, content, engine, created_at FROM reply_drafts "
                    "WHERE lead_id = ? ORDER BY created_at DESC LIMIT 10",
                    (lead_id,),
                ).fetchall()
                lead["drafts"] = [dict(d) for d in drafts]
        return lead

    def update_crm(self, lead_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {}
        if "status" in patch and patch["status"] in CRM_STATUSES:
            allowed["status"] = patch["status"]
            if patch["status"] == "replied" and not patch.get("replied_at"):
                allowed["replied_at"] = utcnow_iso()
        if "notes" in patch:
            allowed["notes"] = str(patch["notes"])
        if "estimated_value" in patch:
            allowed["estimated_value"] = str(patch["estimated_value"])[:80]
        if "follow_up_date" in patch:
            allowed["follow_up_date"] = str(patch["follow_up_date"])[:32]
        if "starred" in patch:
            allowed["starred"] = 1 if patch["starred"] else 0
        if "lang" in patch and str(patch["lang"]).lower() in ("fr", "en", "es", "pt"):
            allowed["lang"] = str(patch["lang"]).lower()

        if not allowed:
            return self.get_lead(lead_id)

        allowed["updated_at"] = utcnow_iso()
        sets = ", ".join(f"{k} = ?" for k in allowed)
        vals = list(allowed.values()) + [lead_id]
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE leads SET {sets} WHERE id = ?", vals)
        return self.get_lead(lead_id)

    def delete_lead(self, lead_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM leads WHERE id = ?", (lead_id,))
            return cur.rowcount > 0

    def get_hot_leads_without_drafts(self, threshold: int = 7, days: int = 5, limit: int = 10) -> list[dict[str, Any]]:
        """Retourne les meilleurs leads chauds récents qui n'ont pas encore de brouillon de réponse."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT l.* FROM leads l
                WHERE l.effective_score >= ?
                  AND l.status IN ('new', 'todo')
                  AND l.first_seen_at >= ?
                  AND NOT EXISTS (SELECT 1 FROM reply_drafts d WHERE d.lead_id = l.id)
                ORDER BY l.effective_score DESC, l.published_at DESC
                LIMIT ?
                """,
                (threshold, cutoff, limit),
            ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def add_draft(self, lead_id: str, tone: str, lang: str, content: str, engine: str) -> dict[str, Any]:
        now = utcnow_iso()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO reply_drafts (lead_id, tone, lang, content, engine, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (lead_id, tone, lang, content, engine, now),
            )
            return {
                "id": cur.lastrowid,
                "lead_id": lead_id,
                "tone": tone,
                "lang": lang,
                "content": content,
                "engine": engine,
                "created_at": now,
            }

    def record_source_run(
        self,
        source_id: str,
        source_name: str,
        source_type: str,
        status: str,
        fetched_count: int = 0,
        new_count: int = 0,
        error: str = "",
    ) -> None:
        now = utcnow_iso()
        ok = status == "ok"
        with self._lock, self._connect() as conn:
            prev = conn.execute("SELECT * FROM source_runs WHERE source_id = ?", (source_id,)).fetchone()
            prev = dict(prev) if prev else {}
            first_run_at = prev.get("first_run_at") or now
            last_ok_at = now if ok else (prev.get("last_ok_at") or "")
            last_nonempty_at = now if ok and fetched_count > 0 else (prev.get("last_nonempty_at") or "")
            consecutive_errors = 0 if ok else int(prev.get("consecutive_errors") or 0) + 1
            if not ok:
                consecutive_empty = int(prev.get("consecutive_empty") or 0)
            else:
                consecutive_empty = 0 if fetched_count > 0 else int(prev.get("consecutive_empty") or 0) + 1
            conn.execute(
                """
                INSERT INTO source_runs (source_id, source_name, source_type, last_run_at, status, fetched_count, new_count, error,
                                         first_run_at, last_ok_at, last_nonempty_at, consecutive_errors, consecutive_empty)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_id) DO UPDATE SET
                    source_name = excluded.source_name,
                    source_type = excluded.source_type,
                    last_run_at = excluded.last_run_at,
                    status = excluded.status,
                    fetched_count = excluded.fetched_count,
                    new_count = excluded.new_count,
                    error = excluded.error,
                    first_run_at = excluded.first_run_at,
                    last_ok_at = excluded.last_ok_at,
                    last_nonempty_at = excluded.last_nonempty_at,
                    consecutive_errors = excluded.consecutive_errors,
                    consecutive_empty = excluded.consecutive_empty
                """,
                (
                    source_id, source_name, source_type, now, status, fetched_count, new_count, error[:400],
                    first_run_at, last_ok_at, last_nonempty_at, consecutive_errors, consecutive_empty,
                ),
            )

    def get_source_runs(self) -> dict[str, dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM source_runs ORDER BY last_run_at DESC").fetchall()
        return {r["source_id"]: dict(r) for r in rows}

    def get_stats(self, threshold: int = 7) -> dict[str, Any]:
        today_cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
        week_cutoff = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._lock, self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM leads WHERE status != 'ignored'").fetchone()[0]
            hot = conn.execute(
                "SELECT COUNT(*) FROM leads WHERE effective_score >= ? AND status != 'ignored'",
                (threshold,),
            ).fetchone()[0]
            hot_today = conn.execute(
                "SELECT COUNT(*) FROM leads WHERE effective_score >= ? AND status != 'ignored' AND first_seen_at >= ?",
                (threshold, today_cutoff),
            ).fetchone()[0]
            new_high = conn.execute(
                "SELECT COUNT(*) FROM leads WHERE effective_score >= ? AND status = 'new'",
                (threshold,),
            ).fetchone()[0]
            ai_scored = conn.execute("SELECT COUNT(*) FROM leads WHERE ai_score IS NOT NULL").fetchone()[0]
            by_status = {
                r["status"]: r["cnt"]
                for r in conn.execute("SELECT status, COUNT(*) AS cnt FROM leads GROUP BY status").fetchall()
            }
            by_lang = {
                r["lang"]: r["cnt"]
                for r in conn.execute(
                    "SELECT lang, COUNT(*) AS cnt FROM leads WHERE status != 'ignored' GROUP BY lang"
                ).fetchall()
            }
            by_category = {
                r["effective_category"]: r["cnt"]
                for r in conn.execute(
                    "SELECT effective_category, COUNT(*) AS cnt FROM leads WHERE status != 'ignored' GROUP BY effective_category"
                ).fetchall()
            }
            source_perf = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT source_id, source_name,
                           COUNT(*) AS total,
                           SUM(CASE WHEN effective_score >= ? THEN 1 ELSE 0 END) AS hot,
                           SUM(CASE WHEN status IN ('replied','talking','proposal','won') THEN 1 ELSE 0 END) AS engaged,
                           SUM(CASE WHEN status = 'won' THEN 1 ELSE 0 END) AS won
                    FROM leads
                    WHERE status != 'ignored' AND first_seen_at >= ?
                    GROUP BY source_id, source_name
                    ORDER BY hot DESC, total DESC
                    LIMIT 25
                    """,
                    (threshold, week_cutoff),
                ).fetchall()
            ]
        pipeline_active = sum(by_status.get(s, 0) for s in ("todo", "replied", "talking", "proposal"))
        return {
            "total": total,
            "hot": hot,
            "hot_today": hot_today,
            "new_high": new_high,
            "ai_scored": ai_scored,
            "pipeline_active": pipeline_active,
            "won": by_status.get("won", 0),
            "by_status": by_status,
            "by_lang": by_lang,
            "by_category": by_category,
            "source_perf": source_perf,
            "threshold": threshold,
        }

    def prune_old(self, max_age_days: int = 30) -> int:
        """Nettoie les anciens leads non engagés selon leur date de découverte (ne touche jamais aux suivis/favoris/manuels)."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=max_age_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                DELETE FROM leads
                WHERE first_seen_at < ?
                  AND status IN ('new', 'ignored')
                  AND starred = 0
                  AND is_manual = 0
                """,
                (cutoff,),
            )
            return cur.rowcount
