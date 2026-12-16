"""Service Prospection : enchaîne recherche, diagnostic et rédaction, et expose ses routes HTTP.

Le serveur de LeadRadar ne connaît de cet outil qu'une méthode : `handle(method, path, query, body)`.
"""
from __future__ import annotations

import concurrent.futures as cf
import logging
import os
import random
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from ..ai_engine import LLMUnavailable
from . import audit as audit_mod
from . import agencies, atout_france, cadastur, crawler, deliverability, finder, mailer, messages, places, playbooks, portugal_rnt, qualifier, quebec_sit
from .store import STATUSES, SUPPRESSION_REASONS, ProspectStore

log = logging.getLogger("leadradar.prospection")

STATUS_LABELS = {
    "new": "À trier",
    "shortlist": "À contacter",
    "contacted": "Contacté",
    "replied": "A répondu",
    "client": "Client",
    "dropped": "Écarté",
}
KIND_LABELS = {
    "pending": "En attente de diagnostic",
    "site": "Site diagnostiqué",
    "presence_only": "Seulement une page de plateforme",
    "no_site": "Pas de site connu",
    "dead": "Site injoignable",
    "blocked": "À vérifier à la main",
    "agency": "Agence web",
    "not_agency": "Pas une agence web",
}
MAX_PER_RUN = 400
MAX_CSV_ROWS = 2000
WORKERS = 8
CRAWL_WORKERS = 4
AGENCY_SCAN_PER_DEPARTMENT = 250  # entreprises du registre examinées par département et par passage
AGENCY_SITE_WORKERS = 16  # la recherche des sites attend surtout le DNS


def _default_db_path() -> Path:
    override = os.environ.get("LEADRADAR_PROSPECTION_DB")
    if override:
        return Path(override)
    from ..config import DATA_DIR

    return DATA_DIR / "prospection.db"


class ProspectionService:
    def __init__(self, get_cfg: Callable[[], dict[str, Any]] | None = None, db_path: Path | None = None, analyzer: Any | None = None):
        self.store = ProspectStore(db_path or _default_db_path())
        self.data_dir = self.store.db_path.parent  # les registres téléchargés vivent à côté de la base
        self.get_cfg = get_cfg or (lambda: {})
        self.analyzer = analyzer
        self._queue_lock = threading.Lock()
        self._exec_lock = threading.Lock()
        self._outreach_lock = threading.Lock()
        self._worker_thread: threading.Thread | None = None
        self._mem_works: dict[str, Callable[[], str]] = {}
        self._active_job_id = ""
        self._active_job_kind = ""
        self._last_persist_at = 0.0
        self._cancel = threading.Event()
        self._stop_worker = threading.Event()
        self.job: dict[str, Any] = {"id": "", "kind": "", "running": False, "phase": "", "label": "", "done": 0, "total": 0, "current": "", "error": "", "summary": ""}
        # Toute tâche restée en « running » après une fermeture brutale passe en « paused » (reprise manuelle ou nocturne).
        self.store.pause_stale_jobs()

    # ------------------------------------------------------------------ File persistante de tâches

    def stop(self) -> None:
        """Arrête proprement le worker de fond (appelé à la fermeture du serveur LeadRadar)."""
        self._stop_worker.set()
        self._cancel.set()
        if self.analyzer is not None and self._active_job_kind == "qualify_batch":
            self.analyzer.cancel_requested = True

    def _progress(self, *, phase: str | None = None, done: int | None = None, total: int | None = None, current: str | None = None, force_db: bool = False) -> None:
        if phase is not None:
            self.job["phase"] = phase
        if done is not None:
            self.job["done"] = int(done)
        if total is not None:
            self.job["total"] = int(total)
        if current is not None:
            self.job["current"] = str(current)
        jid = self._active_job_id
        now = time.monotonic()
        if jid and (force_db or now - self._last_persist_at >= 1.5):
            self._last_persist_at = now
            self.store.update_job(jid, done=self.job["done"], total=self.job["total"], current=self.job["current"])

    def _start(self, label: str, work: Callable[[], str], *, kind: str = "task", payload: dict[str, Any] | None = None) -> bool:
        """Enfile une tâche persistante et démarre le worker si inactif. Retourne toujours True."""
        with self._queue_lock:
            row = self.store.enqueue_job(kind, label, payload or {})
            self._mem_works[row["id"]] = work
            if not self.job["running"]:
                self.job = {"id": row["id"], "kind": kind, "running": True, "phase": kind, "label": label, "done": 0, "total": 0, "current": "En attente…", "error": "", "summary": ""}
            self._ensure_worker_locked()
        return True

    def _enqueue(self, kind: str, label: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        with self._queue_lock:
            row = self.store.enqueue_job(kind, label, payload or {})
            if not self.job["running"]:
                self.job = {"id": row["id"], "kind": kind, "running": True, "phase": kind, "label": label, "done": 0, "total": 0, "current": "En attente…", "error": "", "summary": ""}
            self._ensure_worker_locked()
        return row

    def _ensure_worker_locked(self) -> None:
        if self._worker_thread is not None and self._worker_thread.is_alive():
            return
        self._stop_worker.clear()
        self._worker_thread = threading.Thread(target=self._worker_loop, name="prospection-worker", daemon=True)
        self._worker_thread.start()

    def _worker_loop(self) -> None:
        while not self._stop_worker.is_set():
            if not self._exec_lock.acquire(blocking=False):
                time.sleep(0.25)
                continue
            row = None
            try:
                row = self.store.claim_next_job()
                if not row:
                    return
                self._execute_claimed_job(row)
            finally:
                self._exec_lock.release()
            if row is None:
                return

    def _execute_claimed_job(self, row: dict[str, Any]) -> None:
        jid = row["id"]
        kind = row["kind"]
        payload = row.get("payload") or {}
        work = self._mem_works.pop(jid, None)
        self._cancel.clear()
        self._active_job_id = jid
        self._active_job_kind = kind
        self._last_persist_at = 0.0
        self.job = {"id": jid, "kind": kind, "running": True, "phase": kind, "label": row["label"], "done": 0, "total": 0, "current": "", "error": "", "summary": ""}
        try:
            summary = work() if work is not None else self._dispatch_persisted(kind, payload)
            if self._stop_worker.is_set():
                status = "paused"
            elif self._cancel.is_set():
                status = "cancelled"
            else:
                status = "done"
            self.store.update_job(jid, status=status, done=self.job["done"], total=self.job["total"], current="", summary=summary)
            self.job.update(running=False, phase="", current="", summary=summary, error="")
        except (finder.FinderError, cadastur.CadasturError, atout_france.AtoutFranceError, agencies.AgencyError, places.PlacesError, portugal_rnt.PortugalRNTError, quebec_sit.QuebecSITError, ValueError, LLMUnavailable) as e:
            err = str(e)
            self.store.update_job(jid, status="failed", current="", error=err)
            self.job.update(running=False, phase="", current="", error=err)
        except Exception as e:  # une tâche de fond ne doit jamais faire tomber le serveur
            log.exception("Tâche Prospection en échec : %s", e)
            err = f"Erreur inattendue : {type(e).__name__}: {str(e)[:160]}"
            self.store.update_job(jid, status="failed", current="", error=err)
            self.job.update(running=False, phase="", current="", error=err)
        finally:
            self._active_job_id = ""
            self._active_job_kind = ""

    def _dispatch_persisted(self, kind: str, payload: dict[str, Any]) -> str:
        """Exécute une tâche reprise depuis SQLite (après redémarrage ou pause)."""
        if kind == "qualify_batch":
            return self._run_qualify_batch(payload)[0]
        if kind == "crawl_batch":
            return self._run_qualify_batch(dict(payload, crawl_only=True))[0]
        if kind == "verify_emails":
            ids = payload.get("ids") or self.store.unchecked_email_ids(limit=int(payload.get("limit") or 1000))
            ok_n, bad_n = self._verify_emails_many(ids)
            return f"Vérification MX terminée ({len(ids)} e-mail(s)) : {ok_n} valide(s), {bad_n} invalide(s) ou exclu(s)."
        if kind == "audit":
            ids = payload.get("ids") or self.store.pending_ids()
            audited, serious = self._audit_many(ids)
            return f"{audited} site(s) diagnostiqué(s) à nouveau, {serious} avec un défaut sérieux."
        if kind == "search":
            return self._exec_search(str(payload.get("trade_id") or ""), str(payload.get("place_text") or ""), bool(payload.get("include_no_site")))
        if kind == "agencies":
            return self._exec_agencies(str(payload.get("departments") or ""), bool(payload.get("include_solo")))
        if kind == "naf":
            return self._exec_naf_registry(
                str(payload.get("preset_id") or ""),
                str(payload.get("naf_text") or ""),
                str(payload.get("departments") or ""),
                bool(payload.get("include_solo")),
            )
        if kind == "places":
            return self._exec_places(
                str(payload.get("query") or ""),
                include_no_site=bool(payload.get("include_no_site")),
                max_results=int(payload.get("max_results") or 60),
                playbook_id=str(payload.get("playbook_id") or ""),
                language_code=str(payload.get("language_code") or "fr"),
            )
        raise ValueError(f"Type de tâche non reprenable : {kind}")

    def cancel_current(self) -> None:
        self._cancel.set()
        if self.analyzer is not None and self._active_job_kind == "qualify_batch":
            self.analyzer.cancel_requested = True

    def resume_job(self, jid: str) -> bool:
        with self._queue_lock:
            ok = self.store.resume_job(jid)
            if ok:
                self._ensure_worker_locked()
            return ok

    def cancel_job(self, jid: str) -> str:
        state = self.store.cancel_job(jid)
        if state == "running" and self._active_job_id == jid:
            self.cancel_current()
            self._mem_works.pop(jid, None)
            return "cancelling"
        if state == "cancelled":
            self._mem_works.pop(jid, None)
        return state

    @staticmethod
    def _filter_note(stats: dict[str, int]) -> str:
        parts: list[str] = []
        if stats.get("dup_email"):
            parts.append(f"{stats['dup_email']} doublon(s) e-mail ignoré(s)")
        if stats.get("suppressed"):
            parts.append(f"{stats['suppressed']} exclu(s)")
        return (" · " + ", ".join(parts)) if parts else ""

    @staticmethod
    def _is_agency_prospect(p: dict[str, Any]) -> bool:
        """Un prospect issu du registre agences ou du playbook `agences-web` est diagnostiqué comme une agence."""
        return p.get("origin") == agencies.ORIGIN or p.get("playbook_id") == "agences-web"

    def _audit_many(self, ids: list[str], registry: dict[str, dict[str, Any]] | None = None) -> tuple[int, int]:
        """Diagnostique les prospects donnés, vérifie les MX et pose le garde-fou domaine abandonné.

        Retourne `(diagnostiqués, avec défaut sérieux)` (ou agences confirmées avec e-mail).
        """
        todo = []
        for pid in ids:
            p = self.store.get(pid)
            if not p:
                continue
            if not p["website"]:
                self.store.set_no_site_score(pid)
                if p.get("email") and p.get("email_status") in ("", "error"):
                    chk = deliverability.check_email_mx(p["email"])
                    self.store.save_email_check(pid, chk)
                continue
            todo.append(p)
        self.job.update(phase="audit", done=0, total=len(todo))
        serious = 0
        done = 0

        def one(p: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any] | None, dict[str, str] | None]:
            if self._cancel.is_set():
                return p, None, None, None
            if self._is_agency_prospect(p):
                known = (registry or {}).get(p["id"]) or (p.get("audit") or {}).get("agency") or {}
                res = agencies.qualify(p["website"], known)
            else:
                res = audit_mod.audit_site(p["website"])
            contacts = res.get("contacts") or {}
            primary_email = p.get("email") or (contacts.get("emails") or [""])[0]
            email_check: dict[str, Any] | None = None
            if primary_email and not self.store.is_suppressed(email=primary_email):
                email_check = deliverability.check_email_mx(primary_email)
            warning = deliverability.detect_alternate_domain(
                p.get("host_key") or res.get("host") or "",
                res.get("kind") or "site",
                res.get("defects") or [],
                [p.get("email") or "", *(contacts.get("emails") or [])],
                final_url=res.get("final_url") or "",
            )
            return p, res, email_check, warning

        with cf.ThreadPoolExecutor(max_workers=WORKERS) as pool:
            for p, result, email_check, warning in pool.map(one, todo):
                done += 1
                self.job.update(done=done, current=p["name"])
                if result is None:
                    continue
                self.store.save_audit(p["id"], result, email_check=email_check, domain_warning=warning)
                if self._is_agency_prospect(p):
                    if p.get("origin") == agencies.ORIGIN:
                        site_name = (result.get("agency") or {}).get("site_name") or ""
                        if site_name and site_name != p["name"] and p["status"] == "new":
                            self.store.update(p["id"], {"name": site_name})  # le nom tel que l'agence l'écrit
                    if result.get("kind") == "agency" and (p.get("email") or (result.get("contacts") or {}).get("emails")):
                        serious += 1
                elif int(result.get("opportunity") or 0) >= 4:
                    serious += 1
        return len(todo), serious

    def start_search(self, trade_id: str, place_text: str, include_no_site: bool = False) -> bool:
        trade = finder.TRADE_BY_ID.get(trade_id)
        if not trade:
            raise ValueError("Choisis un métier dans la liste.")
        if len((place_text or "").strip()) < 2:
            raise ValueError("Indique une ville.")
        return self._start(
            f"{trade['label']} · {place_text.strip()}",
            lambda: self._exec_search(trade_id, place_text, include_no_site),
            kind="search",
            payload={"trade_id": trade_id, "place_text": place_text.strip(), "include_no_site": include_no_site},
        )

    def _exec_search(self, trade_id: str, place_text: str, include_no_site: bool = False) -> str:
        trade = finder.TRADE_BY_ID.get(trade_id)
        if not trade:
            raise ValueError("Choisis un métier dans la liste.")
        self._progress(phase="search", current="Localisation de la ville…", force_db=True)
        place = finder.geocode(place_text)
        campaign = f"{trade['label']} · {place['name']}"

        # Registre officiel d'abord, quand il en existe un pour ce pays et ce métier : bien plus complet.
        registry: list[dict[str, Any]] = []
        registry_note = ""
        registry_name = ""
        if place["country"] == "br" and trade_id in cadastur.REGISTRIES:
            registry_name = "Cadastur"
            self.job["current"] = f"Lecture du registre officiel Cadastur ({cadastur.REGISTRIES[trade_id]['label']})…"
            try:
                registry = cadastur.find_businesses(self.data_dir / "cadastur", trade_id, place["name"], place.get("region", ""))
            except cadastur.CadasturError as e:
                registry_note = f" Registre Cadastur indisponible ({e})."
        elif place["country"] == "fr" and trade_id in atout_france.TRADES:
            registry_name = "Atout France"
            self.job["current"] = "Lecture de la liste officielle Atout France des hébergements classés…"
            try:
                registry = atout_france.find_businesses(self.data_dir / "atout-france", trade_id, place["name"])
            except atout_france.AtoutFranceError as e:
                registry_note = f" Liste Atout France indisponible ({e})."
        elif place["country"] == "pt" and trade_id in portugal_rnt.TRADES:
            registry_name = "Turismo de Portugal"
            self.job["current"] = "Lecture du registre officiel Turismo de Portugal (RNET)…"
            try:
                registry = portugal_rnt.find_businesses(self.data_dir / "portugal-rnt", trade_id, place["name"])
            except portugal_rnt.PortugalRNTError as e:
                registry_note = f" Registre Turismo de Portugal indisponible ({e})."
        elif place["country"] == "ca" and (place.get("region") or "").lower() == "qc" and trade_id in quebec_sit.TRADES:
            registry_name = "SIT Québec"
            self.job["current"] = "Lecture du registre officiel SIT Québec (Données Québec)…"
            try:
                registry = quebec_sit.find_businesses(self.data_dir / "quebec-sit", trade_id, place["name"])
            except quebec_sit.QuebecSITError as e:
                registry_note = f" Registre SIT Québec indisponible ({e})."

        self.job["current"] = f"Recherche dans OpenStreetMap : {place['display_name']}"
        try:
            osm = finder.find_businesses(trade_id, place, quick=bool(registry))
        except finder.FinderError:
            if not registry:
                raise
            osm = []  # OpenStreetMap saturé : le registre suffit
            registry_note += " OpenStreetMap n'a pas répondu, résultats du registre seul."

        known = {b["host_key"] for b in registry if b["host_key"]}
        if registry:
            # Le registre fait foi : d'OpenStreetMap on ne garde que les sites qu'il ne connaît pas.
            # Ses fiches sans site seraient des doublons, sous un autre nom, d'établissements déjà listés.
            found = registry + [b for b in osm if b["host_key"] and b["host_key"] not in known]
        else:
            found = osm
        with_site = [b for b in found if b["website"]]
        without = [b for b in found if not b["website"]]
        wanted = with_site + (without if include_no_site else [])
        kept = wanted[:MAX_PER_RUN]
        ids, new_count = self.store.add_candidates(
            kept, trade=trade["label"], place=place["name"], campaign=campaign,
            lang=place["lang"], locale=place.get("locale") or "", country=place.get("country") or "", origin="osm",
        )
        add_note = self._filter_note(self.store.last_add_stats)
        if not kept:
            extra = f" ({len(without)} fiche(s) sans site connu : coche la case pour les inclure)" if without else ""
            return f"Aucun commerce avec un site trouvé pour « {trade['label']} » à {place['display_name']}{extra}.{registry_note}"
        audited, serious = self._audit_many(ids)
        source = f", dont {sum(1 for b in kept if b.get('origin') in ('cadastur', 'atout-france', 'portugal-rnt', 'quebec-sit'))} du registre {registry_name}" if registry else ""
        cut = f" (limité à {MAX_PER_RUN} par recherche sur {len(wanted)})" if len(wanted) > MAX_PER_RUN else ""
        stopped = " Arrêté avant la fin." if self._cancel.is_set() else ""
        left_out = f" {len(without)} autre(s) sans site déclaré, non inclus (coche la case pour les ajouter)." if without and not include_no_site else ""
        summary = (
            f"{place['display_name']} : {len(kept)} commerce(s){source}{cut}, {new_count} nouveau(x){add_note}. "
            f"{audited} site(s) diagnostiqué(s), {serious} avec un défaut sérieux.{left_out}{stopped}{registry_note}"
            f"{self._maybe_enqueue_auto_qualify(campaign, new_count)}"
        )
        self.store.record_search(
            campaign, kind="place", trade_id=trade_id, place=place_text.strip(),
            include_no_site=include_no_site, lang=place["lang"], summary=summary,
        )
        return summary

    def start_urls(self, text: str, lang: str = "fr", label: str = "", locale: str = "", country: str = "", playbook_id: str = "") -> bool:
        items = finder.parse_pasted(text)
        if not items:
            raise ValueError("Aucune adresse de site reconnue. Colle une adresse par ligne.")
        lang, locale = messages.resolve_locale(lang, locale)
        campaign = (label or "").strip()[:80] or "Liste collée"
        pb = (playbook_id or "").strip()[:48]
        if pb:
            for it in items:
                it["playbook_id"] = pb

        def work() -> str:
            ids, new_count = self.store.add_candidates(
                items[:MAX_PER_RUN], trade="", place="", campaign=campaign,
                lang=lang, locale=locale, country=country, origin="manual",
            )
            add_note = self._filter_note(self.store.last_add_stats)
            audited, serious = self._audit_many(ids)
            stopped = " Arrêté avant la fin." if self._cancel.is_set() else ""
            summary = (
                f"{len(items[:MAX_PER_RUN])} adresse(s), dont {new_count} nouvelle(s){add_note}. "
                f"{audited} site(s) diagnostiqué(s), {serious} avec un défaut sérieux.{stopped}"
                f"{self._maybe_enqueue_auto_qualify(campaign, new_count, playbook_id=pb)}"
            )
            self.store.record_search(campaign, kind="urls", trade_id=pb, lang=lang, summary=summary)
            return summary

        return self._start(campaign, work, kind="urls")

    def start_csv(
        self,
        text: str,
        *,
        lang: str = "fr",
        locale: str = "",
        country: str = "",
        label: str = "",
        run_audit: bool = True,
        playbook_id: str = "",
    ) -> bool:
        items, skipped = finder.parse_csv(text)
        if not items:
            raise ValueError("Aucune ligne exploitable dans ce CSV (il faut au moins un site web, ou un nom + e-mail).")
        lang, locale = messages.resolve_locale(lang, locale)
        campaign = (label or "").strip()[:80] or "Import CSV"
        kept = items[:MAX_CSV_ROWS]
        pb = (playbook_id or "").strip()[:48]
        if pb:
            for it in kept:
                it["playbook_id"] = pb

        def work() -> str:
            ids, new_count = self.store.add_candidates(
                kept, trade="", place="", campaign=campaign,
                lang=lang, locale=locale, country=country, origin="csv",
            )
            add_note = self._filter_note(self.store.last_add_stats)
            skip_note = f" ({skipped} ligne(s) vide(s) ou en doublon ignorée(s) dans le fichier)" if skipped else ""
            cut = f" (limité à {MAX_CSV_ROWS} sur {len(items)})" if len(items) > MAX_CSV_ROWS else ""
            if run_audit:
                audited, serious = self._audit_many(ids)
                tail = f"{audited} site(s) diagnostiqué(s), {serious} avec un défaut sérieux."
            else:
                ok_n, bad_n = self._verify_emails_many(ids)
                tail = f"E-mails vérifiés (MX) : {ok_n} valide(s), {bad_n} invalide(s)." if (ok_n or bad_n) else "Importé sans diagnostic."
            stopped = " Arrêté avant la fin." if self._cancel.is_set() else ""
            auto_note = self._maybe_enqueue_auto_qualify(campaign, new_count, playbook_id=pb) if run_audit else ""
            summary = f"CSV « {campaign} » : {len(kept)} ligne(s){cut}, {new_count} nouveau(x){add_note}{skip_note}. {tail}{stopped}{auto_note}"
            self.store.record_search(campaign, kind="csv", trade_id=pb, lang=lang, summary=summary)
            return summary

        return self._start(f"Import CSV · {campaign}", work, kind="csv")

    def _verify_emails_many(self, ids: list[str]) -> tuple[int, int]:
        todo = []
        for pid in ids:
            p = self.store.get(pid)
            if p and p.get("email"):
                todo.append(p)
        self.job.update(phase="mx", done=0, total=len(todo), current="Vérification DNS MX…")
        ok_n = 0
        bad_n = 0

        def one(p: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None]:
            if self._cancel.is_set():
                return p, None
            if self.store.is_suppressed(email=p["email"]):
                return p, {"status": "suppressed", "checked_at": ""}
            return p, deliverability.check_email_mx(p["email"])

        done = 0
        with cf.ThreadPoolExecutor(max_workers=WORKERS) as pool:
            for p, chk in pool.map(one, todo):
                done += 1
                self.job.update(done=done, current=p["name"])
                if chk is None:
                    continue
                self.store.save_email_check(p["id"], chk)
                if chk["status"] == "ok":
                    ok_n += 1
                elif chk["status"] in ("no_mx", "invalid", "disposable", "suppressed"):
                    bad_n += 1
        return ok_n, bad_n

    def start_verify_emails(self, ids: list[str] | None = None, limit: int = 1000) -> bool:
        clean_ids = [i for i in (ids or []) if re.fullmatch(r"[a-f0-9]{16}", i or "")]
        if not clean_ids:
            clean_ids = self.store.unchecked_email_ids(limit=limit)
        if not clean_ids:
            raise ValueError("Aucun e-mail en attente de vérification.")

        def work() -> str:
            ok_n, bad_n = self._verify_emails_many(clean_ids)
            stopped = " Arrêté avant la fin." if self._cancel.is_set() else ""
            return f"Vérification MX terminée ({len(clean_ids)} e-mail(s)) : {ok_n} valide(s), {bad_n} invalide(s) ou exclu(s).{stopped}"

        return self._start("Vérification des e-mails (MX)", work, kind="verify_emails", payload={"ids": clean_ids, "limit": limit})

    def verify_one_email(self, pid: str) -> dict[str, Any]:
        p = self.store.get(pid)
        if not p:
            raise KeyError(pid)
        if not p.get("email"):
            raise ValueError("Ce prospect n'a pas d'adresse e-mail.")
        chk = deliverability.check_email_mx(p["email"])
        self.store.save_email_check(pid, chk)
        updated = self.store.get(pid)
        return {"prospect": updated, "check": chk}

    def swap_website(self, pid: str, website: str) -> dict[str, Any]:
        url, _ = audit_mod.normalize_url(website)
        updated = self.store.swap_website(pid, url)
        if not updated:
            raise KeyError(pid)
        started = self.start_reaudit([pid])
        return {"prospect": updated, "audit_started": started}

    def start_agencies(self, departments: str, include_solo: bool = False) -> bool:
        """Agences web d'un ou plusieurs départements : registre, puis site, puis qualification."""
        return self.start_naf_registry("agences", "", departments, include_solo=include_solo)

    def _exec_agencies(self, departments: str, include_solo: bool = False) -> str:
        return self._exec_naf_registry("agences", "", departments, include_solo=include_solo)

    def _resolve_naf_spec(self, preset_id: str, naf_text: str) -> tuple[str, list[str], tuple[str, ...], str, bool]:
        pid = (preset_id or "").strip().lower()
        if pid and pid != "custom" and pid in agencies.NAF_PRESET_BY_ID:
            pr = agencies.NAF_PRESET_BY_ID[pid]
            return pr["label"], list(pr["codes"]), tuple(pr["hints"]), pr["playbook"], bool(pr["is_agency"])
        codes = agencies.parse_naf_codes(naf_text)
        label = agencies.NAF_LABELS.get(codes[0], f"NAF {', '.join(codes[:2])}") if len(codes) == 1 else f"NAF {', '.join(codes[:3])}"
        return label, codes, (), "general-pme", False

    def start_naf_registry(self, preset_id: str, naf_text: str, departments: str, include_solo: bool = False) -> bool:
        """Entreprises FR d'un ou plusieurs départements pour un preset ou des codes NAF libres."""
        codes_dept = agencies.parse_departments(departments)
        label, naf_codes, _, _, is_agency = self._resolve_naf_spec(preset_id, naf_text)
        kind = "agencies" if is_agency else "naf"
        return self._start(
            f"{label} · {', '.join(codes_dept)}",
            lambda: self._exec_naf_registry(preset_id, naf_text, departments, include_solo=include_solo),
            kind=kind,
            payload={"preset_id": preset_id, "naf_text": naf_text, "departments": ",".join(codes_dept), "include_solo": include_solo},
        )

    def _exec_naf_registry(self, preset_id: str, naf_text: str, departments: str, include_solo: bool = False) -> str:
        codes = agencies.parse_departments(departments)
        sector_label, naf_codes, hints, playbook_id, is_agency = self._resolve_naf_spec(preset_id, naf_text)
        campaign = f"{'Agences web' if is_agency else sector_label} · {agencies.departments_label(codes)}"
        # Déjà en base ou déjà cherchées sans succès : on passe, la recherche va donc plus loin à chaque passage.
        skip = {ref.split(":", 1)[1] for ref in self.store.known_refs("siren:") | self.store.seen_refs("siren:")}
        companies: list[dict[str, Any]] = []
        refused = 0
        for code in codes:
            if self._cancel.is_set():
                break
            self._progress(phase="search", current=f"Registre des entreprises : {agencies.DEPARTMENTS[code]} ({code})…")
            found, ref = agencies.registry_companies(
                code, include_solo=include_solo, skip=skip, limit=AGENCY_SCAN_PER_DEPARTMENT,
                should_stop=self._cancel.is_set, naf_codes=naf_codes, hints=hints,
            )
            companies += found
            refused += ref
            skip |= {c["siren"] for c in found}

        self._progress(phase="search", done=0, total=len(companies), current="Recherche du site de chaque entreprise…", force_db=True)
        pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
        no_site: list[str] = []

        def look(c: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None, bool]:
            if self._cancel.is_set():
                return c, None, False
            try:
                return c, agencies.find_site(c), True
            except Exception as e:  # un site piégé ne doit pas arrêter la recherche
                log.warning("Recherche du site de %s impossible : %s", c.get("name"), e)
                return c, None, False

        done = 0
        with cf.ThreadPoolExecutor(max_workers=AGENCY_SITE_WORKERS) as pool:
            for c, site, checked in pool.map(look, companies):
                done += 1
                self._progress(done=done, current=c["name"])
                if site:
                    pairs.append((c, site))
                elif checked:
                    no_site.append(f"siren:{c['siren']}")
        self.store.mark_seen(no_site, "no_site")

        ids: list[str] = []
        registry: dict[str, dict[str, Any]] = {}
        new_count = 0
        agg_stats = {"dup_email": 0, "suppressed": 0}
        origin = agencies.ORIGIN if is_agency else agencies.ORIGIN_NAF
        for c, site in pairs:
            cand = agencies.candidate(c, site, origin=origin, playbook_id=playbook_id)
            got, n = self.store.add_candidates(
                [cand], trade=sector_label, place=c["city"],
                campaign=campaign, lang="fr", locale="fr-FR", country="fr", origin=origin,
            )
            st_add = self.store.last_add_stats
            agg_stats["dup_email"] += st_add.get("dup_email", 0)
            agg_stats["suppressed"] += st_add.get("suppressed", 0)
            new_count += n
            for pid in got:
                ids.append(pid)
                registry[pid] = dict(c, matched_by=site["matched_by"])
        audited, ready = self._audit_many(ids, registry if is_agency else None)
        stopped = " Arrêté avant la fin." if self._cancel.is_set() else ""
        add_note = self._filter_note(agg_stats)
        qual_word = f"{ready} agence(s) web confirmée(s) avec un e-mail" if is_agency else f"{audited} site(s) diagnostiqué(s), {ready} avec un défaut sérieux"
        summary = (
            f"{sector_label} · {agencies.departments_label(codes)} : {len(companies)} entreprise(s) du registre examinée(s) "
            f"({refused} écartée(s) : opposées à la prospection ou entreprises individuelles). "
            f"Site trouvé pour {len(pairs)}, dont {new_count} nouvelle(s){add_note} ; {qual_word}."
            f"{stopped}{self._maybe_enqueue_auto_qualify(campaign, new_count, playbook_id=playbook_id)}"
        )
        self.store.record_search(
            campaign,
            kind="agencies" if is_agency else "naf",
            trade_id=(preset_id if preset_id and preset_id != "custom" else ",".join(naf_codes)),
            place=",".join(codes),
            include_no_site=include_solo,
            lang="fr",
            summary=summary,
        )
        return summary

    def start_places(
        self,
        query: str,
        *,
        include_no_site: bool = False,
        max_results: int = 60,
        playbook_id: str = "",
        language_code: str = "fr",
    ) -> bool:
        q = (query or "").strip()
        if len(q) < 2:
            raise ValueError("Indique une recherche Google Places (ex. « boutique hotel Porto »).")
        if not self.store.get_google_places_key():
            raise ValueError("Enregistre d'abord ta clé Google Places API (New) ci-dessous.")
        max_results = max(1, min(60, int(max_results or 60)))
        return self._start(
            f"Google Places · {q[:60]}",
            lambda: self._exec_places(q, include_no_site=include_no_site, max_results=max_results, playbook_id=playbook_id, language_code=language_code),
            kind="places",
            payload={"query": q, "include_no_site": include_no_site, "max_results": max_results, "playbook_id": playbook_id, "language_code": language_code},
        )

    def _exec_places(
        self,
        query: str,
        *,
        include_no_site: bool = False,
        max_results: int = 60,
        playbook_id: str = "",
        language_code: str = "fr",
    ) -> str:
        self._progress(phase="search", current=f"Recherche Google Places : {query}…", force_db=True)
        api_key = self.store.get_google_places_key()
        items = places.search_places(
            query, api_key, max_results=max_results, include_no_site=include_no_site,
            language_code=language_code, should_stop=self._cancel.is_set,
        )
        if playbook_id:
            for it in items:
                it["playbook_id"] = playbook_id
        campaign = f"Places · {query[:70]}"
        if not items:
            return f"Aucun établissement actif trouvé sur Google Places pour « {query} »."
        ids, new_count = self.store.add_candidates(
            items, trade=query[:60], place="", campaign=campaign, lang=language_code[:2] or "fr", origin=places.ORIGIN,
        )
        add_note = self._filter_note(self.store.last_add_stats)
        audited, serious = self._audit_many(ids)
        stopped = " Arrêté avant la fin." if self._cancel.is_set() else ""
        audit_note = (
            f"{audited} site(s) analysé(s), {serious} agence(s) web confirmée(s) avec un e-mail."
            if playbook_id == "agences-web"
            else f"{audited} site(s) diagnostiqué(s), {serious} avec un défaut sérieux."
        )
        summary = (
            f"Google Places « {query} » : {len(items)} établissement(s) actif(s), {new_count} nouveau(x){add_note}. "
            f"{audit_note}"
            f"{stopped}{self._maybe_enqueue_auto_qualify(campaign, new_count, playbook_id=playbook_id)}"
        )
        self.store.record_search(campaign, kind="places", trade_id=playbook_id, place=query, include_no_site=include_no_site, lang=language_code[:2] or "fr", summary=summary)
        return summary

    def start_reaudit(self, ids: list[str], campaign: str = "") -> bool:
        ids = [i for i in ids if re.fullmatch(r"[a-f0-9]{16}", i or "")]
        if not ids:
            ids = self.store.pending_ids()
        if not ids:
            raise ValueError("Rien à diagnostiquer.")

        def work() -> str:
            audited, serious = self._audit_many(ids)
            summary = f"{audited} site(s) diagnostiqué(s) à nouveau, {serious} avec un défaut sérieux."
            if campaign:
                self.store.record_search(campaign, kind="urls", summary=summary)
            return summary

        return self._start(campaign or "Nouveau diagnostic", work, kind="audit", payload={"ids": ids, "campaign": campaign})

    # ------------------------------------------------------------------ Crawl métier & Qualification IA en lot

    def _maybe_enqueue_auto_qualify(self, campaign: str, new_count: int, playbook_id: str = "") -> str:
        """Enfile une qualification IA pour `campaign` juste après une recherche si le réglage est activé."""
        if not campaign or new_count <= 0 or self._cancel.is_set() or self._stop_worker.is_set():
            return ""
        settings = self.store.get_settings()
        if settings.get("auto_qualify_after_search", "1") != "1":
            return ""
        pb_id = (playbook_id or "").strip()
        if pb_id and not self.store.get_playbook(pb_id):
            pb_id = ""
        min_score = max(0, min(10, int(settings.get("nightly_min_score") or 3)))
        if not self.store.qualify_candidate_ids(campaign=campaign, min_score=min_score, limit=1):
            return ""
        for j in self.store.list_jobs(limit=25):
            if j["status"] == "pending" and j["kind"] == "qualify_batch" and (j.get("payload") or {}).get("campaign") == campaign:
                return " Qualification IA déjà en file."
        self.enqueue_qualify(
            campaign=campaign,
            playbook_id=pb_id,
            limit=max(25, min(200, int(new_count))),
            min_score=min_score,
            allow_autostart=settings.get("nightly_autostart_ai", "1") == "1",
            force=False,
        )
        return " Qualification IA mise en file."

    def enqueue_qualify(
        self,
        *,
        ids: list[str] | None = None,
        campaign: str = "",
        playbook_id: str = "",
        limit: int = 25,
        min_score: int = 3,
        allow_autostart: bool = True,
        force: bool = False,
        crawl_only: bool = False,
    ) -> dict[str, Any]:
        clean_ids = [i for i in (ids or []) if re.fullmatch(r"[a-f0-9]{16}", i or "")]
        if playbook_id and not self.store.get_playbook(playbook_id):
            raise ValueError("Playbook introuvable.")
        limit = max(1, min(200, int(limit or 25)))
        min_score = max(0, min(10, int(min_score if min_score is not None else 3)))
        if clean_ids:
            label = f"Analyse IA ({len(clean_ids)} fiche)" if len(clean_ids) == 1 else f"Qualification IA ({len(clean_ids)} fiches)"
        else:
            scope = campaign or "toutes les campagnes"
            label = f"Crawl métier · {scope}" if crawl_only else f"Qualification IA ({limit} max) · {scope}"
        payload = {
            "ids": clean_ids,
            "campaign": (campaign or "").strip(),
            "playbook_id": (playbook_id or "").strip(),
            "limit": limit,
            "min_score": min_score,
            "allow_autostart": bool(allow_autostart),
            "force": bool(force),
            "crawl_only": bool(crawl_only),
        }
        return self._enqueue("crawl_batch" if crawl_only else "qualify_batch", label, payload)

    def _run_qualify_batch(self, payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        clean_ids = [i for i in (payload.get("ids") or []) if re.fullmatch(r"[a-f0-9]{16}", i or "")]
        campaign = str(payload.get("campaign") or "")
        playbook_id = str(payload.get("playbook_id") or "")
        limit = max(1, min(200, int(payload.get("limit") or 25)))
        min_score = max(0, min(10, int(payload.get("min_score") if payload.get("min_score") is not None else 3)))
        allow_autostart = bool(payload.get("allow_autostart", True))
        force = bool(payload.get("force", False))
        crawl_only = bool(payload.get("crawl_only", False))

        if clean_ids:
            target_ids = clean_ids
        else:
            target_ids = self.store.qualify_candidate_ids(campaign=campaign, min_score=min_score, limit=limit, force=force)

        stats: dict[str, Any] = {"selected": len(target_ids), "crawled": 0, "qualified": 0, "fit_yes": 0, "fit_maybe": 0, "fit_no": 0, "errors": 0}
        if not target_ids:
            return "Aucun prospect à qualifier avec ces critères.", stats

        pb_list = self.store.list_playbooks()
        pb_override = self.store.get_playbook(playbook_id) if playbook_id else None

        # Étape 1 : crawl multi-pages (0 GPU) pour ceux qui n'ont pas encore de signaux.
        to_crawl: list[dict[str, Any]] = []
        for pid in target_ids:
            p = self.store.get(pid)
            if not p or not p.get("website"):
                continue
            if p.get("kind") in ("no_site", "dead", "presence_only"):
                continue
            if force or not p.get("crawled_at"):
                to_crawl.append(p)

        if to_crawl:
            self._progress(phase="crawl", done=0, total=len(to_crawl), current="Crawl multi-pages (0 GPU)…", force_db=True)

            def _crawl_one(p: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any] | None]:
                if self._cancel.is_set():
                    return p, None, None
                hint = f"{p.get('trade') or ''} {p.get('campaign') or ''} {(pb_override or {}).get('id') or ''}"
                res = crawler.crawl_site(p["website"], max_pages=5, sector_hint=hint)
                chk = None
                discovered = ((res.get("contacts") or {}).get("emails") or [""])[0]
                if not p.get("email") and discovered and not self.store.is_suppressed(email=discovered):
                    chk = deliverability.check_email_mx(discovered)
                return p, res, chk

            done = 0
            with cf.ThreadPoolExecutor(max_workers=CRAWL_WORKERS) as pool:
                for p, res, chk in pool.map(_crawl_one, to_crawl):
                    done += 1
                    self._progress(done=done, current=p["name"])
                    if res is None:
                        continue
                    self.store.save_signals(p["id"], res, email_check=chk)
                    if not res.get("error"):
                        stats["crawled"] += 1

        if crawl_only or self._cancel.is_set():
            stopped = " Arrêté avant la fin." if self._cancel.is_set() else ""
            return f"Crawl métier terminé : {stats['crawled']}/{len(to_crawl)} site(s) analysé(s).{stopped}", stats

        # Étape 2 : qualification et rédaction JSON via l'agent local (GPU).
        targets = []
        for pid in target_ids:
            p = self.store.get(pid)
            if not p or p.get("suppressed") or p.get("email_status") == "suppressed":
                continue
            if not force and p.get("ai_status") == "done":
                continue
            targets.append(p)

        if not targets:
            return f"Aucun prospect restant à qualifier ({stats['crawled']} site(s) crawlés).", stats

        self._progress(phase="ai", done=0, total=len(targets), current="Connexion à l'agent local…", force_db=True)
        settings = self.store.get_settings()
        prices = {"site": settings["site_price"], "monthly": settings["monthly_price"]}
        profile = str((self.get_cfg() or {}).get("profile") or "")

        try:
            with qualifier.engine_session(self.analyzer, self.get_cfg, allow_autostart=allow_autostart) as (client, engine_label):
                for idx, p in enumerate(targets, 1):
                    if self._cancel.is_set():
                        break
                    self._progress(phase="ai", done=idx - 1, total=len(targets), current=p["name"], force_db=True)
                    pb = pb_override or playbooks.pick_playbook(p, pb_list)
                    lang, locale = messages.resolve_locale(p.get("lang") or "", p.get("locale") or "")
                    try:
                        ai_res = qualifier.qualify_prospect(client, p, pb, locale=locale, profile=profile, prices=prices)
                        j0_subj = ""
                        j0_body = ""
                        sig = self.store.signature_for(lang, locale).strip()
                        if ai_res.get("sequence"):
                            step0 = ai_res["sequence"][0]
                            j0_subj = step0.get("subject") or messages.subject_line(p, lang, locale)
                            j0_body = step0.get("body", "") + ("\n\n" + sig if sig else "")
                        self.store.save_ai_result(
                            p["id"], ai_res, playbook_id=pb["id"], engine=engine_label,
                            j0_subject=j0_subj, j0_body=j0_body, locale=locale, signature=sig,
                        )
                        stats["qualified"] += 1
                        fit = ai_res.get("fit")
                        if fit == "yes":
                            stats["fit_yes"] += 1
                        elif fit == "maybe":
                            stats["fit_maybe"] += 1
                        else:
                            stats["fit_no"] += 1
                    except LLMUnavailable:
                        raise
                    except Exception as e:
                        log.warning("Qualification IA en échec pour %s : %s", p.get("name"), e)
                        self.store.save_ai_error(p["id"], str(e))
                        stats["errors"] += 1
                    self._progress(done=idx, current=p["name"])
        except LLMUnavailable as e:
            stats["error"] = str(e)
            prefix = f"{stats['crawled']} site(s) crawlés et sauvegardés, " if stats["crawled"] else ""
            raise LLMUnavailable(f"{prefix}{e}") from e

        stopped = " Arrêté avant la fin." if self._cancel.is_set() else ""
        err_note = f", {stats['errors']} erreur(s)" if stats["errors"] else ""
        crawl_note = f" ({stats['crawled']} site(s) crawlés)" if stats["crawled"] else ""
        summary = (
            f"Qualification IA : {stats['qualified']}/{len(targets)} — "
            f"{stats['fit_yes']} cible(s), {stats['fit_maybe']} à voir, {stats['fit_no']} hors cible{err_note}{crawl_note}.{stopped}"
        )
        return summary, stats

    def run_nightly_batch(self) -> dict[str, Any]:
        """Passe nocturne synchrone appelée depuis `AppState.run_nightly_sync()` (`--nightly`)."""
        settings = self.store.get_settings()
        if settings.get("nightly_enabled", "1") != "1":
            return {"skipped": True, "reason": "disabled"}
        if not self._exec_lock.acquire(blocking=False):
            return {"skipped": True, "reason": "busy"}
        try:
            limit = max(1, min(200, int(settings.get("nightly_limit") or 25)))
            min_score = max(0, min(10, int(settings.get("nightly_min_score") or 3)))
            allow_autostart = settings.get("nightly_autostart_ai", "1") == "1"
            payload = {
                "limit": limit,
                "min_score": min_score,
                "allow_autostart": allow_autostart,
                "force": False,
            }
            # Si une tâche qualify_batch était en pause, on la reprend en priorité.
            paused = [j for j in self.store.list_jobs(limit=10) if j["status"] == "paused" and j["kind"] == "qualify_batch"]
            if paused:
                row = paused[-1]
                payload = dict(payload, **(row.get("payload") or {}))
                self.store.update_job(row["id"], status="running", error="")
            else:
                row = self.store.enqueue_job("qualify_batch", f"Routine nocturne IA ({limit} max)", payload)
                self.store.update_job(row["id"], status="running")

            jid = row["id"]
            self._cancel.clear()
            self._active_job_id = jid
            self._active_job_kind = "qualify_batch"
            try:
                summary, stats = self._run_qualify_batch(payload)
                self.store.update_job(jid, status="done", done=self.job["done"], total=self.job["total"], current="", summary=summary)
                self.job.update(running=False, phase="", current="", summary=summary, error="")
                log.info("Prospection nocturne : %s", summary)
                return dict(stats, summary=summary)
            except Exception as e:
                err = str(e)
                self.store.update_job(jid, status="failed", current="", error=err)
                self.job.update(running=False, phase="", current="", error=err)
                log.warning("Prospection nocturne en échec : %s", err)
                return {"error": err}
            finally:
                self._active_job_id = ""
                self._active_job_kind = ""
        finally:
            self._exec_lock.release()

    # ------------------------------------------------------------------ Historique des recherches

    def list_searches(self, *, scope: str = "") -> list[dict[str, Any]]:
        """Recherches enregistrées, de la plus récente à la plus ancienne, avec leurs compteurs."""
        # Les recherches faites avant l'ajout de l'historique n'ont pas de fiche : on la reconstitue depuis leur nom.
        rows = self.store.list_searches()
        known = {s["label"] for s in rows}
        by_label = {t["label"]: t["id"] for t in finder.TRADES}
        added = False
        for label in self.store.campaign_names():
            if not label or label in known:
                continue
            trade_label, sep, place = label.partition(" · ")
            if sep and trade_label in by_label:
                self.store.record_search(label, kind="place", trade_id=by_label[trade_label], place=place, count_run=False)
            else:
                self.store.record_search(label, kind="urls", count_run=False)
            added = True
        if added:
            return self.store.list_searches(scope=scope)
        return [r for r in rows if not scope or r.get("scope") == scope]

    def run_search(self, search_id: str) -> bool:
        """Relance une recherche enregistrée : nouveaux commerces ajoutés, anciens diagnostiqués à nouveau."""
        row = next((s for s in self.list_searches() if s["id"] == search_id), None)
        if not row:
            raise KeyError(search_id)
        if row["kind"] == "place" and row["trade_id"] and row["place"]:
            return self.start_search(row["trade_id"], row["place"], bool(row["include_no_site"]))
        if row["kind"] == "agencies" and row["place"]:
            return self.start_agencies(row["place"], bool(row["include_no_site"]))
        if row["kind"] == "naf" and row["place"]:
            tid = row["trade_id"] or ""
            is_preset = tid in agencies.NAF_PRESET_BY_ID
            return self.start_naf_registry(tid if is_preset else "custom", "" if is_preset else tid, row["place"], bool(row["include_no_site"]))
        if row["kind"] == "places" and row["place"]:
            return self.start_places(row["place"], include_no_site=bool(row["include_no_site"]), playbook_id=row["trade_id"] or "", language_code=row["lang"] or "fr")
        ids = self.store.ids_for_campaign(row["label"])
        if not ids:
            raise ValueError("Cette liste ne contient plus aucun prospect.")
        return self.start_reaudit(ids, campaign=row["label"])

    # ------------------------------------------------------------------ Messages

    def _ai_client(self) -> Any | None:
        """Client de l'agent local s'il tourne déjà (on ne le démarre pas pour un seul message)."""
        ai = (self.get_cfg() or {}).get("ai") or {}
        if not ai.get("enabled", True) or not ai.get("url"):
            return None
        from ..ai_engine import OpenAICompatClient

        client = OpenAICompatClient(ai.get("url", ""), ai.get("api_key", ""), ai.get("model", "local"), temperature=0.5)
        return client if client.available() else None

    def ai_available(self) -> bool:
        try:
            ai = (self.get_cfg() or {}).get("ai") or {}
            if not ai.get("enabled", True) or not ai.get("url"):
                return False
            if self.analyzer is not None and hasattr(self.analyzer, "_is_live_ready_cached"):
                return bool(self.analyzer._is_live_ready_cached(ai))
            return self._ai_client() is not None
        except Exception:
            return False

    def build_message(self, pid: str, lang: str = "", engine: str = "auto", locale: str = "") -> dict[str, Any]:
        """Rédige (ou régénère) le message d'un prospect. `engine` : auto | ai | template."""
        p = self.store.get(pid)
        if not p:
            raise KeyError(pid)
        existing_loc = p.get("locale") or ""
        if locale:
            lang, locale = messages.resolve_locale(lang, locale)
        elif lang and existing_loc and existing_loc.split("-", 1)[0] != lang:
            lang, locale = messages.resolve_locale(lang, "")
        else:
            lang, locale = messages.resolve_locale(lang or p.get("lang") or "", existing_loc)
        settings = self.store.get_settings()
        signature = self.store.signature_for(lang, locale)
        prices = {"site": settings["site_price"], "monthly": settings["monthly_price"]}
        text = ""
        used = "template"
        note = ""
        # Aux agences, le modèle fixe par défaut : l'agent local seulement sur demande.
        auto_ai = settings["use_ai"] == "1" and p.get("kind") not in messages.AGENCY_KINDS
        want_ai = engine == "ai" or (engine == "auto" and auto_ai)
        if want_ai:
            client = self._ai_client()
            if client is None:
                note = "Agent local éteint : message écrit à partir du modèle."
            else:
                try:
                    text = messages.ai_message(client, p, lang, signature, profile=str((self.get_cfg() or {}).get("profile") or ""), prices=prices, locale=locale)
                    used = "ai"
                except Exception as e:
                    log.warning("Rédaction par l'agent local impossible (%s) : repli sur le modèle", e)
                    note = "L'agent local n'a pas pu rédiger : message écrit à partir du modèle."
        if not text:
            text = messages.template_message(p, lang, signature, prices=prices, locale=locale)
            used = "template"
            if not text:
                note = ("Ce n'est pas une agence web : il n'y a pas de message à envoyer." if p.get("kind") == "not_agency"
                        else "Aucun défaut sérieux trouvé : ce site n'est pas une bonne cible, il n'y a pas de message à envoyer.")
        subj = messages.subject_line(p, lang, locale) if text else ""
        self.store.update(pid, {"message": text, "subject": subj, "lang": lang, "locale": locale, "message_engine": used if text else ""})
        return {"message": text, "engine": used if text else "", "lang": lang, "locale": locale, "note": note, "subject": subj}

    # ------------------------------------------------------------------ Séquences, envoi SMTP/IMAP & veille

    def _next_slot_for(self, pid: str, delta_days: int) -> str:
        p = self.store.get(pid) or {}
        cfg = self.store.get_mail_config()
        after = datetime.now(timezone.utc) + timedelta(days=max(0, int(delta_days)))
        slot = mailer.next_business_slot(
            p.get("country") or "", p.get("locale") or "", after,
            hour_start=cfg["mail_hour_start"], hour_end=cfg["mail_hour_end"],
            weekdays_only=cfg["mail_weekdays_only"],
        )
        return slot.strftime("%Y-%m-%dT%H:%M:%SZ")

    def _build_mime_for_row(self, row: dict[str, Any], mail_cfg: dict[str, Any]) -> Any:
        from_email = str(mail_cfg.get("mail_from_email") or mail_cfg.get("mail_username") or "")
        from_name = str(mail_cfg.get("mail_from_name") or "")
        in_reply = self.store.previous_message_id(row["prospect_id"], int(row["step"])) if int(row["step"]) > 1 else ""
        return mailer.build_email_message(
            from_name=from_name, from_email=from_email,
            to_email=row["to_email"], subject=row["subject"], body=row["body"],
            in_reply_to=in_reply,
        )

    def _check_send_safety(self, row: dict[str, Any], prospect: dict[str, Any]) -> str:
        """Retourne une raison d'annulation si l'envoi ne doit pas partir, sinon ''."""
        en = deliverability.normalize_email(row.get("to_email") or prospect.get("email") or "")
        if not en:
            return "Adresse e-mail invalide"
        if prospect.get("email_status") in ("no_mx", "invalid", "disposable", "suppressed"):
            return f"E-mail bloqué ({prospect['email_status']})"
        sup = self.store.is_suppressed(email=en, domain=prospect.get("host_key") or "")
        if sup:
            return f"Liste d'exclusion ({sup['reason']})"
        if self.store.already_sent_to_email(en, exclude_pid=prospect["id"]):
            return "Déjà envoyé à cette adresse sur une autre fiche"
        st = prospect.get("status") or ""
        if st in ("dropped", "replied", "client"):
            return f"Prospect déjà en statut « {st} »"
        return ""

    def _deliver_row_smtp(self, row: dict[str, Any], mail_cfg: dict[str, Any]) -> tuple[bool, str]:
        p = self.store.get(row["prospect_id"])
        if not p:
            self.store.mark_step_failed(row["id"], "Prospect introuvable")
            return False, "Prospect introuvable"
        block = self._check_send_safety(row, p)
        if block:
            self.store.cancel_sequence(p["id"], reason="cancelled", detail=f"Envoi bloqué avant départ : {block}")
            return False, block
        msg = self._build_mime_for_row(row, mail_cfg)
        ok, msgid, err = mailer.send_smtp(mail_cfg, msg)
        if not ok:
            self.store.mark_step_failed(row["id"], err)
            return False, err
        self.store.mark_step_sent(row["id"], message_id=msgid, channel="smtp", next_scheduled_at_fn=self._next_slot_for)
        return True, msgid

    def approve_prospect_sequence(self, pid: str, steps: list[dict[str, Any]], *, to_email: str = "") -> list[dict[str, Any]]:
        first_slot = self._next_slot_for(pid, 0)
        return self.store.approve_sequence(pid, steps, first_scheduled_at=first_slot, to_email_override=to_email)

    def send_now_message(self, msg_id: str) -> dict[str, Any]:
        row = self.store.get_outreach_message(msg_id)
        if not row:
            raise KeyError(msg_id)
        if row["status"] == "sent":
            raise ValueError("Ce message a déjà été envoyé.")
        mail_cfg = self.store.get_mail_config()
        if not (mail_cfg["mail_smtp_host"] and mail_cfg["mail_username"] and mail_cfg["mail_password"]):
            raise ValueError("Configure d'abord SMTP (hôte, identifiant, mot de passe) dans « Envoi, SMTP/IMAP & séquences ».")
        with self._outreach_lock:
            ok, info = self._deliver_row_smtp(row, mail_cfg)
        if not ok:
            raise ValueError(info)
        return {"sent": True, "message_id": info, "sequence": self.store.get_sequence(row["prospect_id"]), "outreach": self.store.outreach_summary()}

    def save_draft_imap_message(self, msg_id: str) -> dict[str, Any]:
        row = self.store.get_outreach_message(msg_id)
        if not row:
            raise KeyError(msg_id)
        p = self.store.get(row["prospect_id"])
        if not p:
            raise KeyError(row["prospect_id"])
        block = self._check_send_safety(row, p)
        if block:
            raise ValueError(block)
        mail_cfg = self.store.get_mail_config()
        if not (mail_cfg["mail_imap_host"] and mail_cfg["mail_username"] and mail_cfg["mail_password"]):
            raise ValueError("Configure d'abord IMAP (hôte, identifiant, mot de passe) dans « Envoi, SMTP/IMAP & séquences ».")
        msg = self._build_mime_for_row(row, mail_cfg)
        ok, msgid, err = mailer.save_imap_draft(mail_cfg, msg)
        if not ok:
            raise ValueError(err)
        self.store.mark_step_imap_draft(msg_id, message_id=msgid)
        return {"saved": True, "sequence": self.store.get_sequence(row["prospect_id"]), "outreach": self.store.outreach_summary()}

    def mark_message_sent_manual(self, msg_id: str) -> dict[str, Any]:
        row = self.store.get_outreach_message(msg_id)
        if not row:
            raise KeyError(msg_id)
        self.store.mark_step_sent(msg_id, message_id=row.get("message_id") or "", channel="manual", next_scheduled_at_fn=self._next_slot_for)
        return {"ok": True, "sequence": self.store.get_sequence(row["prospect_id"]), "outreach": self.store.outreach_summary()}

    def check_imap_inbound(self, *, since_days: int = 14) -> dict[str, Any]:
        mail_cfg = self.store.get_mail_config()
        if not (mail_cfg["mail_imap_host"] and mail_cfg["mail_username"] and mail_cfg["mail_password"]):
            return {"skipped": True, "reason": "not_configured", "replied": 0, "bounced": 0, "opt_out": 0}
        by_email, by_msgid = self.store.contacted_lookup()
        events = mailer.scan_imap_replies(mail_cfg, set(by_email), set(by_msgid), since_days=since_days)
        counts = {"replied": 0, "bounced": 0, "opt_out": 0, "scanned": len(events)}
        for ev in events:
            pid = by_msgid.get(ev.get("matched_msgid") or "") or by_email.get(ev.get("email") or "")
            if not pid:
                continue
            if self.store.record_inbound_outcome(pid, ev["kind"], ev.get("detail") or "", email_addr=ev.get("email") or ""):
                counts[ev["kind"]] = counts.get(ev["kind"], 0) + 1
        self.store.set_settings({"mail_imap_last_check": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
        return counts

    def tick_outreach(self, *, force_imap: bool = False, now_utc: datetime | None = None) -> dict[str, Any]:
        """Passe périodique : (1) veille IMAP toutes les 10 min, (2) envoi SMTP d'au plus 1 e-mail étalé."""
        if not self._outreach_lock.acquire(blocking=False):
            return {"skipped": True, "reason": "busy"}
        try:
            now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
            now_s = now.strftime("%Y-%m-%dT%H:%M:%SZ")
            cfg = self.store.get_mail_config()
            res: dict[str, Any] = {"imap": None, "sent": False, "skipped_reason": ""}

            # 1. Veille IMAP (toutes les 10 min ou forcée)
            if cfg["mail_imap_host"] and cfg["mail_username"] and cfg["mail_password"]:
                last_imap = cfg.get("mail_imap_last_check") or ""
                due_imap = force_imap or not last_imap
                if not due_imap:
                    try:
                        prev = datetime.strptime(last_imap, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                        due_imap = (now - prev).total_seconds() >= 600
                    except ValueError:
                        due_imap = True
                if due_imap:
                    try:
                        res["imap"] = self.check_imap_inbound()
                    except Exception as e:
                        log.warning("Veille IMAP Prospection en échec : %s", e)
                        res["imap"] = {"error": str(e)}

            # 2. Envoi SMTP étalé (opt-in explicite `mail_enabled`)
            if not cfg["mail_enabled"]:
                res["skipped_reason"] = "disabled"
                return res
            if not (cfg["mail_smtp_host"] and cfg["mail_username"] and cfg["mail_password"]):
                res["skipped_reason"] = "not_configured"
                return res
            if self.store.sent_today_count() >= cfg["mail_daily_limit"]:
                res["skipped_reason"] = "daily_limit"
                return res
            next_at = cfg.get("mail_next_send_at") or ""
            if next_at and next_at > now_s:
                res["skipped_reason"] = "pacing"
                return res

            due = self.store.due_outreach_messages(now_s, limit=25)
            for row in due:
                if not mailer.is_business_hours(
                    row.get("country") or "", row.get("locale") or "", now,
                    hour_start=cfg["mail_hour_start"], hour_end=cfg["mail_hour_end"],
                    weekdays_only=cfg["mail_weekdays_only"],
                ):
                    continue
                ok, info = self._deliver_row_smtp(row, cfg)
                if ok:
                    lo = min(cfg["mail_min_gap_min"], cfg["mail_max_gap_min"])
                    hi = max(cfg["mail_min_gap_min"], cfg["mail_max_gap_min"])
                    gap = random.randint(lo, hi)
                    nxt = (now + timedelta(minutes=gap)).strftime("%Y-%m-%dT%H:%M:%SZ")
                    self.store.set_settings({"mail_next_send_at": nxt})
                    res.update(sent=True, message_id=info, to=row["to_email"], next_send_at=nxt)
                    log.info("Prospection SMTP envoyé à %s (étape %s, prochain créneau %s)", row["to_email"], row["step"], nxt)
                    return res
            res["skipped_reason"] = "none_due"
            return res
        finally:
            self._outreach_lock.release()

    # ------------------------------------------------------------------ Routes HTTP

    def handle(self, method: str, path: str, query: dict[str, list[str]], body: dict[str, Any]) -> tuple[int, Any]:
        """Répond à une requête `/api/prospection/...`. Retourne (code HTTP, contenu JSON)."""
        sub = path[len("/api/prospection"):].strip("/")

        def q(name: str, default: str = "") -> str:
            return (query.get(name) or [default])[0]

        try:
            if method == "GET":
                if sub == "meta":
                    ai_cfg = (self.get_cfg() or {}).get("ai") or {}
                    return 200, {
                        "trades": [{"id": t["id"], "label": t["label"]} for t in finder.TRADES],
                        "statuses": [{"id": s, "label": STATUS_LABELS[s]} for s in STATUSES],
                        "kinds": KIND_LABELS,
                        "langs": list(messages.LANGS),
                        "locales": list(messages.LOCALE_OPTIONS),
                        "playbooks": self.store.list_playbooks(),
                        "naf_presets": [
                            {"id": p["id"], "label": p["label"], "codes": p["codes"], "playbook": p["playbook"], "is_agency": bool(p["is_agency"])}
                            for p in agencies.NAF_PRESETS
                        ],
                        "signal_meta": playbooks.SIGNAL_META,
                        "suppression_reasons": list(SUPPRESSION_REASONS),
                        "settings": self.store.get_settings(),
                        "outreach": self.store.outreach_summary(),
                        "ai_available": self.ai_available(),
                        "ai_autostart": bool(ai_cfg.get("auto_start_engine")),
                    }
                if sub == "status":
                    jc = self.store.job_counts()
                    scope = q("scope") if q("scope") in ("sites", "agencies") else ""
                    inc_na = q("include_not_agency", "1") != "0"
                    return 200, {
                        "job": self.job,
                        "counts": self.store.counts(scope=scope, include_not_agency=inc_na),
                        "outreach": self.store.outreach_summary(),
                        "queue": {"pending": jc.get("pending", 0), "paused": jc.get("paused", 0), "running": jc.get("running", 0)},
                        "jobs": self.store.list_jobs(limit=12),
                    }
                if sub == "validation-queue":
                    scope = q("scope") if q("scope") in ("sites", "agencies") else ""
                    items = self.store.validation_queue(limit=int(q("limit", "60") or 60), scope=scope)
                    # Garantit que chaque fiche a bien ses brouillons prêts (avec signature) sans écrire inutilement.
                    for it in items:
                        if not it.get("sequence_rows"):
                            sig = self.store.signature_for(it.get("lang") or "fr", it.get("locale") or "")
                            it["sequence_rows"] = self.store.ensure_sequence_drafts(it["id"], signature=sig)
                    return 200, {"items": items, "outreach": self.store.outreach_summary()}
                m = re.fullmatch(r"prospects/([a-f0-9]{16})/sequence", sub)
                if m:
                    p = self.store.get(m.group(1))
                    if not p:
                        return 404, {"error": "Prospect introuvable"}
                    sig = self.store.signature_for(p.get("lang") or "fr", p.get("locale") or "")
                    rows = self.store.ensure_sequence_drafts(p["id"], signature=sig)
                    return 200, {"messages": rows, "events": self.store.get_events(p["id"])}
                if sub == "playbooks":
                    return 200, {"playbooks": self.store.list_playbooks()}
                if sub == "jobs":
                    return 200, {"jobs": self.store.list_jobs(limit=25)}
                if sub == "suppressions":
                    return 200, {"suppressions": self.store.list_suppressions()}
                if sub == "searches":
                    labels = {t["id"]: t["label"] for t in finder.TRADES}
                    scope = q("scope") if q("scope") in ("sites", "agencies") else ""
                    rows = self.list_searches(scope=scope)
                    for row in rows:
                        row["trade_label"] = labels.get(row["trade_id"], "")
                    return 200, {"searches": rows}
                if sub == "prospects":
                    scope = q("scope") if q("scope") in ("sites", "agencies") else ""
                    inc_na = q("include_not_agency", "1") != "0"
                    rows = self.store.list(
                        status=q("status"), campaign=q("campaign"), min_score=int(q("min", "0") or 0),
                        search=q("q").strip(), kind=q("kind"), email_filter=q("email"),
                        ai_filter=q("ai"), playbook=q("playbook"),
                        scope=scope, include_not_agency=inc_na,
                    )
                    return 200, {"prospects": rows, "total": len(rows)}
                m = re.fullmatch(r"prospects/([a-f0-9]{16})", sub)
                if m:
                    p = self.store.get(m.group(1))
                    if not p:
                        return 404, {"error": "Prospect introuvable"}
                    if not p["message"] and p["kind"] != "pending":
                        # Premier affichage : le modèle fixe, instantané. L'agent local est appelé à la demande.
                        built = self.build_message(p["id"], engine="template")
                        p["message"], p["message_engine"] = built["message"], built["engine"]
                        p["locale"] = built["locale"]
                        p["subject"] = built["subject"]
                        p["message_note"] = built["note"]
                    if not p.get("subject") and p["message"]:
                        p["subject"] = messages.subject_line(p, p.get("lang") or "fr", p.get("locale") or "")
                    if not p.get("sequence_rows") and ((p.get("ai") or {}).get("sequence") or p.get("message")):
                        sig = self.store.signature_for(p.get("lang") or "fr", p.get("locale") or "")
                        p["sequence_rows"] = self.store.ensure_sequence_drafts(p["id"], fallback_subject=p.get("subject") or "", fallback_body=p.get("message") or "", signature=sig)
                    return 200, {"prospect": p}

            if method == "POST":
                if sub == "search":
                    started = self.start_search(str(body.get("trade") or ""), str(body.get("place") or ""), bool(body.get("include_no_site")))
                    return (200, {"started": True}) if started else (409, {"error": "Une recherche est déjà en cours."})
                if sub == "agencies":
                    started = self.start_agencies(str(body.get("departments") or ""), bool(body.get("include_solo")))
                    return (200, {"started": True}) if started else (409, {"error": "Une recherche est déjà en cours."})
                if sub == "naf":
                    started = self.start_naf_registry(
                        str(body.get("preset_id") or "agences"),
                        str(body.get("naf_text") or ""),
                        str(body.get("departments") or ""),
                        include_solo=bool(body.get("include_solo")),
                    )
                    return 200, {"started": True}
                if sub == "places":
                    started = self.start_places(
                        str(body.get("query") or ""),
                        include_no_site=bool(body.get("include_no_site")),
                        max_results=int(body.get("max_results") or 60),
                        playbook_id=str(body.get("playbook_id") or ""),
                        language_code=str(body.get("language_code") or "fr"),
                    )
                    return 200, {"started": True}
                if sub == "urls":
                    started = self.start_urls(
                        str(body.get("text") or ""), str(body.get("lang") or "fr"), str(body.get("label") or ""),
                        locale=str(body.get("locale") or ""), country=str(body.get("country") or ""),
                        playbook_id=str(body.get("playbook_id") or ""),
                    )
                    return (200, {"started": True}) if started else (409, {"error": "Une recherche est déjà en cours."})
                if sub == "csv":
                    started = self.start_csv(
                        str(body.get("text") or ""),
                        lang=str(body.get("lang") or "fr"),
                        locale=str(body.get("locale") or ""),
                        country=str(body.get("country") or ""),
                        label=str(body.get("label") or ""),
                        run_audit=bool(body.get("audit", True)),
                        playbook_id=str(body.get("playbook_id") or ""),
                    )
                    return (200, {"started": True}) if started else (409, {"error": "Une recherche est déjà en cours."})
                if sub == "verify-emails":
                    started = self.start_verify_emails(body.get("ids"), int(body.get("limit") or 1000))
                    return (200, {"started": True}) if started else (409, {"error": "Une tâche est déjà en cours."})
                if sub == "suppressions":
                    item = self.store.add_suppression(
                        str(body.get("value") or ""), str(body.get("reason") or "manual"),
                        drop_existing=bool(body.get("drop_existing", True)),
                    )
                    return 200, {"item": item, "suppressions": self.store.list_suppressions()}
                if sub == "suppressions/delete":
                    ok = self.store.remove_suppression(str(body.get("value") or ""))
                    return 200, {"deleted": ok, "suppressions": self.store.list_suppressions()}
                if sub == "outreach/test-mail":
                    return 200, mailer.test_connection(self.store.get_mail_config())
                if sub == "outreach/check-imap":
                    res = self.check_imap_inbound(since_days=int(body.get("since_days") or 14))
                    return 200, {"result": res, "outreach": self.store.outreach_summary()}
                if sub == "outreach/tick":
                    return 200, {"result": self.tick_outreach(force_imap=bool(body.get("force_imap"))), "outreach": self.store.outreach_summary()}
                m = re.fullmatch(r"outreach/([a-f0-9]{16})/(send-now|draft-imap|mark-sent)", sub)
                if m:
                    mid, act = m.group(1), m.group(2)
                    if act == "send-now":
                        return 200, self.send_now_message(mid)
                    if act == "draft-imap":
                        return 200, self.save_draft_imap_message(mid)
                    return 200, self.mark_message_sent_manual(mid)
                m = re.fullmatch(r"prospects/([a-f0-9]{16})/draft-imap", sub)
                if m:
                    pid = m.group(1)
                    p = self.store.get(pid)
                    if not p:
                        return 404, {"error": "Prospect introuvable"}
                    subj = str(body.get("subject") or p.get("subject") or "").strip()
                    txt = str(body.get("body") or p.get("message") or "").strip()
                    if not txt:
                        raise ValueError("Message vide.")
                    to_addr = str(body.get("to_email") or p.get("email") or "")
                    with self.store._lock, self.store._connect() as conn:
                        self.store._sync_sequence_drafts_conn(conn, pid, [{"step": 1, "day": 0, "subject": subj, "body": txt}], deliverability.normalize_email(to_addr) or to_addr, signature="")
                    rows = self.store.get_sequence(pid)
                    if not rows:
                        raise ValueError("Impossible de préparer le brouillon.")
                    return 200, self.save_draft_imap_message(rows[0]["id"])
                m = re.fullmatch(r"prospects/([a-f0-9]{16})/sequence/(approve|cancel)", sub)
                if m:
                    pid, act = m.group(1), m.group(2)
                    if act == "approve":
                        rows = self.approve_prospect_sequence(pid, list(body.get("steps") or []), to_email=str(body.get("to_email") or ""))
                        return 200, {"messages": rows, "outreach": self.store.outreach_summary()}
                    n = self.store.cancel_sequence(pid)
                    return 200, {"cancelled": n, "messages": self.store.get_sequence(pid), "outreach": self.store.outreach_summary()}
                if sub == "qualify":
                    row = self.enqueue_qualify(
                        ids=body.get("ids"),
                        campaign=str(body.get("campaign") or ""),
                        playbook_id=str(body.get("playbook_id") or ""),
                        limit=int(body.get("limit") or 25),
                        min_score=int(body.get("min_score") if body.get("min_score") is not None else 3),
                        allow_autostart=bool(body.get("allow_autostart", True)),
                        force=bool(body.get("force", False)),
                        crawl_only=bool(body.get("crawl_only", False)),
                    )
                    return 200, {"started": True, "job": row}
                if sub == "playbooks":
                    pb = self.store.save_playbook(body)
                    return 200, {"playbook": pb, "playbooks": self.store.list_playbooks()}
                m = re.fullmatch(r"playbooks/([a-z0-9-]+)/reset", sub)
                if m:
                    pb = self.store.reset_playbook(m.group(1))
                    return 200, {"playbook": pb, "playbooks": self.store.list_playbooks()}
                m = re.fullmatch(r"jobs/([a-f0-9]{16})/(resume|cancel)", sub)
                if m and m.group(2) == "resume":
                    ok = self.resume_job(m.group(1))
                    return (200, {"resumed": True}) if ok else (400, {"error": "Cette tâche ne peut pas être reprise."})
                if m:
                    return 200, {"status": self.cancel_job(m.group(1))}
                if sub == "audit":
                    started = self.start_reaudit([str(i) for i in (body.get("ids") or [])])
                    return (200, {"started": True}) if started else (409, {"error": "Une recherche est déjà en cours."})
                if sub == "cancel":
                    self.cancel_current()
                    return 200, {"ok": True}
                if sub == "settings":
                    return 200, {"settings": self.store.set_settings(body)}
                m = re.fullmatch(r"searches/([a-f0-9]{16})/(run|delete)", sub)
                if m and m.group(2) == "run":
                    started = self.run_search(m.group(1))
                    return (200, {"started": True}) if started else (409, {"error": "Une recherche est déjà en cours."})
                if m:
                    if self.job["running"]:
                        return 409, {"error": "Attends la fin de la recherche en cours."}
                    result = self.store.delete_search(m.group(1), everything=bool(body.get("all")))
                    return (200, result) if result is not None else (404, {"error": "Recherche introuvable"})
                if sub == "campaigns/delete":
                    removed = self.store.delete_campaign(str(body.get("campaign") or ""), only_untouched=not body.get("all"))
                    return 200, {"removed": removed}
                m = re.fullmatch(r"prospects/([a-f0-9]{16})/message", sub)
                if m:
                    return 200, self.build_message(m.group(1), str(body.get("lang") or ""), str(body.get("engine") or "auto"), locale=str(body.get("locale") or ""))
                m = re.fullmatch(r"prospects/([a-f0-9]{16})/verify-email", sub)
                if m:
                    return 200, self.verify_one_email(m.group(1))
                m = re.fullmatch(r"prospects/([a-f0-9]{16})/swap-website", sub)
                if m:
                    return 200, self.swap_website(m.group(1), str(body.get("website") or ""))
                m = re.fullmatch(r"prospects/([a-f0-9]{16})/qualify", sub)
                if m:
                    if not self.store.get(m.group(1)):
                        return 404, {"error": "Prospect introuvable"}
                    row = self.enqueue_qualify(
                        ids=[m.group(1)],
                        playbook_id=str(body.get("playbook_id") or ""),
                        allow_autostart=bool(body.get("allow_autostart", True)),
                        force=True,
                        crawl_only=bool(body.get("crawl_only", False)),
                    )
                    return 200, {"started": True, "job": row}
                m = re.fullmatch(r"prospects/([a-f0-9]{16})", sub)
                if m:
                    p = self.store.update(m.group(1), body)
                    if p and not p.get("subject") and p["message"]:
                        p["subject"] = messages.subject_line(p, p.get("lang") or "fr", p.get("locale") or "")
                    return (200, {"prospect": p}) if p else (404, {"error": "Prospect introuvable"})

            if method == "DELETE":
                m = re.fullmatch(r"prospects/([a-f0-9]{16})", sub)
                if m:
                    ok = self.store.delete(m.group(1))
                    return (200, {"deleted": True}) if ok else (404, {"error": "Prospect introuvable"})
                m = re.fullmatch(r"playbooks/([a-z0-9-]+)", sub)
                if m:
                    ok = self.store.delete_playbook(m.group(1))
                    return (200, {"deleted": True, "playbooks": self.store.list_playbooks()}) if ok else (404, {"error": "Playbook introuvable"})
        except KeyError:
            return 404, {"error": "Introuvable"}
        except ValueError as e:
            return 400, {"error": str(e)}

        return 404, {"error": "Endpoint introuvable"}
