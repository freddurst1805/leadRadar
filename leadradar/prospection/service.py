"""Service Prospection : enchaîne recherche, diagnostic et rédaction, et expose ses routes HTTP.

Le serveur de LeadRadar ne connaît de cet outil qu'une méthode : `handle(method, path, query, body)`.
"""
from __future__ import annotations

import concurrent.futures as cf
import logging
import os
import re
import threading
from pathlib import Path
from typing import Any, Callable

from . import audit as audit_mod
from . import agencies, atout_france, cadastur, finder, messages
from .store import STATUSES, ProspectStore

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
WORKERS = 8
AGENCY_SCAN_PER_DEPARTMENT = 250  # entreprises du registre examinées par département et par passage
AGENCY_SITE_WORKERS = 16  # la recherche des sites attend surtout le DNS


def _default_db_path() -> Path:
    override = os.environ.get("LEADRADAR_PROSPECTION_DB")
    if override:
        return Path(override)
    from ..config import DATA_DIR

    return DATA_DIR / "prospection.db"


class ProspectionService:
    def __init__(self, get_cfg: Callable[[], dict[str, Any]] | None = None, db_path: Path | None = None):
        self.store = ProspectStore(db_path or _default_db_path())
        self.data_dir = self.store.db_path.parent  # les registres téléchargés vivent à côté de la base
        self.get_cfg = get_cfg or (lambda: {})
        self._job_lock = threading.Lock()
        self._cancel = threading.Event()
        self.job: dict[str, Any] = {"running": False, "phase": "", "label": "", "done": 0, "total": 0, "current": "", "error": "", "summary": ""}

    # ------------------------------------------------------------------ Tâches de fond

    def _start(self, label: str, work: Callable[[], str]) -> bool:
        if not self._job_lock.acquire(blocking=False):
            return False
        self._cancel.clear()
        self.job = {"running": True, "phase": "search", "label": label, "done": 0, "total": 0, "current": "", "error": "", "summary": ""}

        def runner() -> None:
            try:
                self.job["summary"] = work()
            except (finder.FinderError, cadastur.CadasturError, atout_france.AtoutFranceError, agencies.AgencyError) as e:
                self.job["error"] = str(e)
            except Exception as e:  # une tâche de fond ne doit jamais faire tomber le serveur
                log.exception("Tâche Prospection en échec : %s", e)
                self.job["error"] = f"Erreur inattendue : {type(e).__name__}: {str(e)[:160]}"
            finally:
                self.job.update(running=False, phase="", current="")
                self._job_lock.release()

        threading.Thread(target=runner, name="prospection-job", daemon=True).start()
        return True

    def _audit_many(self, ids: list[str], registry: dict[str, dict[str, Any]] | None = None) -> tuple[int, int]:
        """Diagnostique les prospects donnés. Retourne (diagnostiqués, avec défaut sérieux).

        Les agences web (registre des entreprises) ne sont pas diagnostiquées mais qualifiées : est-ce bien une
        agence web, que fait-elle, quel e-mail. Le second nombre compte alors les agences confirmées avec un e-mail.
        """
        todo = []
        for pid in ids:
            p = self.store.get(pid)
            if not p:
                continue
            if not p["website"]:
                self.store.set_no_site_score(pid)
                continue
            todo.append(p)
        self.job.update(phase="audit", done=0, total=len(todo))
        serious = 0
        done = 0

        def one(p: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None]:
            if self._cancel.is_set():
                return p, None
            if p.get("origin") == agencies.ORIGIN:
                known = (registry or {}).get(p["id"]) or (p.get("audit") or {}).get("agency") or {}
                return p, agencies.qualify(p["website"], known)
            return p, audit_mod.audit_site(p["website"])

        with cf.ThreadPoolExecutor(max_workers=WORKERS) as pool:
            for p, result in pool.map(one, todo):
                done += 1
                self.job.update(done=done, current=p["name"])
                if result is None:
                    continue
                self.store.save_audit(p["id"], result)
                if p.get("origin") == agencies.ORIGIN:
                    site_name = (result.get("agency") or {}).get("site_name") or ""
                    if site_name and site_name != p["name"] and p["status"] == "new":
                        self.store.update(p["id"], {"name": site_name})  # le nom tel que l'agence l'écrit
                    if result.get("kind") == "agency" and (result.get("contacts") or {}).get("emails"):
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

        def work() -> str:
            self.job["current"] = "Localisation de la ville…"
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
                kept, trade=trade["label"], place=place["name"], campaign=campaign, lang=place["lang"], origin="osm"
            )
            if not kept:
                extra = f" ({len(without)} fiche(s) sans site connu : coche la case pour les inclure)" if without else ""
                return f"Aucun commerce avec un site trouvé pour « {trade['label']} » à {place['display_name']}{extra}.{registry_note}"
            audited, serious = self._audit_many(ids)
            source = f", dont {sum(1 for b in kept if b.get('origin') in ('cadastur', 'atout-france'))} du registre {registry_name}" if registry else ""
            cut = f" (limité à {MAX_PER_RUN} par recherche sur {len(wanted)})" if len(wanted) > MAX_PER_RUN else ""
            stopped = " Arrêté avant la fin." if self._cancel.is_set() else ""
            left_out = f" {len(without)} autre(s) sans site déclaré, non inclus (coche la case pour les ajouter)." if without and not include_no_site else ""
            summary = (
                f"{place['display_name']} : {len(kept)} commerce(s){source}{cut}, {new_count} nouveau(x). "
                f"{audited} site(s) diagnostiqué(s), {serious} avec un défaut sérieux.{left_out}{stopped}{registry_note}"
            )
            self.store.record_search(
                campaign, kind="place", trade_id=trade_id, place=place_text.strip(),
                include_no_site=include_no_site, lang=place["lang"], summary=summary,
            )
            return summary

        return self._start(f"{trade['label']} · {place_text.strip()}", work)

    def start_urls(self, text: str, lang: str = "fr", label: str = "") -> bool:
        items = finder.parse_pasted(text)
        if not items:
            raise ValueError("Aucune adresse de site reconnue. Colle une adresse par ligne.")
        lang = lang if lang in messages.LANGS else "fr"
        campaign = (label or "").strip()[:80] or "Liste collée"

        def work() -> str:
            ids, new_count = self.store.add_candidates(
                items[:MAX_PER_RUN], trade="", place="", campaign=campaign, lang=lang, origin="manual"
            )
            audited, serious = self._audit_many(ids)
            stopped = " Arrêté avant la fin." if self._cancel.is_set() else ""
            summary = f"{len(items[:MAX_PER_RUN])} adresse(s), dont {new_count} nouvelle(s). {audited} site(s) diagnostiqué(s), {serious} avec un défaut sérieux.{stopped}"
            self.store.record_search(campaign, kind="urls", lang=lang, summary=summary)
            return summary

        return self._start(campaign, work)

    def start_agencies(self, departments: str, include_solo: bool = False) -> bool:
        """Agences web d'un ou plusieurs départements : registre, puis site, puis qualification."""
        codes = agencies.parse_departments(departments)
        campaign = f"Agences web · {agencies.departments_label(codes)}"

        def work() -> str:
            # Déjà en base ou déjà cherchées sans succès : on passe, la recherche va donc plus loin à chaque passage.
            skip = {ref.split(":", 1)[1] for ref in self.store.known_refs("siren:") | self.store.seen_refs("siren:")}
            companies: list[dict[str, Any]] = []
            refused = 0
            for code in codes:
                if self._cancel.is_set():
                    break
                self.job["current"] = f"Registre des entreprises : {agencies.DEPARTMENTS[code]} ({code})…"
                found, ref = agencies.registry_companies(
                    code, include_solo=include_solo, skip=skip, limit=AGENCY_SCAN_PER_DEPARTMENT, should_stop=self._cancel.is_set,
                )
                companies += found
                refused += ref
                skip |= {c["siren"] for c in found}

            self.job.update(phase="search", done=0, total=len(companies), current="Recherche du site de chaque entreprise…")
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
                    self.job.update(done=done, current=c["name"])
                    if site:
                        pairs.append((c, site))
                    elif checked:
                        no_site.append(f"siren:{c['siren']}")
            self.store.mark_seen(no_site, "no_site")

            ids: list[str] = []
            registry: dict[str, dict[str, Any]] = {}
            new_count = 0
            for c, site in pairs:
                got, n = self.store.add_candidates(
                    [agencies.candidate(c, site)], trade=agencies.TRADE_LABEL, place=c["city"],
                    campaign=campaign, lang="fr", origin=agencies.ORIGIN,
                )
                new_count += n
                for pid in got:
                    ids.append(pid)
                    registry[pid] = dict(c, matched_by=site["matched_by"])
            audited, ready = self._audit_many(ids, registry)
            stopped = " Arrêté avant la fin." if self._cancel.is_set() else ""
            summary = (
                f"{agencies.departments_label(codes)} : {len(companies)} entreprise(s) du registre examinée(s) "
                f"({refused} écartée(s) : opposées à la prospection ou entreprises individuelles). "
                f"Site trouvé pour {len(pairs)}, dont {new_count} nouvelle(s) ; {ready} agence(s) web confirmée(s) avec un e-mail."
                f"{stopped}"
            )
            self.store.record_search(
                campaign, kind="agencies", place=",".join(codes), include_no_site=include_solo, lang="fr", summary=summary,
            )
            return summary

        return self._start(f"Agences web · {', '.join(codes)}", work)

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

        return self._start(campaign or "Nouveau diagnostic", work)

    # ------------------------------------------------------------------ Historique des recherches

    def list_searches(self) -> list[dict[str, Any]]:
        """Recherches enregistrées, de la plus récente à la plus ancienne, avec leurs compteurs."""
        # Les recherches faites avant l'ajout de l'historique n'ont pas de fiche : on la reconstitue depuis leur nom.
        known = {s["label"] for s in self.store.list_searches()}
        by_label = {t["label"]: t["id"] for t in finder.TRADES}
        for camp in self.store.counts()["campaigns"]:
            label = camp["campaign"]
            if not label or label in known:
                continue
            trade_label, sep, place = label.partition(" · ")
            if sep and trade_label in by_label:
                self.store.record_search(label, kind="place", trade_id=by_label[trade_label], place=place, count_run=False)
            else:
                self.store.record_search(label, kind="urls", count_run=False)
        return self.store.list_searches()

    def run_search(self, search_id: str) -> bool:
        """Relance une recherche enregistrée : nouveaux commerces ajoutés, anciens diagnostiqués à nouveau."""
        row = next((s for s in self.list_searches() if s["id"] == search_id), None)
        if not row:
            raise KeyError(search_id)
        if row["kind"] == "place" and row["trade_id"] and row["place"]:
            return self.start_search(row["trade_id"], row["place"], bool(row["include_no_site"]))
        if row["kind"] == "agencies" and row["place"]:
            return self.start_agencies(row["place"], bool(row["include_no_site"]))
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
            return self._ai_client() is not None
        except Exception:
            return False

    def build_message(self, pid: str, lang: str = "", engine: str = "auto") -> dict[str, Any]:
        """Rédige (ou régénère) le message d'un prospect. `engine` : auto | ai | template."""
        p = self.store.get(pid)
        if not p:
            raise KeyError(pid)
        lang = lang if lang in messages.LANGS else (p.get("lang") or "fr")
        settings = self.store.get_settings()
        signature = self.store.signature_for(lang)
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
                    text = messages.ai_message(client, p, lang, signature, profile=str((self.get_cfg() or {}).get("profile") or ""), prices=prices)
                    used = "ai"
                except Exception as e:
                    log.warning("Rédaction par l'agent local impossible (%s) : repli sur le modèle", e)
                    note = "L'agent local n'a pas pu rédiger : message écrit à partir du modèle."
        if not text:
            text = messages.template_message(p, lang, signature, prices=prices)
            used = "template"
            if not text:
                note = ("Ce n'est pas une agence web : il n'y a pas de message à envoyer." if p.get("kind") == "not_agency"
                        else "Aucun défaut sérieux trouvé : ce site n'est pas une bonne cible, il n'y a pas de message à envoyer.")
        self.store.update(pid, {"message": text, "lang": lang, "message_engine": used if text else ""})
        return {"message": text, "engine": used if text else "", "lang": lang, "note": note,
                "subject": messages.subject_line(p, lang) if text else ""}

    # ------------------------------------------------------------------ Routes HTTP

    def handle(self, method: str, path: str, query: dict[str, list[str]], body: dict[str, Any]) -> tuple[int, Any]:
        """Répond à une requête `/api/prospection/...`. Retourne (code HTTP, contenu JSON)."""
        sub = path[len("/api/prospection"):].strip("/")

        def q(name: str, default: str = "") -> str:
            return (query.get(name) or [default])[0]

        try:
            if method == "GET":
                if sub == "meta":
                    return 200, {
                        "trades": [{"id": t["id"], "label": t["label"]} for t in finder.TRADES],
                        "statuses": [{"id": s, "label": STATUS_LABELS[s]} for s in STATUSES],
                        "kinds": KIND_LABELS,
                        "langs": list(messages.LANGS),
                        "settings": self.store.get_settings(),
                        "ai_available": self.ai_available(),
                    }
                if sub == "status":
                    return 200, {"job": self.job, "counts": self.store.counts()}
                if sub == "searches":
                    labels = {t["id"]: t["label"] for t in finder.TRADES}
                    rows = self.list_searches()
                    for row in rows:
                        row["trade_label"] = labels.get(row["trade_id"], "")
                    return 200, {"searches": rows}
                if sub == "prospects":
                    rows = self.store.list(
                        status=q("status"), campaign=q("campaign"), min_score=int(q("min", "0") or 0),
                        search=q("q").strip(), kind=q("kind"),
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
                        p["message_note"] = built["note"]
                    p["subject"] = messages.subject_line(p, p.get("lang") or "fr") if p["message"] else ""
                    return 200, {"prospect": p}

            if method == "POST":
                if sub == "search":
                    started = self.start_search(str(body.get("trade") or ""), str(body.get("place") or ""), bool(body.get("include_no_site")))
                    return (200, {"started": True}) if started else (409, {"error": "Une recherche est déjà en cours."})
                if sub == "agencies":
                    started = self.start_agencies(str(body.get("departments") or ""), bool(body.get("include_solo")))
                    return (200, {"started": True}) if started else (409, {"error": "Une recherche est déjà en cours."})
                if sub == "urls":
                    started = self.start_urls(str(body.get("text") or ""), str(body.get("lang") or "fr"), str(body.get("label") or ""))
                    return (200, {"started": True}) if started else (409, {"error": "Une recherche est déjà en cours."})
                if sub == "audit":
                    started = self.start_reaudit([str(i) for i in (body.get("ids") or [])])
                    return (200, {"started": True}) if started else (409, {"error": "Une recherche est déjà en cours."})
                if sub == "cancel":
                    self._cancel.set()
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
                    return 200, self.build_message(m.group(1), str(body.get("lang") or ""), str(body.get("engine") or "auto"))
                m = re.fullmatch(r"prospects/([a-f0-9]{16})", sub)
                if m:
                    p = self.store.update(m.group(1), body)
                    if p:
                        p["subject"] = messages.subject_line(p, p.get("lang") or "fr") if p["message"] else ""
                    return (200, {"prospect": p}) if p else (404, {"error": "Prospect introuvable"})

            if method == "DELETE":
                m = re.fullmatch(r"prospects/([a-f0-9]{16})", sub)
                if m:
                    ok = self.store.delete(m.group(1))
                    return (200, {"deleted": True}) if ok else (404, {"error": "Prospect introuvable"})
        except KeyError:
            return 404, {"error": "Introuvable"}
        except ValueError as e:
            return 400, {"error": str(e)}

        return 404, {"error": "Endpoint introuvable"}
