"""Tests unitaires de la Phase 2 Prospection (playbooks, crawl multi-pages, LLM JSON, file persistante, nightly).

Lancer depuis la racine : python -m unittest discover -s tests
"""
from __future__ import annotations

import json
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

from leadradar.ai_engine import LLMUnavailable
from leadradar.prospection import crawler, playbooks, qualifier
from leadradar.prospection.audit import _Page
from leadradar.prospection.service import ProspectionService
from leadradar.prospection.store import ProspectStore


def _make_page(url: str, html: str, status: int = 200, error: str = "") -> _Page:
    p = _Page()
    p.final_url = url
    p.html = html
    p.status = status
    p.error = error
    return p


class PlaybooksTest(unittest.TestCase):
    def test_pick_playbook_priority(self):
        pbs = list(playbooks.DEFAULT_PLAYBOOKS)
        self.assertEqual(playbooks.pick_playbook({"playbook_id": "ecommerce-viticole", "origin": "cadastur"}, pbs)["id"], "ecommerce-viticole")
        self.assertEqual(playbooks.pick_playbook({"origin": "registre-agences"}, pbs)["id"], "agences-web")
        self.assertEqual(playbooks.pick_playbook({"origin": "cadastur"}, pbs)["id"], "hotellerie-tourisme")
        self.assertEqual(playbooks.pick_playbook({"trade": "Hôtels, pousadas"}, pbs)["id"], "hotellerie-tourisme")
        self.assertEqual(playbooks.pick_playbook({"trade": "Domaines viticoles"}, pbs)["id"], "ecommerce-viticole")
        self.assertEqual(
            playbooks.pick_playbook({"trade": "", "signals": {"signals": [{"code": "ecommerce"}]}}, pbs)["id"],
            "ecommerce-viticole",
        )
        self.assertEqual(playbooks.pick_playbook({"trade": "Plombier"}, pbs)["id"], "general-pme")


class CrawlerTest(unittest.TestCase):
    def test_crawl_multipage_and_signals(self):
        pages = {
            "https://hotel-azur.fr/": _make_page(
                "https://hotel-azur.fr/",
                """
                <html lang="fr"><head>
                  <title>Hôtel Azur - Nice</title>
                  <link rel="alternate" hreflang="en" href="https://hotel-azur.fr/en/" />
                  <link rel="stylesheet" href="/wp-content/themes/azur/style.css" />
                  <script type="application/ld+json">{"@type":"Hotel"}</script>
                </head><body>
                  <h1>Bienvenue à l'Hôtel Azur</h1>
                  <a href="/chambres">Nos chambres</a>
                  <a href="/a-propos">À propos</a>
                  <a href="/contact">Contact</a>
                  <a href="/mentions-legales">Mentions légales</a>
                  <a href="/photo.jpg">Photo</a>
                  <a href="/docs/carte-restaurant.pdf">Voir la carte</a>
                  <a href="https://www.booking.com/hotel/fr/azur.html">Booking</a>
                  <a href="https://wa.me/33612345678">WhatsApp</a>
                </body></html>
                """,
            ),
            "https://hotel-azur.fr/chambres": _make_page("https://hotel-azur.fr/chambres", "<html><body><h2>Suites vue mer</h2><p>Chambres climatisées face à la mer.</p></body></html>"),
            "https://hotel-azur.fr/a-propos": _make_page("https://hotel-azur.fr/a-propos", "<html><body><h2>Notre histoire</h2><p>Dirigé par Claire Moreau depuis 1998.</p></body></html>"),
            "https://hotel-azur.fr/contact": _make_page("https://hotel-azur.fr/contact", "<html><body><form><input name='email'></form><p>Ecrivez à bonjour@hotel-azur.fr</p></body></html>"),
            "https://hotel-azur.fr/mentions-legales": _make_page("https://hotel-azur.fr/mentions-legales", "<html><body><p>SARL Azur</p></body></html>"),
        }

        res = crawler.crawl_site(
            "https://hotel-azur.fr/",
            max_pages=5,
            fetcher=lambda u: pages.get(u, _make_page(u, "", status=404)),
            sector_hint="Hôtels",
        )
        self.assertEqual(res["error"], "")
        self.assertEqual(res["stats"]["pages_fetched"], 5)
        self.assertEqual(res["languages"], ["fr", "en"])
        codes = {s["code"] for s in res["signals"]}
        self.assertIn("multilingual", codes)
        self.assertIn("ota_dependency", codes)
        self.assertIn("no_direct_booking", codes)
        self.assertIn("pdf_menu", codes)
        self.assertIn("has_schema", codes)
        self.assertIn("has_form", codes)
        self.assertIn("has_whatsapp", codes)
        self.assertIn("WordPress", res["tech"])
        self.assertEqual(res["contacts"]["emails"], ["bonjour@hotel-azur.fr"])
        self.assertEqual(res["contacts"]["email_source_url"], "https://hotel-azur.fr/contact")

    def test_crawl_detects_direct_booking_and_single_lang(self):
        pg = _make_page(
            "https://pousada-sol.pt/",
            '<html lang="pt"><body><a href="https://book.omnibees.com/hotel/123">Reservar</a><a href="/recrutamento">Vagas</a></body></html>',
        )
        res = crawler.crawl_site("https://pousada-sol.pt/", max_pages=3, fetcher=lambda u: pg if u == "https://pousada-sol.pt/" else _make_page(u, "", 404), sector_hint="hotel")
        codes = {s["code"] for s in res["signals"]}
        self.assertIn("direct_booking", codes)
        self.assertNotIn("no_direct_booking", codes)
        self.assertIn("no_multilingual", codes)


class QualifierTest(unittest.TestCase):
    def test_normalize_result_filters_hallucinated_urls_and_rejects(self):
        raw = {
            "fit": "yes",
            "score": 14,
            "reason": "Bonne cible.",
            "decision_maker": "Claire Moreau",
            "summary_fr": "Hôtel indépendant à Nice.",
            "offer_angle": "Réservation directe.",
            "needs": [
                {"title": "Pas de résa directe", "detail": "Seulement Booking", "evidence": "Lien booking.com", "url": "https://hotel-azur.fr/"},
                {"title": "Besoin inventé", "detail": "...", "evidence": "", "url": "https://hotel-azur.fr/"},
                {"title": "Menu PDF", "detail": "Peu lisible sur mobile", "evidence": "carte.pdf", "url": "https://fake-hallucinated.com/x"},
            ],
            "sequence": [
                {"step": 1, "day": 0, "subject": "Objet J0", "body": "Bonjour Claire, j'ai vu votre site et votre lien Booking uniquement."},
                {"step": 2, "day": 99, "subject": "Objet J5", "body": "Bonjour Claire, un second point sur la carte restaurant en PDF."},
            ],
        }
        norm = qualifier.normalize_result(raw, allowed_urls={"https://hotel-azur.fr/"}, sequence_days=[0, 5, 12])
        self.assertEqual(norm["score"], 10)
        self.assertEqual(len(norm["needs"]), 2)
        self.assertEqual(norm["needs"][0]["url"], "https://hotel-azur.fr/")
        self.assertEqual(norm["needs"][1]["url"], "")
        self.assertEqual(norm["sequence"][1]["day"], 5)

        no_raw = dict(raw, fit="no", score=2)
        norm_no = qualifier.normalize_result(no_raw, allowed_urls=set(), sequence_days=[0, 5, 12])
        self.assertEqual(norm_no["sequence"], [])

    def test_qualify_prospect_strips_think_tags(self):
        payload = {
            "fit": "maybe", "score": 6, "reason": "À voir.", "decision_maker": "",
            "summary_fr": "Agence WordPress.", "offer_angle": "Renfort WP.", "needs": [], "sequence": [],
        }
        fake_client = mock.Mock()
        fake_client.chat.return_value = f"<think>raisonnement interne</think>\n```json\n{json.dumps(payload)}\n```"
        res = qualifier.qualify_prospect(
            fake_client,
            {"name": "Studio X", "kind": "agency", "lang": "fr", "locale": "fr-FR", "audit": {}, "signals": {}},
            playbooks.DEFAULT_PLAYBOOK_BY_ID["agences-web"],
        )
        self.assertEqual(res["fit"], "maybe")
        self.assertEqual(res["score"], 6)


class StoreQueueAndServicePhase2Test(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "prospection.db"

    def tearDown(self):
        self.tmp.cleanup()

    def test_playbooks_crud_and_jobs_queue(self):
        store = ProspectStore(self.db_path)
        pbs = store.list_playbooks()
        self.assertGreaterEqual(len(pbs), 4)
        with self.assertRaises(ValueError):
            store.delete_playbook("agences-web")

        custom = store.save_playbook({"name": "Cliniques dentaires", "sector": "Santé", "offer_pitch": "RDV en ligne"})
        self.assertEqual(custom["id"], "cliniques-dentaires")
        self.assertFalse(custom["builtin"])
        store.save_playbook({"id": "agences-web", "name": "Agences custom", "offer_pitch": "Test"})
        self.assertEqual(store.get_playbook("agences-web")["name"], "Agences custom")
        reset = store.reset_playbook("agences-web")
        self.assertEqual(reset["name"], "Agences web & digitales")
        self.assertTrue(store.delete_playbook("cliniques-dentaires"))

        j1 = store.enqueue_job("qualify_batch", "Lot 1", {"limit": 5})
        j2 = store.enqueue_job("qualify_batch", "Lot 2", {"limit": 10})
        c1 = store.claim_next_job()
        self.assertEqual(c1["id"], j1["id"])
        self.assertEqual(store.pause_stale_jobs(), 1)
        self.assertEqual(store.cancel_job(j2["id"]), "cancelled")
        self.assertTrue(store.resume_job(j1["id"]))
        self.assertEqual(store.claim_next_job()["id"], j1["id"])

    def test_save_ai_preserves_edited_and_ordering(self):
        store = ProspectStore(self.db_path)
        ids, _ = store.add_candidates(
            [
                {"name": "Rejeté", "website": "https://a.fr/", "host_key": "a.fr", "email": "a@a.fr"},
                {"name": "Non analysé", "website": "https://b.fr/", "host_key": "b.fr", "email": "b@b.fr"},
                {"name": "Cible éditée", "website": "https://c.fr/", "host_key": "c.fr", "email": "c@c.fr"},
            ],
            trade="Hôtel", place="Lyon", campaign="Test", lang="fr", origin="csv",
        )
        for pid in ids:
            store.save_audit(pid, {"kind": "site", "opportunity": 8, "defects": [], "notes": [], "contacts": {"emails": []}})
        store.update(ids[2], {"message": "Mon texte manuel"})
        store.save_ai_result(ids[0], {"fit": "no", "score": 2, "reason": "Hors cible"}, playbook_id="hotellerie-tourisme")
        store.save_ai_result(ids[2], {"fit": "yes", "score": 9, "reason": "Top"}, playbook_id="hotellerie-tourisme", j0_subject="Sub IA", j0_body="Corps IA")

        self.assertEqual(store.get(ids[2])["message"], "Mon texte manuel")
        ordered = [r["name"] for r in store.list()]
        self.assertEqual(ordered, ["Cible éditée", "Non analysé", "Rejeté"])
        self.assertEqual(len(store.list(ai_filter="yes")), 1)
        self.assertEqual(len(store.list(ai_filter="no")), 1)
        self.assertEqual(len(store.list(ai_filter="pending")), 1)

    def test_qualify_batch_and_nightly(self):
        svc = ProspectionService(db_path=self.db_path, get_cfg=lambda: {"ai": {"enabled": True, "auto_start_engine": True}})
        ids, _ = svc.store.add_candidates(
            [
                {"name": "Hotel OK", "website": "https://ok.fr/", "host_key": "ok.fr", "email": "hi@ok.fr"},
                {"name": "Hotel BadMX", "website": "https://bad.fr/", "host_key": "bad.fr", "email": "hi@bad.fr"},
            ],
            trade="Hôtel", place="Nice", campaign="Nice", lang="fr", origin="csv", country="fr", locale="fr-FR",
        )
        svc.store.save_audit(ids[0], {"kind": "site", "opportunity": 5, "defects": [], "notes": [], "contacts": {"emails": ["hi@ok.fr"]}}, email_check={"status": "ok", "checked_at": "2026-12-16T10:00:00Z"})
        svc.store.save_audit(ids[1], {"kind": "site", "opportunity": 9, "defects": [], "notes": [], "contacts": {"emails": ["hi@bad.fr"]}}, email_check={"status": "no_mx", "checked_at": "2026-12-16T10:00:00Z"})

        fake_crawl = {"crawled_at": "2026-12-16T12:00:00Z", "pages": [{"role": "home", "url": "https://ok.fr/", "title": "Hotel OK", "headings": [], "excerpt": "Texte"}], "signals": [{"code": "no_direct_booking", "label": "Pas de résa", "polarity": "opportunity", "evidence": "Rien", "url": "https://ok.fr/"}], "tech": ["WordPress"], "contacts": {"emails": []}, "stats": {"pages_fetched": 1, "total_chars": 5}, "error": ""}
        fake_ai = {
            "fit": "yes", "score": 8, "reason": "Bon hôtel.", "decision_maker": "Luc",
            "summary_fr": "Hôtel à Nice.", "offer_angle": "Résa directe.",
            "needs": [{"title": "Résa directe", "detail": "Absent", "evidence": "Rien", "url": "https://ok.fr/"}],
            "sequence": [{"step": 1, "day": 0, "subject": "Objet IA", "body": "Bonjour Luc, j'ai visité le site de Hotel OK à Nice."}],
        }

        @contextmanager
        def _fake_session(*args, **kwargs):
            yield object(), "mock-llm"

        with mock.patch.object(crawler, "crawl_site", return_value=fake_crawl), \
             mock.patch.object(qualifier, "engine_session", _fake_session), \
             mock.patch.object(qualifier, "qualify_prospect", return_value=fake_ai):
            code, res = svc.handle("POST", "/api/prospection/qualify", {}, {"campaign": "Nice", "limit": 10})
            self.assertEqual(code, 200)
            for _ in range(60):
                if not svc.job["running"]:
                    break
                time.sleep(0.05)
        self.assertIn("1/1", svc.job["summary"])
        p0 = svc.store.get(ids[0])
        self.assertEqual(p0["ai_fit"], "yes")
        self.assertEqual(p0["subject"], "Objet IA")
        self.assertIn("Bonjour Luc", p0["message"])
        # Bad MX n'a pas été sélectionné
        self.assertEqual(svc.store.get(ids[1])["ai_status"], "")

        # Si LLMUnavailable, le crawl reste bien sauvegardé
        ids2, _ = svc.store.add_candidates([{"name": "Hotel 3", "website": "https://h3.fr/", "host_key": "h3.fr", "email": "hi@h3.fr"}], trade="Hôtel", place="Nice", campaign="Nice", lang="fr", origin="csv")
        svc.store.save_audit(ids2[0], {"kind": "site", "opportunity": 6, "defects": [], "notes": [], "contacts": {"emails": ["hi@h3.fr"]}}, email_check={"status": "ok", "checked_at": "2026-12-16T10:00:00Z"})
        @contextmanager
        def _fail_session(*args, **kwargs):
            raise LLMUnavailable("GPU occupé")
            yield  # pragma: no cover

        with mock.patch.object(crawler, "crawl_site", return_value=fake_crawl), \
             mock.patch.object(qualifier, "engine_session", _fail_session):
            nightly = svc.run_nightly_batch()
        self.assertIn("error", nightly)
        self.assertNotEqual(svc.store.get(ids2[0])["crawled_at"], "")

        # Désactivation de la routine nocturne
        svc.store.set_settings({"nightly_enabled": "0"})
        self.assertEqual(svc.run_nightly_batch(), {"skipped": True, "reason": "disabled"})

    def test_auto_qualify_after_search(self):
        svc = ProspectionService(db_path=self.db_path)
        ids, _ = svc.store.add_candidates(
            [{"name": "Hôtel Test", "website": "https://ht.fr/", "host_key": "ht.fr", "email": "hi@ht.fr"}],
            trade="Hôtel", place="Annecy", campaign="Annecy", lang="fr", origin="csv",
        )
        svc.store.save_audit(ids[0], {"kind": "site", "opportunity": 6, "defects": [], "notes": [], "contacts": {"emails": ["hi@ht.fr"]}}, email_check={"status": "ok", "checked_at": "2026-12-16T10:00:00Z"})

        with mock.patch.object(svc, "enqueue_qualify", wraps=lambda **kw: svc.store.enqueue_job("qualify_batch", "auto", kw)) as spy:
            self.assertEqual(svc._maybe_enqueue_auto_qualify("Annecy", 0), "")
            self.assertEqual(spy.call_count, 0)
            note = svc._maybe_enqueue_auto_qualify("Annecy", 1)
            self.assertIn("mise en file", note)
            self.assertEqual(spy.call_count, 1)
            # Déduplication si déjà en attente pour la même campagne
            note2 = svc._maybe_enqueue_auto_qualify("Annecy", 1)
            self.assertIn("déjà en file", note2)
            self.assertEqual(spy.call_count, 1)
            # Désactivé
            svc.store.set_settings({"auto_qualify_after_search": "0"})
            self.assertEqual(svc._maybe_enqueue_auto_qualify("Annecy", 1), "")
            self.assertEqual(spy.call_count, 1)
