"""Serveur HTTP local, API REST, planificateur (périodique + Mode Nuit) et export Markdown/JSON pour LeadRadar."""
from __future__ import annotations

import json
import logging
import mimetypes
import re
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import APP_NAME, VERSION
from .ai_engine import LeadAnalyzer
from .collectors import collect_all_sources, test_reddit_oauth
from .config import (
    DATA_DIR,
    EXPORTS_DIR,
    WEB_DIR,
    ensure_dirs,
    load_config,
    save_config,
)
from .db import SILENT_AFTER_DAYS, LeadDB, make_lead_id, source_health, utcnow_iso
from .desktop import (
    ICON_PATH,
    install_desktop_integration,
    make_radar_icon,
    open_app_window,
    open_external_url,
    register_night_task,
    unregister_night_task,
)
from .heuristics import score_lead_heuristic
from .imap_ingestor import test_imap_connection
from .channels import ChannelsStore
from .directory import DirectoryStore
from .prospection import ProspectionService

log = logging.getLogger("leadradar.server")

AUTO_STATE_PATH = DATA_DIR / "automation_state.json"

CATEGORY_LABELS_FR = {
    "web_project": "Projet web / WordPress",
    "ai_rescue": "Sauvetage IA / No-Code",
    "freelance": "Mission / Freelance",
    "audit_legacy": "Audit / Legacy / Perf",
    "automation_api": "API / Automatisation",
    "agency_partner": "Agences / Tech Lead",
    "funding": "Levée de fonds (Startup)",
    "bounty_tender": "Bounty / Appel d'offres",
    "discussion": "Discussion / Veille",
}


def _load_auto_state() -> dict[str, Any]:
    try:
        return json.loads(AUTO_STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_auto_state(data: dict[str, Any]) -> None:
    ensure_dirs()
    tmp = AUTO_STATE_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(AUTO_STATE_PATH)


class Presence:
    """Suit l'activité de la fenêtre navigateur pour arrêter LeadRadar et son llama-server à la fermeture."""

    def __init__(self) -> None:
        self.last_request: float = time.time()
        self.bye_at: float | None = None

    def touch(self) -> None:
        self.last_request = time.time()


class AppState:
    """État partagé thread-safe du serveur LeadRadar."""

    def __init__(self, db: LeadDB | None = None, listen_port: int = 8780):
        self.cfg_lock = threading.RLock()
        self.cfg = load_config()
        self.listen_port = listen_port
        self.db = db or LeadDB()
        self.analyzer = LeadAnalyzer(self.db, self.get_config)
        # Outil Prospection : autonome (sa base, ses routes), partage config et verrou GPU/llama-server de l'analyzer.
        self.prospection = ProspectionService(self.get_config, analyzer=self.analyzer)
        self.directory = DirectoryStore()
        self.channels = ChannelsStore()
        self.presence = Presence()
        self.collect_lock = threading.Lock()
        self.nightly_lock = threading.Lock()
        self.last_collect: dict[str, Any] | None = None
        self.auto_state: dict[str, Any] = _load_auto_state()
        self.httpd: LeadRadarHTTPServer | None = None
        self.stopping = False

    def get_config(self) -> dict[str, Any]:
        with self.cfg_lock:
            return self.cfg

    def update_config(self, new_cfg: dict[str, Any]) -> dict[str, Any]:
        with self.cfg_lock:
            old_hash = self.analyzer.profile_hash()
            self.cfg = new_cfg
            save_config(self.cfg)
            new_hash = self.analyzer.profile_hash()
            if new_hash != old_hash:
                self.db.reset_ai_for_profile(new_hash)
            return self.cfg

    def _record_auto_state(self, **updates) -> None:
        self.auto_state.update(updates)
        _save_auto_state(self.auto_state)

    def automation_status(self) -> dict[str, Any]:
        cfg = self.get_config()
        auto = cfg.get("automation") or {}
        return {
            "auto_collect_enabled": bool(auto.get("auto_collect_enabled", True)),
            "auto_refresh_minutes": int(cfg.get("auto_refresh_minutes", 120)),
            "auto_analyze_after_collect": bool(auto.get("auto_analyze_after_collect", True)),
            "night_mode_enabled": bool(auto.get("night_mode_enabled", True)),
            "night_time": auto.get("night_time", "03:30"),
            "night_pregenerate_drafts": int(auto.get("night_pregenerate_drafts", 10)),
            "nightly_running": self.nightly_lock.locked(),
            "last_nightly_date": self.auto_state.get("last_nightly_date"),
            "last_nightly_at": self.auto_state.get("last_nightly_at"),
            "last_nightly_summary": self.auto_state.get("last_nightly_summary"),
            "last_auto_collect_at": self.auto_state.get("last_auto_collect_at"),
        }

    def trigger_collect(self, source_ids: list[str] | None = None, auto_analyze: bool = True) -> bool:
        if not self.collect_lock.acquire(blocking=False):
            return False

        def worker():
            try:
                cfg = self.get_config()
                summary = collect_all_sources(cfg, self.db, source_ids=source_ids)
                self.last_collect = summary
                self._record_auto_state(last_auto_collect_at=summary["at"])
                write_briefing_files(self.db, self.get_config())

                auto_cfg = cfg.get("automation") or {}
                should_analyze = (
                    auto_analyze
                    and cfg.get("ai", {}).get("enabled", True)
                    and auto_cfg.get("auto_analyze_after_collect", True)
                    and (summary.get("total_new", 0) > 0)
                )
                if should_analyze:
                    log.info("Auto-analyse IA après collecte (%d nouveaux leads)…", summary.get("total_new", 0))
                    self.analyzer.start_background()
            except Exception as e:
                log.exception("Erreur lors de la collecte : %s", e)
                self.last_collect = {"at": utcnow_iso(), "error": str(e), "sources_ok": 0, "sources_error": 1}
            finally:
                self.collect_lock.release()

        threading.Thread(target=worker, name="leadradar-collect", daemon=True).start()
        return True

    def run_nightly_sync(self) -> dict[str, Any]:
        """Routine complète (nuit ou manuelle) : collecte + analyse IA + pré-génération brouillons Top N + briefing."""
        with self.nightly_lock:
            cfg = self.get_config()
            auto = cfg.get("automation") or {}
            log.info("=== Début de la routine complète (collecte + IA + brouillons du matin) ===")

            with self.collect_lock:
                collect_res = collect_all_sources(cfg, self.db)
                self.last_collect = collect_res

            ai_res = {"analyzed": 0, "total": 0, "drafts_generated": 0, "engine": None, "error": None}
            if cfg.get("ai", {}).get("enabled", True):
                ai_res = self.analyzer.run_blocking(
                    limit=int(auto.get("night_max_analyze", 200)),
                    pregenerate_drafts=int(auto.get("night_pregenerate_drafts", 10)),
                    draft_tone=str(auto.get("night_draft_tone", "value_first")),
                )

            write_briefing_files(self.db, cfg)
            prosp_res: dict[str, Any] = {}
            try:
                self.prospection.tick_outreach(force_imap=True)
                prosp_res = self.prospection.run_nightly_batch()
            except Exception as e:
                log.exception("Routine nocturne Prospection en échec : %s", e)
                prosp_res = {"error": str(e)}

            now_local_date = datetime.now().strftime("%Y-%m-%d")
            summary = {
                "at": utcnow_iso(),
                "sources_ok": collect_res.get("sources_ok", 0),
                "total_new": collect_res.get("total_new", 0),
                "ai_analyzed": ai_res.get("analyzed", 0),
                "drafts_generated": ai_res.get("drafts_generated", 0),
                "ai_error": ai_res.get("error"),
                "prospection": prosp_res,
            }
            self._record_auto_state(
                last_nightly_date=now_local_date,
                last_nightly_at=summary["at"],
                last_nightly_summary=summary,
                last_auto_collect_at=collect_res.get("at"),
            )
            log.info(
                "=== Routine complète terminée : +%d nouveaux, %d qualifiés IA, %d brouillons préparés ===",
                summary["total_new"],
                summary["ai_analyzed"],
                summary["drafts_generated"],
            )
            return summary

    def trigger_nightly(self) -> bool:
        if self.nightly_lock.locked():
            return False

        def worker():
            try:
                self.run_nightly_sync()
            except Exception as e:
                log.exception("Erreur routine nocturne : %s", e)

        threading.Thread(target=worker, name="leadradar-nightly", daemon=True).start()
        return True

    def start_scheduler(self) -> None:
        """Surveille toutes les 30s : (1) déclenchement Mode Nuit à heure locale fixe, (2) collecte périodique."""

        def loop():
            last_periodic_ts = time.time()
            last_outreach_ts = 0.0
            while not self.stopping:
                for _ in range(6):
                    if self.stopping:
                        return
                    time.sleep(5)
                if self.stopping:
                    return

                cfg = self.get_config()
                auto = cfg.get("automation") or {}

                # 1. Mode Nuit (heure locale, 1 fois par jour dans la fenêtre [night_time, night_time + 90 min])
                if auto.get("night_mode_enabled", True) and not self.nightly_lock.locked():
                    night_str = str(auto.get("night_time") or "03:30").strip()
                    try:
                        nh, nm = [int(x) for x in night_str.split(":", 1)]
                        now_local = datetime.now()
                        today_str = now_local.strftime("%Y-%m-%d")
                        target_mins = nh * 60 + nm
                        cur_mins = now_local.hour * 60 + now_local.minute
                        if (
                            self.auto_state.get("last_nightly_date") != today_str
                            and target_mins <= cur_mins <= target_mins + 90
                        ):
                            log.info("Déclenchement automatique du Mode Nuit (%s)…", night_str)
                            self.trigger_nightly()
                            last_periodic_ts = time.time()
                            continue
                    except (ValueError, IndexError):
                        pass

                # 2. Collecte périodique + auto-analyse
                if auto.get("auto_collect_enabled", True) and not self.nightly_lock.locked():
                    interval_sec = max(15, int(cfg.get("auto_refresh_minutes", 120))) * 60
                    if time.time() - last_periodic_ts >= interval_sec:
                        last_periodic_ts = time.time()
                        log.info("Collecte périodique automatique…")
                        self.trigger_collect(auto_analyze=True)

                # 3. Prospection : veille IMAP (10 min) + envoi SMTP étalé (si activé)
                if time.time() - last_outreach_ts >= 60:
                    last_outreach_ts = time.time()
                    try:
                        self.prospection.tick_outreach()
                    except Exception as e:
                        log.warning("Tick Prospection en échec : %s", e)

        threading.Thread(target=loop, name="leadradar-scheduler", daemon=True).start()

    def start_watchdog(self) -> None:
        """Arrête proprement LeadRadar + llama-server ~5 s après la fermeture de la fenêtre (si quit_when_closed=True)."""

        def watch():
            while not self.stopping:
                time.sleep(1.5)
                if self.stopping:
                    return
                if not self.get_config().get("quit_when_closed", True):
                    continue
                bye_at = self.presence.bye_at
                if bye_at is None:
                    continue
                if self.presence.last_request > bye_at:
                    # Rechargement (F5) ou autre onglet encore actif : on annule la fermeture
                    self.presence.bye_at = None
                    continue
                if self.nightly_lock.locked():
                    # Ne coupe pas une routine nocturne planifiée en cours
                    continue
                if time.time() - bye_at >= 8.0:
                    log.info("Fenêtre fermée : arrêt de llama-server temporaire et du service LeadRadar")
                    self.stopping = True
                    self.analyzer.stopping = True
                    self.analyzer.stop_current_run()
                    if self.httpd is not None:
                        self.httpd.shutdown()
                    return

        threading.Thread(target=watch, name="leadradar-watchdog", daemon=True).start()


def build_briefing_markdown(db: LeadDB, cfg: dict[str, Any], days: int = 3, min_score: int | None = None) -> str:
    threshold = int(min_score if min_score is not None else cfg.get("ai", {}).get("threshold", 7))
    leads, total = db.list_leads(min_score=threshold, days=days, exclude_ignored=True, sort="score", limit=60)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    lines = [
        f"# LeadRadar — Briefing Opportunités ({now_str})",
        "",
        f"> Période : **{days} derniers jours** · Score minimal : **{threshold}/10** · **{total} opportunité(s)**",
        "",
    ]
    if not leads:
        lines.append("_Aucune opportunité dépassant ce seuil sur la période sélectionnée._")
        return "\n".join(lines)

    for idx, ld in enumerate(leads, 1):
        cat = CATEGORY_LABELS_FR.get(ld.get("effective_category", ""), ld.get("effective_category", ""))
        lang = (ld.get("lang") or "en").upper()
        badge_ai = "IA" if ld.get("ai_score") is not None else "Heuristique"
        lines.append(f"## {idx}. [{ld['effective_score']}/10 · {badge_ai}] {ld['title']}")
        lines.append(
            f"- **Source :** {ld['source_name']} · **Langue :** {lang} · **Catégorie :** {cat} · **Statut :** `{ld['status']}`"
        )
        lines.append(f"- **Lien :** {ld['external_url']}")
        if ld.get("ai_summary_fr"):
            lines.append(f"- **Résumé :** {ld['ai_summary_fr']}")
        if ld.get("ai_proposed_offer"):
            lines.append(f"- **Offre à proposer :** {ld['ai_proposed_offer']}")
        if ld.get("ai_reply_angle"):
            lines.append(f"- **Angle de réponse :** {ld['ai_reply_angle']}")
        elif ld.get("heuristic_signals"):
            lines.append(f"- **Signaux :** {', '.join(ld['heuristic_signals'])}")
        lines.append("")
    return "\n".join(lines)


def write_briefing_files(db: LeadDB, cfg: dict[str, Any]) -> None:
    ensure_dirs()
    threshold = int(cfg.get("ai", {}).get("threshold", 7))
    md = build_briefing_markdown(db, cfg, days=3, min_score=threshold)
    (EXPORTS_DIR / "briefing-du-jour.md").write_text(md, encoding="utf-8")
    leads, _ = db.list_leads(min_score=threshold, days=3, exclude_ignored=True, sort="score", limit=60)
    (EXPORTS_DIR / "briefing-du-jour.json").write_text(
        json.dumps({"generated_at": utcnow_iso(), "threshold": threshold, "leads": leads}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def _sources_health_summary(cfg: dict[str, Any], runs: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Sources actives en panne (échecs répétés) ou muettes (plus aucune annonce depuis des jours)."""
    down: list[dict[str, str]] = []
    checked = [(s["id"], s.get("name", s["id"]), float(s.get("silent_after_days", SILENT_AFTER_DAYS)))
               for s in cfg.get("sources", []) if s.get("enabled", True)]
    if (cfg.get("imap") or {}).get("enabled"):
        checked.append(("imap-alerts", "Alertes e-mail (IMAP)", SILENT_AFTER_DAYS))
    for sid, name, days in checked:
        h = source_health(runs.get(sid), days)
        if h["state"] in ("broken", "silent"):
            down.append({"id": sid, "name": name, "state": h["state"]})
    return {"down": down, "count": len(down)}


def _mask_imap(imap_cfg: dict[str, Any]) -> dict[str, Any]:
    out = dict(imap_cfg or {})
    out["password_set"] = bool(out.get("password"))
    out["password"] = ""
    return out


def _mask_reddit(reddit_cfg: dict[str, Any]) -> dict[str, Any]:
    out = dict(reddit_cfg or {})
    out["client_secret_set"] = bool(out.get("client_secret"))
    out["client_secret"] = ""
    return out


class LeadRadarHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def make_handler(state: AppState):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args) -> None:
            log.debug("%s - " + fmt, self.address_string(), *args)

        def _send_json(self, payload: Any, code: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_text(self, text: str, content_type: str = "text/plain; charset=utf-8", code: int = 200, filename: str | None = None) -> None:
            body = text.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            if filename:
                self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or "0")
            if length <= 0:
                return {}
            raw = self.rfile.read(min(length, 2_000_000))
            return json.loads(raw.decode("utf-8"))

        def _serve_static(self, rel_path: str) -> None:
            if rel_path == "/favicon.ico":
                if not ICON_PATH.exists():
                    make_radar_icon(ICON_PATH)
                data = ICON_PATH.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "image/x-icon")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

            clean = rel_path.lstrip("/") or "index.html"
            target = (WEB_DIR / clean).resolve()
            if not str(target).startswith(str(WEB_DIR.resolve())) or not target.is_file():
                target = (WEB_DIR / "index.html").resolve()
            if not target.is_file():
                self._send_json({"error": "Fichier statique introuvable"}, 404)
                return
            mime, _ = mimetypes.guess_type(str(target))
            data = target.read_bytes()
            self.send_response(200)
            self.send_header(
                "Content-Type",
                (mime or "application/octet-stream")
                + ("; charset=utf-8" if (mime or "").startswith("text/") or mime == "application/javascript" else ""),
            )
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            def q1(name: str, default: str = "") -> str:
                return (qs.get(name) or [default])[0]

            try:
                if path == "/api/health":
                    return self._send_json({"ok": True, "app": APP_NAME, "version": VERSION})

                if path.startswith("/api/"):
                    state.presence.touch()

                if path.startswith("/api/prospection/"):
                    code, payload = state.prospection.handle("GET", path, qs, {})
                    return self._send_json(payload, code)

                if path == "/api/status":
                    cfg = state.get_config()
                    threshold = int(cfg.get("ai", {}).get("threshold", 7))
                    return self._send_json(
                        {
                            "app": APP_NAME,
                            "version": VERSION,
                            "collecting": state.collect_lock.locked(),
                            "last_collect": state.last_collect,
                            "ai": state.analyzer.status(),
                            "automation": state.automation_status(),
                            "stats": state.db.get_stats(threshold=threshold),
                            "imap_enabled": bool((cfg.get("imap") or {}).get("enabled")),
                            "sources_health": _sources_health_summary(cfg, state.db.get_source_runs()),
                        }
                    )

                if path == "/api/leads":
                    leads, total = state.db.list_leads(
                        min_score=int(q1("min_score", "0") or 0),
                        lang=q1("lang", ""),
                        category=q1("category", ""),
                        source_id=q1("source_id", ""),
                        source_group=q1("source_group", ""),
                        status=q1("status", ""),
                        exclude_ignored=q1("include_ignored", "0") != "1",
                        days=int(q1("days", "0") or 0),
                        search=q1("search", ""),
                        starred_only=q1("starred", "0") == "1",
                        ai_only=q1("ai_only", "0") == "1",
                        sort=q1("sort", "score"),
                        limit=min(300, max(1, int(q1("limit", "100") or 100))),
                        offset=max(0, int(q1("offset", "0") or 0)),
                    )
                    return self._send_json({"leads": leads, "total": total})

                m_lead = re.fullmatch(r"/api/leads/([a-f0-9]+)", path)
                if m_lead:
                    lead = state.db.get_lead(m_lead.group(1))
                    if not lead:
                        return self._send_json({"error": "Lead introuvable"}, 404)
                    return self._send_json(lead)

                if path == "/api/sources":
                    cfg = state.get_config()
                    runs = state.db.get_source_runs()
                    out = []
                    for s in cfg.get("sources", []):
                        entry = dict(s)
                        entry["run"] = runs.get(s["id"])
                        entry["health"] = source_health(entry["run"], float(s.get("silent_after_days", SILENT_AFTER_DAYS)))
                        # Les clés d'API ne repartent jamais vers le navigateur : seulement « renseignée ou non »
                        key_fields = list(s.get("key_fields") or [])
                        if key_fields:
                            entry["keys_set"] = all(bool((s.get(k) or "").strip()) for k in key_fields)
                            for k in key_fields:
                                entry[k] = ""
                        out.append(entry)
                    return self._send_json(
                        {
                            "sources": out,
                            "imap": _mask_imap(cfg.get("imap") or {}),
                            "imap_run": runs.get("imap-alerts"),
                            "imap_health": source_health(runs.get("imap-alerts")),
                            "reddit": _mask_reddit(cfg.get("reddit") or {}),
                        }
                    )

                if path == "/api/directory":
                    listing = state.directory.list()
                    return self._send_json(
                        {
                            "communities": listing["communities"],
                            "removed_defaults": listing["removed_defaults"],
                            "customized": listing["customized"],
                            # Mots-clés Slack, recherches Discord, liens d'Accès rapides et modèles : modifiables (channels.py).
                            **state.channels.snapshot(),
                        }
                    )

                if path == "/api/channels":
                    return self._send_json(state.channels.snapshot())

                if path == "/api/config":
                    cfg = state.get_config()
                    return self._send_json(
                        {
                            "profile": cfg.get("profile", ""),
                            "offers": cfg.get("offers", []),
                            "ai": cfg.get("ai", {}),
                            "automation": cfg.get("automation", {}),
                            "open_mode": cfg.get("open_mode", "app"),
                            "quit_when_closed": bool(cfg.get("quit_when_closed", True)),
                            "imap": _mask_imap(cfg.get("imap") or {}),
                            "reddit": _mask_reddit(cfg.get("reddit") or {}),
                            "auto_refresh_minutes": cfg.get("auto_refresh_minutes", 120),
                            "max_age_days": cfg.get("max_age_days", 21),
                            "min_heuristic_for_llm": cfg.get("min_heuristic_for_llm", 3),
                        }
                    )

                if path == "/api/export":
                    days = int(q1("days", "3") or 3)
                    min_score = int(q1("min", str(state.get_config().get("ai", {}).get("threshold", 7))))
                    fmt = q1("format", "md").lower()
                    if fmt == "json":
                        leads, total = state.db.list_leads(min_score=min_score, days=days, exclude_ignored=True, limit=100)
                        return self._send_json({"generated_at": utcnow_iso(), "days": days, "min_score": min_score, "total": total, "leads": leads})
                    md = build_briefing_markdown(state.db, state.get_config(), days=days, min_score=min_score)
                    dl = q1("download", "0") == "1"
                    return self._send_text(
                        md,
                        content_type="text/markdown; charset=utf-8",
                        filename="leadradar-briefing.md" if dl else None,
                    )

                if path.startswith("/api/"):
                    return self._send_json({"error": "Endpoint introuvable"}, 404)

                return self._serve_static(path)
            except Exception as e:
                log.exception("Erreur GET %s : %s", path, e)
                return self._send_json({"error": str(e)}, 500)

        def do_POST(self) -> None:
            path = urllib.parse.urlparse(self.path).path
            try:
                if path == "/api/bye":
                    state.presence.bye_at = time.time()
                    self.send_response(204)
                    self.end_headers()
                    return

                state.presence.touch()
                body = self._read_json()

                if path.startswith("/api/prospection/"):
                    code, payload = state.prospection.handle("POST", path, {}, body)
                    return self._send_json(payload, code)
                if path.startswith("/api/channels/"):
                    code, payload = state.channels.handle("POST", path, body)
                    return self._send_json(payload, code)

                if path.startswith("/api/directory/"):
                    code, payload = state.directory.handle("POST", path, body)
                    return self._send_json(payload, code)

                if path == "/api/collect":
                    source_ids = body.get("source_ids")
                    started = state.trigger_collect(source_ids=source_ids, auto_analyze=bool(body.get("auto_analyze", True)))
                    return self._send_json({"started": started, "collecting": state.collect_lock.locked()})

                if path == "/api/analyze":
                    limit = body.get("limit")
                    lead_ids = body.get("lead_ids")
                    started = state.analyzer.start_background(limit=limit, lead_ids=lead_ids)
                    return self._send_json({"started": started, "ai": state.analyzer.status()})

                if path == "/api/analyze/stop":
                    stopped = state.analyzer.stop_current_run()
                    return self._send_json({"stopped": stopped, "ai": state.analyzer.status()})

                if path == "/api/run-nightly":
                    started = state.trigger_nightly()
                    return self._send_json({"started": started, "automation": state.automation_status()})

                if path == "/api/open-window":
                    cfg = state.get_config()
                    url = f"http://127.0.0.1:{state.listen_port}"
                    open_app_window(url, mode=cfg.get("open_mode", "app"), browser=cfg.get("browser", "chrome"))
                    return self._send_json({"ok": True, "url": url})

                if path == "/api/open-external":
                    ext = (body.get("url") or "").strip()
                    if not ext.startswith(("http://", "https://")):
                        return self._send_json({"error": "URL externe invalide"}, 400)
                    open_external_url(ext, browser=state.get_config().get("browser", "chrome"))
                    return self._send_json({"ok": True})

                if path == "/api/desktop/install":
                    cfg = state.get_config()
                    auto = cfg.get("automation") or {}
                    res = install_desktop_integration(
                        night_time=str(auto.get("night_time") or "03:30"),
                        with_night_task=bool(auto.get("night_mode_enabled", True)),
                    )
                    return self._send_json({"ok": True, **res})

                if path == "/api/shutdown":
                    self._send_json({"ok": True, "message": "Arrêt du service LeadRadar en cours…"})
                    def _stop():
                        time.sleep(0.3)
                        state.stopping = True
                        state.analyzer.stopping = True
                        state.analyzer._stop_own_engine()
                        if state.httpd is not None:
                            state.httpd.shutdown()
                    threading.Thread(target=_stop, daemon=True).start()
                    return

                if path == "/api/leads/capture":
                    title = (body.get("title") or "").strip()
                    text = (body.get("body") or "").strip()
                    if not title and not text:
                        return self._send_json({"error": "Colle au moins un titre ou le contenu du message."}, 400)
                    if not title:
                        title = text.splitlines()[0][:140]
                    source_name = (body.get("source_name") or "Capture Discord / Slack").strip()[:80]
                    source_group = (body.get("source_group") or "manual").strip()
                    ext_url = (body.get("external_url") or "").strip() or "https://discord.com/channels/@me"
                    author = (body.get("author") or "").strip()[:80]
                    lang_hint = (body.get("lang") or "auto").lower()

                    scored = score_lead_heuristic(
                        title,
                        text,
                        source_id="manual-capture",
                        source_type="manual",
                        source_lang="en" if lang_hint == "auto" else lang_hint,
                        default_category="ai_rescue",
                        is_manual=True,
                    )
                    final_lang = scored["lang"] if lang_hint == "auto" else lang_hint
                    lead_id = make_lead_id("manual", f"{source_name}:{title}:{text[:120]}:{time.time()}")
                    item = {
                        "id": lead_id,
                        "source_id": "manual-capture",
                        "source_name": source_name,
                        "source_type": "manual",
                        "source_group": source_group,
                        "external_url": ext_url,
                        "title": title[:260],
                        "body": text[:4000],
                        "author": author,
                        "lang": final_lang,
                        "published_at": utcnow_iso(),
                        "tags": ["Capture rapide", source_name],
                        "meta": {"captured_via": "ui"},
                        "heuristic_score": scored["heuristic_score"],
                        "heuristic_category": scored["heuristic_category"],
                        "heuristic_signals": scored["heuristic_signals"],
                        "status": "todo",
                        "is_manual": True,
                    }
                    state.db.upsert_leads([item])
                    if body.get("auto_analyze", True) and state.analyzer.status().get("live_endpoint_ready"):
                        state.analyzer.run_blocking(lead_ids=[lead_id])
                    lead = state.db.get_lead(lead_id)
                    return self._send_json({"lead": lead}, 201)

                m_draft = re.fullmatch(r"/api/leads/([a-f0-9]+)/draft-reply", path)
                if m_draft:
                    lead = state.db.get_lead(m_draft.group(1))
                    if not lead:
                        return self._send_json({"error": "Lead introuvable"}, 404)
                    tone = body.get("tone") or "value_first"
                    lang = body.get("lang") or "auto"
                    draft = state.analyzer.draft_reply(lead, tone=tone, target_lang=lang)
                    return self._send_json({"draft": draft})

                m_an = re.fullmatch(r"/api/leads/([a-f0-9]+)/analyze", path)
                if m_an:
                    lid = m_an.group(1)
                    if not state.db.get_lead(lid):
                        return self._send_json({"error": "Lead introuvable"}, 404)
                    started = state.analyzer.start_background(lead_ids=[lid])
                    return self._send_json({"started": started, "ai": state.analyzer.status()})

                if path == "/api/sources":
                    stype = (body.get("type") or "").strip()
                    name = (body.get("name") or "").strip()
                    if stype not in ("discourse", "reddit", "rss") or not name:
                        return self._send_json({"error": "Type (discourse, reddit, rss) et nom requis."}, 400)
                    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:32] or "custom"
                    sid = f"custom-{stype}-{slug}-{int(time.time()) % 10000}"
                    new_src: dict[str, Any] = {
                        "id": sid,
                        "type": stype,
                        "name": name,
                        "lang": (body.get("lang") or "en").lower(),
                        "group": body.get("group") or "custom",
                        "default_category": body.get("default_category") or "freelance",
                        "limit": int(body.get("limit") or 25),
                        "enabled": True,
                    }
                    if stype == "discourse":
                        base = (body.get("base_url") or "").strip().rstrip("/")
                        if not base.startswith("http"):
                            return self._send_json({"error": "URL de base Discourse invalide (ex. https://forum.exemple.com)"}, 400)
                        new_src["base_url"] = base
                        new_src["path"] = (body.get("path") or "/latest.json").strip()
                    elif stype == "reddit":
                        sub = (body.get("subreddit") or "").strip().lstrip("r/")
                        if not sub:
                            return self._send_json({"error": "Nom du subreddit requis (ex. webdev)"}, 400)
                        new_src["subreddit"] = sub
                        new_src["sort"] = body.get("sort") or "new"
                    else:
                        rss_url = (body.get("url") or "").strip()
                        if not rss_url.startswith("http"):
                            return self._send_json({"error": "URL du flux RSS/Atom invalide"}, 400)
                        new_src["url"] = rss_url

                    cfg = dict(state.get_config())
                    cfg["sources"] = list(cfg.get("sources") or []) + [new_src]
                    state.update_config(cfg)
                    return self._send_json({"source": new_src}, 201)

                if path == "/api/imap/test":
                    cfg_imap = dict((state.get_config().get("imap") or {}))
                    merged = {**cfg_imap, **{k: v for k, v in body.items() if k != "password" or v}}
                    return self._send_json(test_imap_connection(merged))

                if path == "/api/reddit/test":
                    cfg_reddit = dict((state.get_config().get("reddit") or {}))
                    merged = {**cfg_reddit, **{k: v for k, v in body.items() if k != "client_secret" or v}}
                    return self._send_json(test_reddit_oauth(merged))

                return self._send_json({"error": "Endpoint introuvable"}, 404)
            except Exception as e:
                log.exception("Erreur POST %s : %s", path, e)
                return self._send_json({"error": str(e)}, 500)

        def do_PATCH(self) -> None:
            path = urllib.parse.urlparse(self.path).path
            try:
                body = self._read_json()

                m_lead = re.fullmatch(r"/api/leads/([a-f0-9]+)", path)
                if m_lead:
                    lead = state.db.update_crm(m_lead.group(1), body)
                    if not lead:
                        return self._send_json({"error": "Lead introuvable"}, 404)
                    return self._send_json({"lead": lead})

                m_src = re.fullmatch(r"/api/sources/([a-zA-Z0-9._-]+)", path)
                if m_src:
                    sid = m_src.group(1)
                    cfg = dict(state.get_config())
                    updated = None
                    new_list = []
                    for s in cfg.get("sources") or []:
                        if s["id"] == sid:
                            s = dict(s)
                            if "enabled" in body:
                                s["enabled"] = bool(body["enabled"])
                            if "limit" in body:
                                s["limit"] = max(5, min(100, int(body["limit"])))
                            # Clés d'API (ex. ticket Mercado Público, app_id/app_key Adzuna) : seulement les champs déclarés
                            keys = body.get("keys") if isinstance(body.get("keys"), dict) else {}
                            for k in s.get("key_fields") or []:
                                if isinstance(keys.get(k), str) and keys[k].strip():
                                    s[k] = keys[k].strip()[:200]
                            updated = s
                        new_list.append(s)
                    if updated is None:
                        return self._send_json({"error": "Source introuvable"}, 404)
                    cfg["sources"] = new_list
                    state.update_config(cfg)
                    safe = {k: v for k, v in updated.items() if k not in (updated.get("key_fields") or [])}
                    return self._send_json({"source": safe})

                return self._send_json({"error": "Endpoint introuvable"}, 404)
            except Exception as e:
                log.exception("Erreur PATCH %s : %s", path, e)
                return self._send_json({"error": str(e)}, 500)

        def do_PUT(self) -> None:
            path = urllib.parse.urlparse(self.path).path
            try:
                body = self._read_json()
                if path == "/api/config":
                    cfg = dict(state.get_config())
                    if "profile" in body:
                        cfg["profile"] = str(body["profile"])
                    if "offers" in body and isinstance(body["offers"], list):
                        cfg["offers"] = body["offers"]
                    if "open_mode" in body and body["open_mode"] in ("app", "browser"):
                        cfg["open_mode"] = body["open_mode"]
                    if "quit_when_closed" in body:
                        cfg["quit_when_closed"] = bool(body["quit_when_closed"])
                    if "auto_refresh_minutes" in body:
                        cfg["auto_refresh_minutes"] = max(15, int(body["auto_refresh_minutes"]))
                    if "max_age_days" in body:
                        cfg["max_age_days"] = max(3, int(body["max_age_days"]))
                    if "min_heuristic_for_llm" in body:
                        cfg["min_heuristic_for_llm"] = max(0, min(10, int(body["min_heuristic_for_llm"])))
                    if "ai" in body and isinstance(body["ai"], dict):
                        ai_cur = dict(cfg.get("ai") or {})
                        ai_cur.update(body["ai"])
                        cfg["ai"] = ai_cur
                    task_sync_msg = None
                    if "automation" in body and isinstance(body["automation"], dict):
                        auto_cur = dict(cfg.get("automation") or {})
                        auto_cur.update(body["automation"])
                        cfg["automation"] = auto_cur
                        if auto_cur.get("night_mode_enabled"):
                            _, task_sync_msg = register_night_task(str(auto_cur.get("night_time") or "03:30"))
                        else:
                            unregister_night_task()
                            task_sync_msg = "Tâche nocturne Windows désactivée"
                    if "imap" in body and isinstance(body["imap"], dict):
                        imap_cur = dict(cfg.get("imap") or {})
                        incoming = dict(body["imap"])
                        incoming.pop("password_set", None)
                        if not incoming.get("password"):
                            incoming.pop("password", None)
                        imap_cur.update(incoming)
                        cfg["imap"] = imap_cur
                    if "reddit" in body and isinstance(body["reddit"], dict):
                        red_cur = dict(cfg.get("reddit") or {})
                        incoming = dict(body["reddit"])
                        sync_sources = bool(incoming.pop("sync_sources", True))
                        incoming.pop("client_secret_set", None)
                        if not incoming.get("client_secret"):
                            incoming.pop("client_secret", None)
                        red_cur.update(incoming)
                        cfg["reddit"] = red_cur
                        if sync_sources and "enabled" in red_cur:
                            enable_flag = bool(red_cur["enabled"]) and bool(red_cur.get("client_id")) and bool(red_cur.get("client_secret"))
                            cfg["sources"] = [
                                ({**s, "enabled": enable_flag} if s.get("type") == "reddit" else s)
                                for s in (cfg.get("sources") or [])
                            ]
                    saved = state.update_config(cfg)
                    return self._send_json(
                        {
                            "ok": True,
                            "task_sync_msg": task_sync_msg,
                            "profile": saved.get("profile"),
                            "offers": saved.get("offers"),
                            "ai": saved.get("ai"),
                            "automation": saved.get("automation"),
                            "imap": _mask_imap(saved.get("imap") or {}),
                            "reddit": _mask_reddit(saved.get("reddit") or {}),
                        }
                    )
                return self._send_json({"error": "Endpoint introuvable"}, 404)
            except Exception as e:
                log.exception("Erreur PUT %s : %s", path, e)
                return self._send_json({"error": str(e)}, 500)

        def do_DELETE(self) -> None:
            path = urllib.parse.urlparse(self.path).path
            try:
                if path.startswith("/api/prospection/"):
                    code, payload = state.prospection.handle("DELETE", path, {}, {})
                    return self._send_json(payload, code)
                if path.startswith("/api/channels/"):
                    code, payload = state.channels.handle("DELETE", path, {})
                    return self._send_json(payload, code)

                if path.startswith("/api/directory/"):
                    code, payload = state.directory.handle("DELETE", path, {})
                    return self._send_json(payload, code)

                m_lead = re.fullmatch(r"/api/leads/([a-f0-9]+)", path)
                if m_lead:
                    ok = state.db.delete_lead(m_lead.group(1))
                    return self._send_json({"deleted": ok}, 200 if ok else 404)

                m_src = re.fullmatch(r"/api/sources/([a-zA-Z0-9._-]+)", path)
                if m_src:
                    sid = m_src.group(1)
                    cfg = dict(state.get_config())
                    before = len(cfg.get("sources") or [])
                    cfg["sources"] = [s for s in (cfg.get("sources") or []) if s["id"] != sid]
                    if len(cfg["sources"]) == before:
                        return self._send_json({"error": "Source introuvable"}, 404)
                    state.update_config(cfg)
                    return self._send_json({"deleted": True})

                return self._send_json({"error": "Endpoint introuvable"}, 404)
            except Exception as e:
                log.exception("Erreur DELETE %s : %s", path, e)
                return self._send_json({"error": str(e)}, 500)

    return Handler


def run_server(
    port: int | None = None,
    open_browser: bool = True,
    open_mode: str | None = None,
    auto_collect_if_empty: bool = True,
) -> None:
    cfg = load_config()
    listen_port = int(port or cfg.get("port", 8780))
    state = AppState(listen_port=listen_port)
    httpd = LeadRadarHTTPServer(("127.0.0.1", listen_port), make_handler(state))
    state.httpd = httpd
    state.start_scheduler()
    state.start_watchdog()

    if not ICON_PATH.exists():
        make_radar_icon(ICON_PATH)

    if auto_collect_if_empty and state.db.get_stats().get("total", 0) == 0:
        log.info("Base vide au démarrage : lancement d'une première collecte en arrière-plan…")
        state.trigger_collect(auto_analyze=True)

    url = f"http://127.0.0.1:{listen_port}"
    log.info("LeadRadar %s prêt sur %s", VERSION, url)
    print(f"\n  LeadRadar v{VERSION} -> {url}\n  Appuie sur Ctrl+C pour arrêter.\n", flush=True)

    if open_browser:
        mode = open_mode or cfg.get("open_mode", "app")
        browser = cfg.get("browser", "chrome")
        threading.Timer(0.6, lambda: open_app_window(url, mode=mode, browser=browser)).start()

    try:
        httpd.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("\nArrêt de LeadRadar…", flush=True)
    finally:
        state.stopping = True
        state.prospection.stop()
        state.analyzer.stopping = True
        state.analyzer._stop_own_engine()
        httpd.server_close()
