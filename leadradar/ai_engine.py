"""Moteur IA local (Ajean / llama-server) ou API compatible OpenAI pour qualifier les leads et rédiger des réponses."""
from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .config import DATA_DIR, ENGINE_PID_PATH
from .db import CATEGORIES, LeadDB, utcnow_iso
from .heuristics import generate_template_reply

log = logging.getLogger("leadradar.ai")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class LLMUnavailable(Exception):
    pass


# --------------------------------------------------------------------------- Hardware / Ajean helpers

def _nvidia_smi(*query: str) -> list[list[str]]:
    res = subprocess.run(
        ["nvidia-smi", f"--query-gpu={','.join(query)}", "--format=csv,noheader,nounits"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=10,
        creationflags=NO_WINDOW,
    )
    out = res.stdout or ""
    return [[x.strip() for x in line.split(",")] for line in out.strip().splitlines() if line.strip()]


def gpu_free_mb() -> int | None:
    try:
        rows = _nvidia_smi("memory.free")
        return max(int(r[0]) for r in rows) if rows else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def memory_status_mb() -> tuple[int, int] | None:
    try:
        import ctypes

        class MemoryStatus(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + [
                (n, ctypes.c_ulonglong) for n in ("total", "avail", "pf_total", "pf_avail", "v_total", "v_avail", "ext")
            ]

        st = MemoryStatus()
        st.dwLength = ctypes.sizeof(st)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))
        return int(st.total / (1024 * 1024)), int(st.avail / (1024 * 1024))
    except (ImportError, AttributeError, OSError):
        return None


_hw_cache: tuple[float, dict[str, Any]] | None = None


def hardware_snapshot(max_age_sec: float = 20.0) -> dict[str, Any]:
    global _hw_cache
    now = time.time()
    if _hw_cache is not None and (now - _hw_cache[0]) < max_age_sec:
        return _hw_cache[1]
    ram = memory_status_mb()
    gpu_name = ""
    vram_free = None
    vram_total = None
    try:
        rows = _nvidia_smi("name", "memory.free", "memory.total")
        if rows:
            gpu_name = rows[0][0]
            vram_free = int(rows[0][1])
            vram_total = int(rows[0][2])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        pass
    snap = {
        "gpu_name": gpu_name,
        "vram_free_mb": vram_free,
        "vram_total_mb": vram_total,
        "ram_total_mb": ram[0] if ram else None,
        "ram_avail_mb": ram[1] if ram else None,
    }
    _hw_cache = (now, snap)
    return snap


def _load_preset(path: str | Path | None) -> dict[str, str] | None:
    if not path:
        return None
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except (OSError, TypeError):
        return None
    preset = {"NAME": Path(path).stem}
    for line in lines:
        s = line.strip()
        if s.startswith("# NAME="):
            s = s.lstrip("# ").strip()
        if s and not s.startswith("#") and "=" in s:
            k, v = s.split("=", 1)
            preset[k.strip()] = v.strip()
    return preset if preset.get("BIN") and preset.get("MODEL") else None


def _strip_args(base: list[str], extra: list[str]) -> list[str]:
    flags = {a for a in extra if a.startswith("-")}
    out, i = [], 0
    while i < len(base):
        j = i + 1
        while j < len(base) and not base[j].startswith("-"):
            j += 1
        if base[i] not in flags:
            out += base[i:j]
        i = j
    return out


def _engine_command(preset: dict[str, str], port: int, ctx: int, extra_args: list[str]) -> list[str]:
    base = [
        preset["BIN"],
        "-m", preset["MODEL"],
        "--host", "127.0.0.1",
        "--port", str(port),
        "-c", str(ctx),
        "-np", "1",
        "-ngl", preset.get("NGL", "999"),
    ]
    if preset.get("BATCH"):
        base += ["-b", preset["BATCH"]]
    if preset.get("UBATCH"):
        base += ["-ub", preset["UBATCH"]]
    if preset.get("KV_TYPE"):
        base += ["--cache-type-k", preset["KV_TYPE"], "--cache-type-v", preset["KV_TYPE"]]
    base += preset.get("EXTRA_ARGS", "").split()
    return _strip_args(base, extra_args) + list(extra_args)


def _port_in_use(port: int) -> bool:
    try:
        socket.create_connection(("127.0.0.1", port), timeout=0.4).close()
        return True
    except OSError:
        return False


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def kill_orphan_engine() -> None:
    try:
        pid = int(ENGINE_PID_PATH.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return
    try:
        res = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            encoding="cp850",
            errors="replace",
            creationflags=NO_WINDOW,
        )
        out = (res.stdout or "").lower()
        if "llama-server" in out:
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, creationflags=NO_WINDOW)
            log.info("Moteur llama-server orphelin (PID %d) arrêté", pid)
    except OSError:
        pass
    ENGINE_PID_PATH.unlink(missing_ok=True)


def parse_json_loose(text: str) -> Any:
    cleaned = re.sub(r"^```(?:json)?|```$", "", (text or "").strip(), flags=re.M).strip()
    try:
        return json.loads(cleaned)
    except ValueError:
        m = re.search(r"\{.*\}", cleaned, re.S)
        if m:
            return json.loads(m.group(0))
        raise


def _lead_rating_schema(count: int) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "resultats": {
                "type": "array",
                "minItems": count,
                "maxItems": count,
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string"},
                        "score": {"type": "integer", "minimum": 0, "maximum": 10},
                        "category": {"type": "string", "enum": list(CATEGORIES)},
                        "urgency": {"type": "string", "enum": ["haute", "moyenne", "basse"]},
                        "budget_signal": {"type": "string"},
                        "summary_fr": {"type": "string"},
                        "why_match": {"type": "string"},
                        "proposed_offer": {"type": "string"},
                        "reply_angle": {"type": "string"},
                    },
                    "required": [
                        "id", "score", "category", "urgency", "budget_signal",
                        "summary_fr", "why_match", "proposed_offer", "reply_angle",
                    ],
                },
            }
        },
        "required": ["resultats"],
    }


# --------------------------------------------------------------------------- Client OpenAI-compatible

class OpenAICompatClient:
    def __init__(self, url: str, api_key: str = "", model: str = "local", temperature: float = 0.1):
        self.url = url.rstrip("/")
        self.api_key = api_key or ""
        self.model = model or "local"
        self.temperature = float(temperature)

    def _request(self, endpoint: str, body: dict | None = None, timeout: int = 15) -> dict[str, Any]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(endpoint, data=data, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace") or "{}")

    def available(self) -> bool:
        if not self.url:
            return False
        is_local = "127.0.0.1" in self.url or "localhost" in self.url
        t_out = 0.8 if is_local else 3.0
        base = self.url[:-3] if self.url.endswith("/v1") else self.url
        try:
            self._request(base + "/health", timeout=t_out)
            return True
        except urllib.error.HTTPError as e:
            if e.code != 404:
                return False
        except (OSError, ValueError):
            if is_local:
                return False
        try:
            self._request(self.url + "/models", timeout=t_out)
            return True
        except (OSError, ValueError):
            return False

    def chat(
        self,
        system: str,
        user: str,
        *,
        max_tokens: int = 1200,
        json_schema: dict[str, Any] | None = None,
        timeout: int = 300,
    ) -> str:
        body: dict[str, Any] = {
            "model": self.model,
            "temperature": self.temperature,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        if json_schema is not None:
            body["chat_template_kwargs"] = {"enable_thinking": False, "reasoning_effort": "off"}
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "lead_qualification", "schema": json_schema},
            }
        try:
            res = self._request(self.url + "/chat/completions", body, timeout=timeout)
        except urllib.error.HTTPError as e:
            if e.code not in (400, 500) or json_schema is None:
                raise LLMUnavailable(f"Erreur HTTP {e.code} sur le serveur IA") from e
            # Repli sans chat_template_kwargs (ex. conflit Jinja Qwen4 si Ajean tourne en xhigh) puis sans response_format
            body.pop("chat_template_kwargs", None)
            try:
                res = self._request(self.url + "/chat/completions", body, timeout=timeout)
            except urllib.error.HTTPError as e2:
                if e2.code != 400:
                    raise LLMUnavailable(f"Erreur HTTP {e2.code} sur le serveur IA") from e2
                body.pop("response_format", None)
                res = self._request(self.url + "/chat/completions", body, timeout=timeout)
        except OSError as e:
            raise LLMUnavailable(f"Serveur IA injoignable ({e})") from e

        choices = res.get("choices") or []
        if not choices:
            raise LLMUnavailable("Réponse vide du serveur IA")
        return (choices[0].get("message") or {}).get("content") or ""


# --------------------------------------------------------------------------- Analyseur principal

class LeadAnalyzer:
    """Qualifie les leads par lots avec l'IA locale (Ajean / llama-server) ou une API compatible OpenAI."""

    def __init__(self, db: LeadDB, get_cfg):
        self.db = db
        self.get_cfg = get_cfg
        self._run_lock = threading.Lock()
        self._engine_lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._own_client: OpenAICompatClient | None = None
        self.progress: dict[str, Any] | None = None
        self.error: str | None = None
        self.engine_label: str | None = None
        self.last_run: str | None = None
        self._live_check_cache: tuple[float, str, bool] | None = None
        self._live_check_lock = threading.Lock()
        self._live_check_inflight = False
        self.stopping = False
        self.cancel_requested = False
        kill_orphan_engine()

    def stop_current_run(self) -> bool:
        """Interrompt immédiatement l'analyse IA en cours et coupe llama-server temporaire (sans jamais toucher Ajean 8081)."""
        was_running = self._run_lock.locked() or (self._proc is not None)
        self.cancel_requested = True
        self._stop_own_engine()
        return was_running

    def profile_hash(self) -> str:
        cfg = self.get_cfg()
        blob = json.dumps({"profile": cfg.get("profile", ""), "offers": cfg.get("offers", [])}, sort_keys=True)
        return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:12]

    def _is_live_ready_cached(self, ai: dict[str, Any]) -> bool:
        url = ai.get("url", "")
        now = time.time()
        cached = self._live_check_cache
        if cached and cached[1] == url:
            if (now - cached[0]) < 15.0 or self.stopping:
                return cached[2]
            # Cache périmé : on renvoie la dernière valeur connue sans bloquer l'UI et on rafraîchit en fond.
            with self._live_check_lock:
                if not self._live_check_inflight:
                    self._live_check_inflight = True
                    api_key = ai.get("api_key", "")
                    model = ai.get("model", "local")

                    def _refresh() -> None:
                        try:
                            ready = OpenAICompatClient(url, api_key, model).available()
                            self._live_check_cache = (time.time(), url, ready)
                        finally:
                            with self._live_check_lock:
                                self._live_check_inflight = False

                    threading.Thread(target=_refresh, name="leadradar-ai-probe", daemon=True).start()
            return cached[2]
        client = OpenAICompatClient(url, ai.get("api_key", ""), ai.get("model", "local"))
        ready = client.available()
        self._live_check_cache = (now, url, ready)
        return ready

    def status(self) -> dict[str, Any]:
        ai = self.get_cfg().get("ai", {})
        live_ready = self._is_live_ready_cached(ai)
        return {
            "enabled": bool(ai.get("enabled", True)),
            "running": self._run_lock.locked(),
            "live_endpoint_ready": live_ready,
            "engine": self.engine_label or ("Connecté (" + ai.get("url", "") + ")" if live_ready else "Prêt (démarrage auto)" if ai.get("auto_start_engine") else "Hors-ligne"),
            "progress": self.progress,
            "error": self.error,
            "last_run": self.last_run,
            "threshold": int(ai.get("threshold", 7)),
            "hardware": hardware_snapshot(),
        }

    def _acquire_client(self, allow_autostart: bool = True) -> tuple[OpenAICompatClient, bool]:
        """Retourne (client, est_moteur_temporaire_a_arreter)."""
        ai = self.get_cfg().get("ai", {})
        primary = OpenAICompatClient(
            ai.get("url", ""),
            ai.get("api_key", ""),
            ai.get("model", "local"),
            float(ai.get("temperature", 0.1)),
        )
        if primary.available():
            self.engine_label = f"Serveur actif ({ai.get('url', '')})"
            return primary, False

        if not allow_autostart or not ai.get("auto_start_engine"):
            raise LLMUnavailable("Serveur IA injoignable (et auto_start_engine désactivé)")

        preset = _load_preset(ai.get("engine_preset"))
        if not preset:
            raise LLMUnavailable("Preset Ajean/llama-server introuvable pour le démarrage automatique")

        # Vérification stricte VRAM & RAM pour ne pas faire planter la machine
        min_vram = int(ai.get("min_free_vram_mb", 20500))
        min_ram = int(ai.get("min_free_ram_mb", 6000))
        vram = gpu_free_mb()
        if vram is not None and vram < min_vram:
            raise LLMUnavailable(f"VRAM libre insuffisante ({vram} Mo < {min_vram} Mo requis)")
        ram = memory_status_mb()
        if ram is not None and ram[1] < min_ram:
            raise LLMUnavailable(f"RAM libre insuffisante ({ram[1]} Mo < {min_ram} Mo requis)")

        with self._engine_lock:
            port = int(ai.get("engine_port", 8083))
            if _port_in_use(port):
                port = _free_port()
            ctx = int(ai.get("engine_ctx", 8192))
            extra = list(ai.get("engine_extra_args") or ["--cache-ram", "0"])
            cmd = _engine_command(preset, port, ctx, extra)
            engine_log = open(DATA_DIR / "engine.log", "wb")
            log.info("Démarrage llama-server temporaire sur le port %d (%s)", port, preset.get("NAME"))
            self._proc = subprocess.Popen(cmd, stdout=engine_log, stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
            ENGINE_PID_PATH.write_text(str(self._proc.pid), encoding="utf-8")

            tmp_client = OpenAICompatClient(
                f"http://127.0.0.1:{port}/v1",
                "",
                "local",
                float(ai.get("temperature", 0.1)),
            )
            deadline = time.time() + 120
            while time.time() < deadline and not self.stopping and not self.cancel_requested:
                if self._proc.poll() is not None:
                    self._stop_own_engine()
                    raise LLMUnavailable("llama-server s'est arrêté pendant le chargement (voir data/engine.log)")
                if tmp_client.available():
                    self._own_client = tmp_client
                    self.engine_label = f"llama-server auto ({preset.get('NAME')}, port {port})"
                    return tmp_client, True
                time.sleep(1.5)

            self._stop_own_engine()
            raise LLMUnavailable("Analyse interrompue" if self.cancel_requested else "Timeout au démarrage de llama-server")

    def _stop_own_engine(self) -> None:
        with self._engine_lock:
            if self._proc is not None:
                try:
                    self._proc.terminate()
                    self._proc.wait(timeout=8)
                except Exception:
                    try:
                        self._proc.kill()
                    except Exception:
                        pass
                self._proc = None
            self._own_client = None
            ENGINE_PID_PATH.unlink(missing_ok=True)

    def _build_system_prompt(self) -> str:
        cfg = self.get_cfg()
        profile = (cfg.get("profile") or "").strip()
        offers_lines = "\n".join(
            f"- {o.get('name')} : {o.get('pitch')}" for o in (cfg.get("offers") or [])
        )
        return (
            "Tu es un assistant commercial et technique senior chargé de qualifier des opportunités clients "
            "pour un développeur web senior freelance.\n\n"
            f"PROFIL DU DÉVELOPPEUR :\n{profile}\n\n"
            f"OFFRES PHARES :\n{offers_lines}\n\n"
            "CONSIGNES STRICTES DE NOTATION (score de 0 à 10) :\n"
            "- 9-10 : Client/fondateur/entreprise qui cherche ACTIVEMENT à payer un dev senior ou a un blocage critique en prod "
            "(création/refonte de site ou boutique WordPress/WooCommerce, site piraté ou en panne, application web sur mesure, "
            "SEO technique, audit ou optimisation de performance (Core Web Vitals, vitesse), audit ou durcissement de "
            "sécurité, maintenance ou hébergement de site, quel que soit le CMS ou la stack, "
            "appel d'offres web, app IA/Lovable/Cursor/Bolt cassée, faille Supabase/RLS, Stripe cassé, "
            "mission freelance/contrat rémunéré, agence en renfort).\n"
            "- 7-8 : Opportunité très solide (problème technique réel où une réponse experte peut déboucher sur un audit ou une mission payante).\n"
            "- 4-6 : Intérêt modéré ou besoin encore flou / peu de signe de budget.\n"
            "- 0-3 : Bruit, auto-promo d'un autre développeur ([FOR HIRE], je cherche une mission), question d'étudiant/débutant, ou hors sujet.\n"
            "AJUSTEMENTS :\n"
            "- WordPress / WooCommerce est le cœur de métier : +1 au plus, à besoin égal. Le développeur couvre tout le web "
            "(SEO technique, sécurité, performance, maintenance, front-end React/TypeScript/Vue, back-end "
            "PHP/Node/Python, full-stack, applis mobiles Capacitor) : ne baisse JAMAIS une mission parce qu'elle "
            "n'est pas sur WordPress, ni parce qu'elle est uniquement front-end ou uniquement back-end.\n"
            "- SEO : le SEO technique (audit, indexation, vitesse, migration, données structurées) est dans le métier ; "
            "le marketing pur (rédaction de contenu, netlinking, publicité SEA/Ads, réseaux sociaux) reste à 0-3.\n"
            "- Marchés prioritaires (meilleure rémunération) : France (outre-mer compris), Suisse, Chili, Belgique, Luxembourg, Monaco et Québec (pas le reste "
            "du Canada). +1 si le client ou la mission y est situé.\n"
            "- Contrat : -2 seulement pour un CDI ou un emploi salarié permanent. Une mission de prestataire "
            "(freelance, contractor, PJ, B2B, régie), même longue ou à temps plein, n'est PAS pénalisée.\n"
            "- Lieu : le développeur vit en Amérique du Sud et ne se déplace pas. Une mission qui exige une présence "
            "sur site (télétravail partiel, hybride, présentiel, quelques jours par semaine au bureau) est notée 0-3, "
            "même en freelance. Seul le 100 % télétravail compte.\n"
            "- Catégorie web_project pour tout besoin de site, boutique en ligne, CMS ou application web.\n\n"
            f"CATÉGORIES AUTORISÉES : {', '.join(CATEGORIES)}.\n"
            "Réponds UNIQUEMENT en JSON valide respectant exactement le schéma demandé, en FRANÇAIS pour tous les textes explicatifs."
        )

    def _rate_batch(self, client: OpenAICompatClient, batch: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        keyed = {str(i + 1): lead for i, lead in enumerate(batch)}
        payload = [
            {
                "id": k,
                "source": ld["source_name"],
                "langue": ld["lang"],
                "titre": ld["title"],
                "extrait": (ld.get("body") or "")[:700],
                "signaux_heuristiques": ld.get("heuristic_signals") or [],
            }
            for k, ld in keyed.items()
        ]
        raw = client.chat(
            self._build_system_prompt(),
            json.dumps(payload, ensure_ascii=False),
            # Les champs texte (résumé, angle de réponse…) dépassent souvent 300 tokens par lead :
            # une limite trop basse tronque le JSON et rend tout le lot illisible.
            max_tokens=450 * len(batch) + 400,
            json_schema=_lead_rating_schema(len(batch)),
            timeout=420,
        )
        parsed = parse_json_loose(raw)
        rows = parsed.get("resultats") if isinstance(parsed, dict) else []
        out: dict[str, dict[str, Any]] = {}
        for item in rows or []:
            k = re.sub(r"\D", "", str(item.get("id", "")))
            lead = keyed.get(k)
            if lead is None:
                continue
            try:
                sc = max(0, min(10, int(item.get("score", 0))))
            except (TypeError, ValueError):
                continue
            cat = str(item.get("category") or lead.get("heuristic_category") or "discussion")
            if cat not in CATEGORIES:
                cat = lead.get("heuristic_category") or "discussion"
            urg = str(item.get("urgency") or "moyenne").lower()
            if urg not in ("haute", "moyenne", "basse"):
                urg = "moyenne"
            out[lead["id"]] = {
                "score": sc,
                "category": cat,
                "urgency": urg,
                "budget_signal": str(item.get("budget_signal") or "Non précisé")[:120],
                "summary_fr": str(item.get("summary_fr") or "")[:360],
                "why_match": str(item.get("why_match") or "")[:300],
                "proposed_offer": str(item.get("proposed_offer") or "")[:240],
                "reply_angle": str(item.get("reply_angle") or "")[:360],
            }
        return out

    def start_background(self, limit: int | None = None, lead_ids: list[str] | None = None) -> bool:
        ai = self.get_cfg().get("ai", {})
        if not ai.get("enabled", True):
            return False
        if not self._run_lock.acquire(blocking=False):
            return False

        def worker():
            try:
                self._run_sync(limit=limit, lead_ids=lead_ids)
            finally:
                self.progress = None
                self._run_lock.release()

        threading.Thread(target=worker, name="leadradar-ai", daemon=True).start()
        return True

    def run_blocking(
        self,
        limit: int | None = None,
        lead_ids: list[str] | None = None,
        pregenerate_drafts: int = 0,
        draft_tone: str = "value_first",
    ) -> dict[str, Any]:
        with self._run_lock:
            try:
                return self._run_sync(
                    limit=limit,
                    lead_ids=lead_ids,
                    pregenerate_drafts=pregenerate_drafts,
                    draft_tone=draft_tone,
                )
            finally:
                self.progress = None

    def _run_sync(
        self,
        limit: int | None = None,
        lead_ids: list[str] | None = None,
        pregenerate_drafts: int = 0,
        draft_tone: str = "value_first",
    ) -> dict[str, Any]:
        cfg = self.get_cfg()
        ai = cfg.get("ai", {})
        phash = self.profile_hash()
        self.error = None
        self.cancel_requested = False

        if lead_ids:
            todo = [ld for lid in lead_ids if (ld := self.db.get_lead(lid)) is not None]
        else:
            todo = self.db.get_pending_for_ai(
                profile_hash=phash,
                days=int(ai.get("days", 14)),
                min_heuristic=int(cfg.get("min_heuristic_for_llm", 3)),
                limit=int(limit or ai.get("max_per_run", 120)),
            )

        threshold = int(ai.get("threshold", 7))
        if not todo and pregenerate_drafts <= 0:
            self.last_run = utcnow_iso()
            return {"analyzed": 0, "total": 0, "drafts_generated": 0, "engine": self.engine_label, "error": None}

        started_own = False
        analyzed = 0
        drafts_generated = 0
        try:
            client, started_own = self._acquire_client(allow_autostart=True)
            batch_size = max(1, min(10, int(ai.get("batch_size", 6))))
            if todo:
                self.progress = {"done": 0, "total": len(todo), "phase": "qualification"}

            for idx in range(0, len(todo), batch_size):
                if self.stopping or self.cancel_requested:
                    break
                batch = todo[idx: idx + batch_size]
                try:
                    results = self._rate_batch(client, batch)
                except Exception as e:
                    if self.cancel_requested or self.stopping:
                        log.info("Analyse IA interrompue à la demande de l'utilisateur")
                        break
                    if isinstance(e, LLMUnavailable):
                        log.warning("Erreur sur un lot IA : %s", e)
                        self.error = str(e)
                        break
                    # Réponse illisible (souvent tronquée) : on réessaie lead par lead au lieu
                    # d'abandonner toute l'analyse. Un lead encore illisible est marqué « retenté ».
                    log.warning("Lot IA illisible (%s) : nouvel essai lead par lead", e)
                    results = {}
                    engine_down = False
                    for ld in batch if len(batch) > 1 else []:
                        if self.stopping or self.cancel_requested:
                            break
                        try:
                            results.update(self._rate_batch(client, [ld]))
                        except LLMUnavailable as e2:
                            log.warning("Erreur IA : %s", e2)
                            self.error = str(e2)
                            engine_down = True
                            break
                        except Exception as e2:
                            log.warning("Lead %s non qualifié (réponse IA illisible) : %s", ld["id"], e2)
                    if engine_down:
                        break

                if self.stopping or self.cancel_requested:
                    break
                for ld in batch:
                    res = results.get(ld["id"])
                    if res is not None:
                        self.db.save_ai_result(ld["id"], res, phash)
                        analyzed += 1
                    else:
                        self.db.save_ai_result(ld["id"], {"score": None, "retried": True}, phash)
                self.progress = {"done": min(idx + len(batch), len(todo)), "total": len(todo), "phase": "qualification"}

            # Pré-génération des brouillons pour les meilleurs leads chauds du matin (même session GPU !)
            if pregenerate_drafts > 0 and not self.stopping and not self.cancel_requested:
                hot_targets = self.db.get_hot_leads_without_drafts(threshold=threshold, days=5, limit=pregenerate_drafts)
                if hot_targets:
                    self.progress = {"done": 0, "total": len(hot_targets), "phase": "brouillons"}
                    for idx, ld in enumerate(hot_targets):
                        if self.stopping or self.cancel_requested:
                            break
                        try:
                            self._draft_reply_with_client(client, ld, tone=draft_tone, target_lang="auto")
                            drafts_generated += 1
                        except Exception as e:
                            if self.cancel_requested or self.stopping:
                                break
                            log.warning("Erreur pré-génération brouillon %s : %s", ld["id"], e)
                        self.progress = {"done": idx + 1, "total": len(hot_targets), "phase": "brouillons"}

            self.last_run = utcnow_iso()
            return {
                "analyzed": analyzed,
                "total": len(todo),
                "drafts_generated": drafts_generated,
                "engine": self.engine_label,
                "error": self.error,
            }
        except LLMUnavailable as e:
            if not self.cancel_requested and not self.stopping:
                self.error = str(e)
                log.info("Analyse IA reportée : %s", e)
            return {"analyzed": analyzed, "total": len(todo), "drafts_generated": drafts_generated, "engine": None, "error": self.error}
        finally:
            if started_own:
                self._stop_own_engine()
            self.cancel_requested = False

    def _draft_reply_with_client(
        self,
        client: OpenAICompatClient,
        lead: dict[str, Any],
        tone: str = "value_first",
        target_lang: str = "auto",
    ) -> dict[str, Any]:
        lang = (lead.get("lang") or "en") if target_lang == "auto" else target_lang
        lang_names = {"fr": "français", "en": "anglais", "es": "espagnol", "pt": "portugais (brésilien naturel)"}
        tone_guides = {
            "value_first": (
                "Aide gratuite d'abord : commence par 2-3 conseils techniques concrets et précis qui prouvent "
                "ton niveau senior face à son problème exact, puis ouvre discrètement la porte à un échange en DM sans être commercial."
            ),
            "audit": (
                "Proposition d'audit / sauvetage en forfait fixe (2-3 jours) : montre que tu comprends exactement "
                "son blocage sans vouloir tout réécrire, et propose un diagnostic/correctif clair avec un appel de 15 min."
            ),
            "direct": (
                "Approche directe senior / Tech Lead : court, structuré, crédible, orienté résultats et disponibilité rapide "
                "(pour une offre de mission, freelance ou agence)."
            ),
        }
        cfg = self.get_cfg()
        sys_prompt = (
            "Tu rédiges des réponses humaines, concises et hautement crédibles pour un développeur web senior "
            "(FR/EN/ES/PT, WordPress, full-stack, SEO technique, sécurité, performance, API, Stripe/Supabase, "
            "sauvetage d'apps IA & reprise legacy).\n"
            "Ne sois JAMAIS générique ni spammy. Pas de formules creuses type 'I hope this message finds you well'. "
            "80 à 160 mots maximum. Retourne UNIQUEMENT le texte du message prêt à copier."
        )
        user_prompt = (
            f"Langue demandée : {lang_names.get(lang, 'anglais')}\n"
            f"Ton : {tone_guides.get(tone, tone_guides['value_first'])}\n"
            f"Source : {lead.get('source_name')}\n"
            f"Titre du post : {lead.get('title')}\n"
            f"Contenu du post :\n{(lead.get('body') or '')[:1400]}\n\n"
            f"Angle technique identifié : {lead.get('ai_reply_angle') or 'N/A'}\n"
            f"Offre suggérée : {lead.get('ai_proposed_offer') or 'N/A'}\n"
            f"Profil : {(cfg.get('profile') or '')[:600]}"
        )
        content = client.chat(sys_prompt, user_prompt, max_tokens=450, timeout=120).strip()
        if not content:
            raise LLMUnavailable("Brouillon vide retourné par l'IA")
        return self.db.add_draft(lead["id"], tone, lang, content, engine="llm")

    def draft_reply(
        self,
        lead: dict[str, Any],
        tone: str = "value_first",
        target_lang: str = "auto",
    ) -> dict[str, Any]:
        """Génère une proposition de réponse sur mesure via l'IA si disponible, sinon modèle intelligent."""
        lang = (lead.get("lang") or "en") if target_lang == "auto" else target_lang
        cfg = self.get_cfg()
        ai = cfg.get("ai", {})
        if ai.get("enabled", True):
            client = OpenAICompatClient(
                ai.get("url", ""),
                ai.get("api_key", ""),
                ai.get("model", "local"),
                temperature=0.4,
            )
            if client.available():
                try:
                    return self._draft_reply_with_client(client, lead, tone=tone, target_lang=lang)
                except Exception as e:
                    log.warning("Fallback modèle sur draft_reply : %s", e)

        content = generate_template_reply(lead, tone=tone, target_lang=lang)
        return self.db.add_draft(lead["id"], tone, lang, content, engine="template")
