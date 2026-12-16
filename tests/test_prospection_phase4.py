"""Tests unitaires de la Phase 4 Prospection (NAF FR généralisé, Google Places, Portugal RNET, SIT Québec).

Lancer depuis la racine : python -m unittest discover -s tests
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from leadradar.prospection import agencies, places, portugal_rnt, quebec_sit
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
