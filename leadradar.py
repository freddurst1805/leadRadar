#!/usr/bin/env python3
"""LeadRadar — Point d'entrée CLI, fenêtre Windows dédiée et routine nocturne.

Commandes :
    pythonw leadradar.py             Démarre le service (ou rouvre la fenêtre dédiée s'il tourne déjà)
    python leadradar.py --no-open    Lance le serveur web en fond sans ouvrir la fenêtre
    python leadradar.py --install    Crée l'icône, le raccourci Bureau, le raccourci Menu Démarrer et la tâche nocturne
    python leadradar.py --uninstall  Retire les raccourcis et la tâche planifiée Windows
    python leadradar.py --nightly    Exécute la routine complète (collecte + IA + Top 10 brouillons + briefing)
    python leadradar.py --fetch      Collecte toutes les sources une fois et affiche le résumé
    python leadradar.py --analyze    Qualifie les leads en attente avec l'IA locale
    python leadradar.py --export     Exporte le briefing Markdown dans exports/briefing-du-jour.md
    python leadradar.py --rescore    Recalcule le score heuristique de tous les leads (après un changement de règles)
"""
from __future__ import annotations

import argparse
import json
import logging
import logging.handlers
import sys
import urllib.error
import urllib.request

from leadradar import APP_NAME, VERSION
from leadradar.ai_engine import LeadAnalyzer
from leadradar.collectors import collect_all_sources
from leadradar.config import EXPORTS_DIR, LOG_PATH, ensure_dirs, load_config
from leadradar.db import LeadDB
from leadradar.desktop import install_desktop_integration, open_app_window, uninstall_desktop_integration
from leadradar.server import AppState, run_server, write_briefing_files


def setup_logging(verbose: bool = False) -> None:
    ensure_dirs()
    level = logging.DEBUG if verbose else logging.INFO
    root = logging.getLogger("leadradar")
    root.setLevel(level)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", "%H:%M:%S")
    fh = logging.handlers.RotatingFileHandler(LOG_PATH, maxBytes=1_500_000, backupCount=2, encoding="utf-8")
    fh.setFormatter(fmt)
    root.addHandler(fh)
    if sys.stdout is not None:
        sh = logging.StreamHandler(sys.stdout)
        sh.setFormatter(fmt)
        root.addHandler(sh)


def _ping_local(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1.5) as r:
            return r.status == 200
    except OSError:
        return False


def _post_local(port: int, path: str, body: dict | None = None) -> bool:
    try:
        data = json.dumps(body or {}).encode("utf-8")
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}{path}",
            data=data,
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=4) as r:
            return 200 <= r.status < 300
    except OSError:
        return False


def main() -> None:
    parser = argparse.ArgumentParser(description=f"{APP_NAME} v{VERSION} — Radar d'opportunités freelance")
    parser.add_argument("--port", type=int, default=None, help="Port HTTP local (défaut : 8780)")
    parser.add_argument("--no-open", action="store_true", help="Ne pas ouvrir la fenêtre au démarrage")
    parser.add_argument("--mode", choices=("app", "browser"), default=None, help="Mode d'ouverture (fenêtre app ou navigateur)")
    parser.add_argument("--install", action="store_true", help="Créer les raccourcis Bureau/Menu Démarrer et la tâche nocturne")
    parser.add_argument("--uninstall", action="store_true", help="Supprimer les raccourcis et la tâche nocturne")
    parser.add_argument("--nightly", action="store_true", help="Exécuter la routine complète (collecte + IA + brouillons)")
    parser.add_argument("--fetch", action="store_true", help="Lancer une collecte ponctuelle et quitter")
    parser.add_argument("--analyze", action="store_true", help="Lancer l'analyse IA ponctuelle et quitter")
    parser.add_argument("--limit", type=int, default=None, help="Nombre max de leads à analyser avec --analyze")
    parser.add_argument("--export", action="store_true", help="Générer le briefing Markdown/JSON et quitter")
    parser.add_argument("--rescore", action="store_true", help="Recalculer le score heuristique de tous les leads et quitter")
    parser.add_argument("--verbose", action="store_true", help="Logs détaillés")
    args = parser.parse_args()

    setup_logging(verbose=args.verbose)
    cfg = load_config()
    port = int(args.port or cfg.get("port", 8780))

    if args.install:
        auto = cfg.get("automation") or {}
        res = install_desktop_integration(
            night_time=str(auto.get("night_time") or "03:30"),
            with_night_task=bool(auto.get("night_mode_enabled", True)),
        )
        print("\nInstallation Windows terminée :")
        print(f"  - Icône            : {res['icon']}")
        print(f"  - Raccourci Bureau : {res['desktop_shortcut']}")
        print(f"  - Menu Démarrer    : {res['start_menu_shortcut']}")
        print(f"  - Tâche nocturne   : {'OK' if res['night_task_ok'] else 'WARN'} — {res['night_task_msg']}\n")
        return

    if args.uninstall:
        res = uninstall_desktop_integration()
        print(f"Désinstallation terminée : {len(res['removed'])} raccourci(s) retiré(s), tâche nocturne retirée={res['night_task_removed']}")
        return

    if args.nightly:
        if _ping_local(port):
            _post_local(port, "/api/run-nightly")
            print("Routine nocturne déléguée au service LeadRadar déjà actif.")
            return
        state = AppState(listen_port=port)
        res = state.run_nightly_sync()
        print(
            f"Routine nocturne terminée : +{res['total_new']} nouveaux | "
            f"{res['ai_analyzed']} qualifiés IA | {res['drafts_generated']} brouillons préparés."
        )
        return

    db = LeadDB()

    if args.rescore:
        from leadradar.heuristics import score_lead_heuristic

        sources = {s.get("id"): s for s in cfg.get("sources", [])}

        def scorer(lead: dict) -> dict:
            src = sources.get(lead["source_id"]) or {}
            return score_lead_heuristic(
                lead.get("title") or "",
                lead.get("body") or "",
                source_id=lead["source_id"],
                source_type=lead.get("source_type") or "",
                source_lang=src.get("lang") or lead.get("lang") or "en",
                default_category=src.get("default_category", "discussion"),
                is_manual=bool(lead.get("is_manual")),
                base_score=src.get("base_score"),
                max_score=src.get("max_score"),
            )

        total, changed = db.rescore_heuristics(scorer)
        print(f"Scores heuristiques recalculés : {total} leads, {changed} modifiés.")
        return

    if args.fetch:
        summary = collect_all_sources(cfg, db)
        write_briefing_files(db, cfg)
        print(
            f"\nCollecte terminée : {summary['sources_ok']} sources OK, "
            f"{summary['sources_error']} en erreur | "
            f"{summary['total_fetched']} récupérés ({summary['total_new']} nouveaux)\n"
        )
        for d in summary["details"]:
            mark = "OK " if d["status"] == "ok" else "ERR"
            extra = f" — {d['error']}" if d["error"] else ""
            print(f"  [{mark}] {d['name']:<48} {d['fetched']:>3} lus | +{d['new']:<3} nouveaux{extra}")
        stats = db.get_stats(threshold=int(cfg.get("ai", {}).get("threshold", 7)))
        print(f"\nTotal en base : {stats['total']} | Leads chauds (>={stats['threshold']}/10) : {stats['hot']}\n")
        return

    if args.analyze:
        analyzer = LeadAnalyzer(db, load_config)
        res = analyzer.run_blocking(limit=args.limit)
        write_briefing_files(db, cfg)
        print(
            f"\nAnalyse IA terminée : {res['analyzed']}/{res['total']} leads qualifiés "
            f"(moteur : {res['engine'] or 'aucun'})"
        )
        if res.get("error"):
            print(f"Note : {res['error']}")
        return

    if args.export:
        write_briefing_files(db, cfg)
        print(f"Briefing exporté dans {EXPORTS_DIR / 'briefing-du-jour.md'}")
        return

    # Mode mono-instance : si le serveur tourne déjà (ex. laissé la nuit), on ouvre la fenêtre directement
    # depuis ce processus interactif (jamais via un serveur en arrière-plan qui pourrait masquer la fenêtre).
    if _ping_local(port):
        if not args.no_open:
            open_app_window(
                f"http://127.0.0.1:{port}",
                mode=args.mode or cfg.get("open_mode", "app"),
                browser=cfg.get("browser", "chrome"),
            )
            if sys.stdout is not None:
                print(f"LeadRadar tourne déjà sur http://127.0.0.1:{port} — fenêtre ouverte.")
        return

    run_server(port=port, open_browser=not args.no_open, open_mode=args.mode)


if __name__ == "__main__":
    main()
