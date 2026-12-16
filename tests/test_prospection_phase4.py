"""Tests unitaires de la Phase 4 Prospection (NAF FR généralisé, Google Places, Portugal RNET, SIT Québec).

Lancer depuis la racine : python -m unittest discover -s tests
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from leadradar.prospection import agencies, audit, places, playbooks, portugal_rnt, qualifier, quebec_sit
from leadradar.prospection.service import ProspectionService
from leadradar.prospection.store import ProspectStore


class NafGeneralizationTest(unittest.TestCase):
    def test_parse_naf_codes(self):
        self.assertEqual(agencies.parse_naf_codes("47.91A, 4791b ; 11.02A"), ["47.91A", "47.91B", "11.02A"])
        with self.assertRaises(ValueError):
            agencies.parse_naf_codes("INVALID")
        with self.assertRaises(ValueError):
            agencies.parse_naf_codes("")

    def test_presets_have_valid_codes(self):
        self.assertIn("ecommerce", agencies.NAF_PRESET_BY_ID)
        self.assertIn("viticole", agencies.NAF_PRESET_BY_ID)
        self.assertIn("hotellerie", agencies.NAF_PRESET_BY_ID)
        for pr in agencies.NAF_PRESETS:
            parsed = agencies.parse_naf_codes(",".join(pr["codes"]))
            self.assertEqual(parsed, pr["codes"])


class GooglePlacesTest(unittest.TestCase):
    def test_parse_places_filters_closed_and_detects_locale(self):
        raw = [
            {
                "id": "p1",
                "displayName": {"text": "Hôtel du Lac"},
                "websiteUri": "https://www.hotel-lac.ch/",
                "internationalPhoneNumber": "+41 22 000 00 00",
                "formattedAddress": "Rue du Lac 1, Genève, Suisse",
                "businessStatus": "OPERATIONAL",
                "rating": 4.6,
                "userRatingCount": 210,
                "googleMapsUri": "https://maps.google.com/?cid=1",
                "addressComponents": [
                    {"types": ["locality"], "longText": "Genève"},
                    {"types": ["administrative_area_level_1"], "shortText": "GE", "longText": "Genève"},
                    {"types": ["country"], "shortText": "CH"},
                ],
            },
            {
                "id": "p2",
                "displayName": {"text": "Ancien Hôtel Fermé"},
                "websiteUri": "https://ferme.ch/",
                "businessStatus": "CLOSED_PERMANENTLY",
            },
            {
                "id": "p3",
                "displayName": {"text": "Zurich Studio"},
                "websiteUri": "https://zurich-studio.ch/",
                "businessStatus": "OPERATIONAL",
                "addressComponents": [
                    {"types": ["administrative_area_level_1"], "shortText": "ZH", "longText": "Zürich"},
                    {"types": ["country"], "shortText": "CH"},
                ],
            },
            {
                "id": "p4",
                "displayName": {"text": "Sans Site"},
                "businessStatus": "OPERATIONAL",
                "addressComponents": [{"types": ["country"], "shortText": "CL"}],
            },
        ]
        items = places.parse_places_response(raw, include_no_site=False)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["locale"], "fr-CH")
        self.assertEqual(items[0]["country"], "ch")
        self.assertIn("4,6/5", items[0]["notes"])
        self.assertEqual(items[1]["locale"], "en")

        with_empty = places.parse_places_response(raw, include_no_site=True)
        self.assertEqual(len(with_empty), 3)
        self.assertEqual(with_empty[2]["locale"], "es-LATAM")

    def test_api_key_masked_in_store(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ProspectStore(Path(tmp) / "p.db")
            self.assertFalse(store.get_settings()["google_places_key_set"])
            store.set_settings({"google_places_api_key": "AIza-fake-test-key"})
            safe = store.get_settings()
            self.assertTrue(safe["google_places_key_set"])
            self.assertEqual(safe["google_places_api_key"], "")
            self.assertEqual(store.get_google_places_key(), "AIza-fake-test-key")
            # Champ vide ne l'efface pas
            store.set_settings({"google_places_api_key": ""})
            self.assertEqual(store.get_google_places_key(), "AIza-fake-test-key")


class PortugalAndQuebecRegistriesTest(unittest.TestCase):
    def test_portugal_rnt_parse_and_chain_filter(self):
        csv_text = (
            "\ufeffNrRNET,Denominacao,TipologiaET,Website,Email,Endereco,CodigoPostal,LocalidadeCP,Concelho,Distrito\n"
            "100,Casa da Vila,CasaDeCampo,https://www.casadavila.pt/,geral@casadavila.pt,Rua 1,7000,Évora,Évora,Évora\n"
            "101,Chain 1,Hotel,https://bigchain.pt/,a@bigchain.pt,R1,7000,Évora,Évora,Évora\n"
            "102,Chain 2,Hotel,https://bigchain.pt/,b@bigchain.pt,R2,1000,Lisboa,Lisboa,Lisboa\n"
            "103,Chain 3,Hotel,https://bigchain.pt/,c@bigchain.pt,R3,4000,Porto,Porto,Porto\n"
            "104,Camping Sol,Parque de Campismo,https://campingsol.pt/,info@campingsol.pt,R4,7000,Évora,Évora,Évora\n"
        )
        hotels = portugal_rnt.parse_rows(csv_text, "hotel", "Evora")
        self.assertEqual(len(hotels), 1)
        self.assertEqual(hotels[0]["email"], "geral@casadavila.pt")
        self.assertEqual(hotels[0]["locale"], "pt-PT")
        self.assertEqual(hotels[0]["playbook_id"], "hotellerie-tourisme")

        camps = portugal_rnt.parse_rows(csv_text, "camping", "Evora")
        self.assertEqual(len(camps), 1)
        self.assertEqual(camps[0]["host_key"], "campingsol.pt")

    def test_quebec_sit_parse(self):
        csv_text = (
            "\ufeffIdentifiantUnique;NomEtablissement;Municipalite;MRC;RegionTouristique;NumeroVoie;CodePostal;TelephonePrincipal;SiteInternet;Courriel\n"
            '"H1";"HÔTEL DU FJORD";"Saguenay";"Saguenay";"Saguenay–Lac-Saint-Jean";"10 rue Principale";"G7H1A1";"418 555-1234";"https://hotelfjord.ca";"info@hotelfjord.ca"\n'
            '"H2";"AUBERGE MAGOG";"Magog";"Memphrémagog";"Cantons-de-l\'Est";"20 rue Merry";"J1X2E8";"819 555-0000";"https://aubergemagog.ca";"bonjour@aubergemagog.ca"\n'
        )
        rows = quebec_sit.parse_rows(csv_text, "Magog", source_url="https://www.donneesquebec.ca/test")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["locale"], "fr-CA")
        self.assertEqual(rows[0]["country"], "ca")
        self.assertEqual(rows[0]["email"], "bonjour@aubergemagog.ca")
        self.assertEqual(rows[0]["source_url"], "https://www.donneesquebec.ca/test")


class AgencyRoutingAndPromptTest(unittest.TestCase):
    def test_places_agency_uses_agency_qualify_not_audit_site(self):
        with tempfile.TemporaryDirectory() as td:
            svc = ProspectionService(db_path=Path(td) / "test.db")
            try:
                ids, _ = svc.store.add_candidates(
                    [{
                        "name": "Atelier Leman",
                        "website": "https://atelier-leman.example/",
                        "host_key": "atelier-leman.example",
                        "playbook_id": "agences-web",
                        "country": "ch",
                        "locale": "fr-FR",
                    }],
                    trade="agence web",
                    place="Genève",
                    campaign="Places · agence web Genève",
                    lang="fr",
                    origin=places.ORIGIN,
                )
                fake_res = {
                    "url": "https://atelier-leman.example/",
                    "final_url": "https://atelier-leman.example/",
                    "host": "atelier-leman.example",
                    "kind": "agency",
                    "opportunity": 7,
                    "defects": [],
                    "notes": [],
                    "contacts": {"emails": ["hello@atelier-leman.example"]},
                    "agency": {"specialties": ["WordPress"], "own_cms": "WordPress", "site_name": "ShouldNotOverwrite"},
                }
                with mock.patch.object(agencies, "qualify", return_value=fake_res) as q_spy, \
                     mock.patch.object(audit, "audit_site", side_effect=AssertionError("audit_site must not run for agences-web")), \
                     mock.patch("leadradar.prospection.deliverability.check_email_mx", return_value={"status": "ok"}):
                    audited, ready = svc._audit_many(ids)
                self.assertEqual((audited, ready), (1, 1))
                self.assertEqual(q_spy.call_count, 1)
                saved = svc.store.get(ids[0])
                self.assertEqual(saved["kind"], "agency")
                self.assertEqual(saved["defects"], [])
                self.assertEqual(saved["name"], "Atelier Leman")
            finally:
                svc.stop()
                if svc._worker_thread:
                    svc._worker_thread.join(timeout=3)

    def test_agency_qualify_recognizes_english_agency(self):
        pg = audit._Page()
        pg.final_url = "https://alpine-digital.example/"
        pg.status = 200
        pg.html = (
            "<html lang='en'><head><title>Alpine Digital — Web Agency</title></head>"
            "<body><h1>Custom website development and online store</h1>"
            "<p>We build WordPress and Shopify projects. <a href='mailto:hi@alpine-digital.example'>hi@alpine-digital.example</a></p>"
            "<a href='/careers'>Join us</a></body></html>"
        )
        with mock.patch.object(audit, "fetch_page", return_value=pg):
            res = agencies.qualify("https://alpine-digital.example/")
        self.assertEqual(res["kind"], "agency")
        self.assertEqual(res["defects"], [])
        self.assertGreaterEqual(res["opportunity"], 5)
        self.assertIn("WordPress", res["agency"]["specialties"])

    def test_agency_prompt_hides_defects_and_negative_signals(self):
        pb = playbooks.DEFAULT_PLAYBOOK_BY_ID["agences-web"]
        prospect = {
            "name": "Atelier Leman",
            "website": "https://atelier-leman.example/",
            "kind": "site",
            "lang": "fr",
            "country": "ch",
            "defects": [{"severity": 3, "label": "WordPress ancien", "detail": "WordPress 6.5 vs 7.2"}],
            "signals": {
                "signals": [
                    {"code": "no_schema", "polarity": "info", "label": "Pas de Schema.org", "evidence": "absent", "url": ""},
                    {"code": "recruit_page", "polarity": "opportunity", "label": "Page recrutement", "evidence": "/jobs", "url": "https://atelier-leman.example/jobs"},
                ],
                "tech": ["WordPress"],
                "pages": [],
            },
            "audit": {"agency": {"specialties": ["WordPress", "WPML"], "own_cms": "WordPress"}},
        }
        system, user = qualifier.build_prompts(prospect, pb, locale="fr-FR", profile=("x" * 500) + " Références agences suisses : AlphaTest.")
        self.assertIn("MODE AGENCE", system)
        self.assertIn("temps plein", system)
        self.assertIn("AlphaTest", user)
        self.assertNotIn("Défauts techniques", user)
        self.assertNotIn("WordPress ancien", user)
        self.assertNotIn("Pas de Schema.org", user)
        self.assertIn("Page recrutement", user)
        self.assertNotIn("SIREN ?", user)

    def test_short_brand_name_strips_seo_suffixes(self):
        self.assertEqual(
            qualifier._short_brand_name("ABiL MEDiAS - Agence communication - Création site internet - Stratégies en communication"),
            "ABiL MEDiAS",
        )
        self.assertEqual(qualifier._short_brand_name("Création de site internet Genève | Helveit"), "Helveit")
        self.assertEqual(qualifier._short_brand_name("Agence web Genève - Pixelium.ch"), "Pixelium.ch")
        self.assertEqual(qualifier._short_brand_name("Swiss Tomato"), "Swiss Tomato")

    def test_extract_contacts_filters_placeholders_and_glued_emails(self):
        html = (
            "<html><body>"
            '<input type="email" placeholder="marie@votre-entreprise.ch" />'
            "<p>Exemple : utilisateur@domaine.com</p>"
            "<p>prendrerendezvousavecvincentlehmannsoleildigital@soleil-digital.ch</p>"
            "<p>Contact : hello@holographisme.com</p>"
            "<p>Tiers : info@partenaire-externe.ch</p>"
            "</body></html>"
        )
        c = audit.extract_contacts(html, "https://www.holographisme.com/contact")
        self.assertEqual(c["emails"], ["hello@holographisme.com", "info@partenaire-externe.ch"])


class ScopeAndMetaTest(unittest.TestCase):
    def test_meta_exposes_is_agency_and_reuses_analyzer_cache(self):
        fake_analyzer = mock.Mock()
        fake_analyzer._is_live_ready_cached.return_value = True
        with tempfile.TemporaryDirectory() as td:
            svc = ProspectionService(
                get_cfg=lambda: {"ai": {"enabled": True, "url": "http://127.0.0.1:8081/v1"}},
                db_path=Path(td) / "p.db",
                analyzer=fake_analyzer,
            )
            try:
                with mock.patch.object(svc, "_ai_client", side_effect=AssertionError("should use analyzer cache")):
                    code, meta = svc.handle("GET", "/api/prospection/meta", {}, {})
                self.assertEqual(code, 200)
                self.assertTrue(meta["ai_available"])
                fake_analyzer._is_live_ready_cached.assert_called_once()
                by_id = {p["id"]: p for p in meta["naf_presets"]}
                self.assertTrue(by_id["agences"]["is_agency"])
                self.assertFalse(by_id["ecommerce"]["is_agency"])
            finally:
                svc.stop()

    def test_start_urls_and_csv_tag_agency_playbook(self):
        with tempfile.TemporaryDirectory() as td:
            svc = ProspectionService(db_path=Path(td) / "p.db")
            try:
                with mock.patch.object(svc, "_start", side_effect=lambda label, work, **kw: (work(), True)[1]):
                    with mock.patch.object(svc, "_audit_many", return_value=(1, 0)):
                        svc.start_urls("Agence Alpha ; alpha.example.com", label="Liste agences", playbook_id="agences-web")
                        svc.start_csv("nom;site\nStudio Beta;beta.example.com", label="CSV agences", run_audit=False, playbook_id="agences-web")
                ag_rows = svc.store.list(scope="agencies")
                site_rows = svc.store.list(scope="sites")
                self.assertEqual({r["name"] for r in ag_rows}, {"Agence Alpha", "Studio Beta"})
                self.assertEqual(site_rows, [])
                self.assertTrue(all(r["playbook_id"] == "agences-web" for r in ag_rows))
                self.assertEqual({s["label"] for s in svc.list_searches(scope="agencies")}, {"Liste agences", "CSV agences"})
            finally:
                svc.stop()
