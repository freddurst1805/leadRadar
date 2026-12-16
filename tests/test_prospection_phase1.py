"""Tests unitaires de la Phase 1 Prospection (hygiène, dédoublonnage, locales, CSV, garde-fous).

Lancer depuis la racine : python -m unittest discover -s tests
"""
from __future__ import annotations

import sqlite3
import struct
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from leadradar.prospection import deliverability, finder, messages
from leadradar.prospection.service import ProspectionService
from leadradar.prospection.store import ProspectStore


def _build_dns_mx_packet(txid: int, rcode: int, qname: str, exchanges: list[tuple[int, str]] | None = None) -> bytes:
    """Construit une réponse DNS RFC 1035 minimale pour tester `_parse_mx_response` hors-ligne."""
    def enc(name: str) -> bytes:
        if not name:
            return b"\x00"
        return b"".join(bytes([len(p)]) + p.encode("ascii") for p in name.split(".")) + b"\x00"

    answers = exchanges or []
    flags = 0x8180 | (rcode & 0x0F)
    header = struct.pack("!HHHHHH", txid, flags, 1, len(answers), 0, 0)
    question = enc(qname) + struct.pack("!HH", 15, 1)
    body = bytearray()
    for pref, ex in answers:
        rdata = struct.pack("!H", pref) + enc(ex)
        # Pointeur de compression vers le nom de la question (offset 12)
        body += b"\xc0\x0c" + struct.pack("!HHIH", 15, 1, 300, len(rdata)) + rdata
    return header + question + bytes(body)


class DeliverabilityTest(unittest.TestCase):
    def test_normalize_email_and_domain(self):
        self.assertEqual(deliverability.normalize_email("  MAILTO:Contact@Exemple.FR?subject=hi  "), "contact@exemple.fr")
        self.assertEqual(deliverability.normalize_email("invalid..dot@exemple.fr"), "")
        self.assertEqual(deliverability.normalize_email("pas-un-mail"), "")
        self.assertEqual(deliverability.normalize_domain("https://www.Exemple.fr/contact"), "exemple.fr")
        self.assertEqual(deliverability.normalize_domain("www.hotel.com.br"), "hotel.com.br")
        self.assertTrue(deliverability.is_free_mail("gmail.com"))
        self.assertFalse(deliverability.is_free_mail("example-studio.com"))
        self.assertTrue(deliverability.is_disposable("mailinator.com"))

    def test_parse_mx_response_ok_null_and_nxdomain(self):
        pkt = _build_dns_mx_packet(0x1234, 0, "exemple.fr", [(20, "mx2.exemple.fr"), (10, "mx1.exemple.fr")])
        rcode, recs = deliverability._parse_mx_response(pkt, 0x1234)
        self.assertEqual(rcode, 0)
        self.assertEqual(recs, [(10, "mx1.exemple.fr"), (20, "mx2.exemple.fr")])

        null_pkt = _build_dns_mx_packet(0x2222, 0, "nomail.fr", [(0, "")])
        rcode, recs = deliverability._parse_mx_response(null_pkt, 0x2222)
        self.assertEqual(rcode, 0)
        self.assertEqual(recs, [(0, "")])

        nx_pkt = _build_dns_mx_packet(0x3333, 3, "inexistant.invalid", [])
        rcode, recs = deliverability._parse_mx_response(nx_pkt, 0x3333)
        self.assertEqual(rcode, 3)
        self.assertEqual(recs, [])

    def test_check_email_mx_with_resolver(self):
        bad = deliverability.check_email_mx("not-an-email")
        self.assertEqual(bad["status"], "invalid")
        disp = deliverability.check_email_mx("test@yopmail.com")
        self.assertEqual(disp["status"], "disposable")
        ok = deliverability.check_email_mx(
            "contact@agence.fr",
            resolver=lambda d: ("ok", ["mx.agence.fr"], "OK"),
        )
        self.assertEqual(ok["status"], "ok")
        self.assertFalse(ok["free"])
        no_mx = deliverability.check_email_mx(
            "contact@mort.fr",
            resolver=lambda d: ("no_mx", [], "NXDOMAIN"),
        )
        self.assertEqual(no_mx["status"], "no_mx")

    def test_detect_alternate_domain_guardrail(self):
        # Site sain -> rien
        self.assertIsNone(deliverability.detect_alternate_domain("agence.fr", "site", [], ["contact@agence.fr"], "https://agence.fr/"))
        # Redirection vers un autre domaine propre
        w_redir = deliverability.detect_alternate_domain("ancien.fr", "site", [], [], "https://www.nouveau.fr/")
        self.assertEqual(w_redir["kind"], "redirect")
        self.assertEqual(w_redir["candidate_domain"], "nouveau.fr")
        # Sous-domaine -> pas une alerte
        self.assertIsNone(deliverability.detect_alternate_domain("agence.fr", "site", [], [], "https://shop.agence.fr/"))
        # Site mort + e-mail sur un autre domaine pro
        w_mail = deliverability.detect_alternate_domain(
            "barracudaresort.com", "dead", [{"code": "unreachable"}], ["reservas@barracudaecoresort.com"]
        )
        self.assertEqual(w_mail["kind"], "email_domain")
        self.assertEqual(w_mail["candidate_domain"], "barracudaecoresort.com")
        # Cas Barracuda avec Gmail -> invite à vérifier sur Google
        w_google = deliverability.detect_alternate_domain(
            "barracudaresort.com", "dead", [{"code": "unreachable"}], ["barracudaresort@gmail.com"]
        )
        self.assertEqual(w_google["kind"], "check_google")
        self.assertEqual(w_google["candidate_domain"], "")
        # Page plateforme -> ignoré
        self.assertIsNone(deliverability.detect_alternate_domain("facebook.com", "presence_only", [], []))


class LocalesAndCsvTest(unittest.TestCase):
    def test_message_locale_variants_and_swiss_cantons(self):
        self.assertEqual(finder.message_locale("fr"), ("fr", "fr-FR"))
        self.assertEqual(finder.message_locale("ch", "GE"), ("fr", "fr-CH"))
        self.assertEqual(finder.message_locale("ch", "vd"), ("fr", "fr-CH"))
        self.assertEqual(finder.message_locale("ch", "VS"), ("fr", "fr-CH"))
        self.assertEqual(finder.message_locale("ch", "ZH"), ("en", "en"))
        self.assertEqual(finder.message_locale("ch", "BE"), ("en", "en"))
        self.assertEqual(finder.message_locale("ch", "TI"), ("en", "en"))
        self.assertEqual(finder.message_locale("be", "WAL"), ("fr", "fr-BE"))
        self.assertEqual(finder.message_locale("be", "BRU"), ("fr", "fr-BE"))
        self.assertEqual(finder.message_locale("be", "VLG"), ("en", "en"))
        self.assertEqual(finder.message_locale("ca", "QC"), ("fr", "fr-CA"))
        self.assertEqual(finder.message_locale("ca", "ON"), ("en", "en"))
        self.assertEqual(finder.message_locale("br"), ("pt", "pt-BR"))
        self.assertEqual(finder.message_locale("pt"), ("pt", "pt-PT"))
        self.assertEqual(finder.message_locale("es"), ("es", "es-ES"))
        self.assertEqual(finder.message_locale("cl"), ("es", "es-LATAM"))
        self.assertEqual(finder.message_locale("ar"), ("es", "es-LATAM"))

    def test_messages_regional_overrides(self):
        p = {
            "name": "Hotel Sol",
            "kind": "site",
            "defects": [{"code": "not_mobile", "severity": 3, "label": "Mobile", "params": {}}],
            "audit": {},
        }
        pt_br = messages.template_message(p, "pt", locale="pt-BR")
        pt_pt = messages.template_message(p, "pt", locale="pt-PT")
        self.assertIn("celular", pt_br)
        self.assertIn("telemóvel", pt_pt)
        self.assertIn("vosso site", messages.subject_line(p, "pt", locale="pt-PT"))
        self.assertIn("site de vocês", messages.subject_line(p, "pt", locale="pt-BR"))

        es_es = messages.template_message(p, "es", locale="es-ES")
        es_la = messages.template_message(p, "es", locale="es-LATAM")
        self.assertIn("móviles", es_es)
        self.assertIn("celulares", es_la)

        ag = {"name": "Studio Nord", "kind": "agency", "audit": {"agency": {"specialties": ["WordPress"]}}}
        qc = messages.template_message(ag, "fr", locale="fr-CA")
        self.assertIn("Québec", qc)
        self.assertNotIn("européennes", qc)

    def test_parse_csv_semicolon_bom_and_dedup(self):
        raw = (
            "\ufeffNom;Site Web;E-mail;Ville;Pays;Canton;Source\n"
            "Hôtel Léman;www.hotel-leman.ch;info@hotel-leman.ch;Genève;Suisse;GE;https://annuaire.ch/1\n"
            "Hôtel Léman Doublon;hotel-leman-2.ch;INFO@HOTEL-LEMAN.CH;Genève;Suisse;GE;\n"
            "Zurich Hotel;zurich-hotel.ch;hi@zurich-hotel.ch;Zurich;Suisse;ZH;\n"
            "Sans Site;;contact@sans-site.pt;Porto;Portugal;;\n"
            "Incomplet;;;;;;\n"
            "Agence Montréal;agence-mtl.ca;allo@agence-mtl.ca;Montréal;Québec;;\n"
        )
        items, skipped = finder.parse_csv(raw)
        self.assertEqual(len(items), 4)
        self.assertEqual(skipped, 2)
        self.assertEqual(items[0]["locale"], "fr-CH")
        self.assertEqual(items[0]["source_url"], "https://annuaire.ch/1")
        self.assertEqual(items[1]["locale"], "en")
        self.assertEqual(items[2]["locale"], "pt-PT")
        self.assertEqual(items[2]["website"], "")
        self.assertEqual(items[3]["locale"], "fr-CA")


class StoreAndServicePhase1Test(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "prospection.db"

    def tearDown(self):
        self.tmp.cleanup()

    def test_migration_on_legacy_schema(self):
        conn = sqlite3.connect(self.db_path)
        try:
            conn.executescript(
                """
                CREATE TABLE prospects (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, website TEXT NOT NULL DEFAULT '',
                    host_key TEXT NOT NULL DEFAULT '', trade TEXT NOT NULL DEFAULT '', place TEXT NOT NULL DEFAULT '',
                    campaign TEXT NOT NULL DEFAULT '', lang TEXT NOT NULL DEFAULT 'fr', origin TEXT NOT NULL DEFAULT 'manual',
                    osm_ref TEXT NOT NULL DEFAULT '', phone TEXT NOT NULL DEFAULT '', email TEXT NOT NULL DEFAULT '',
                    address TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT 'pending', opportunity INTEGER NOT NULL DEFAULT 0,
                    defects_json TEXT NOT NULL DEFAULT '[]', audit_json TEXT NOT NULL DEFAULT '{}', audited_at TEXT NOT NULL DEFAULT '',
                    message TEXT NOT NULL DEFAULT '', message_engine TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'new',
                    notes TEXT NOT NULL DEFAULT '', follow_up_date TEXT NOT NULL DEFAULT '', contacted_at TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                INSERT INTO prospects (id, name, email, origin, lang, created_at, updated_at)
                VALUES ('0000000000000001', 'Pousada', 'Reservas@Pousada.com.br', 'cadastur', 'pt', '2026-12-14T10:00:00Z', '2026-12-14T10:00:00Z');
                INSERT INTO prospects (id, name, email, origin, lang, created_at, updated_at)
                VALUES ('0000000000000002', 'Agence', 'contact@agence.fr', 'registre-agences', 'fr', '2026-12-15T10:00:00Z', '2026-12-15T10:00:00Z');
                """
            )
            conn.commit()
        finally:
            conn.close()
        store = ProspectStore(self.db_path)
        p1 = store.get("0000000000000001")
        p2 = store.get("0000000000000002")
        self.assertEqual(p1["email_norm"], "reservas@pousada.com.br")
        self.assertEqual(p1["collected_at"], "2026-12-14T10:00:00Z")
        self.assertEqual(p1["country"], "br")
        self.assertEqual(p1["locale"], "pt-BR")
        self.assertEqual(p2["country"], "fr")
        self.assertEqual(p2["locale"], "fr-FR")

    def test_dedup_suppression_audit_and_swap(self):
        store = ProspectStore(self.db_path)
        store.add_suppression("STOP@Blocked.fr", reason="opt_out")
        store.add_suppression("https://www.no-contact.com/", reason="manual")

        ids, n = store.add_candidates(
            [
                {"name": "A", "website": "https://a.fr/", "host_key": "a.fr", "email": "shared@group.fr"},
                {"name": "B dup email", "website": "https://b.fr/", "host_key": "b.fr", "email": "SHARED@group.fr"},
                {"name": "C blocked email", "website": "https://c.fr/", "host_key": "c.fr", "email": "stop@blocked.fr"},
                {"name": "D blocked domain", "website": "https://no-contact.com/", "host_key": "no-contact.com", "email": "hi@no-contact.com"},
            ],
            trade="Hôtel", place="Lyon", campaign="Test", lang="fr", origin="csv", country="fr", locale="fr-FR",
        )
        self.assertEqual(n, 1)
        self.assertEqual(len(ids), 1)
        self.assertEqual(store.last_add_stats, {"new": 1, "existing": 0, "dup_email": 1, "suppressed": 2})

        # Un deuxième prospect sans e-mail au départ, puis l'audit découvre l'e-mail partagé
        ids2, _ = store.add_candidates(
            [{"name": "E sans mail", "website": "https://e.fr/", "host_key": "e.fr"}],
            trade="Hôtel", place="Lyon", campaign="Test", lang="fr", origin="osm",
        )
        store.save_audit(
            ids2[0],
            {
                "kind": "site", "opportunity": 6, "defects": [], "notes": [],
                "contacts": {"emails": ["shared@group.fr"], "email_source_url": "https://e.fr/contact"},
                "final_url": "https://e.fr/",
            },
            email_check={"status": "ok", "checked_at": "2026-12-16T12:00:00Z"},
            domain_warning={"kind": "check_google", "reason": "Vérifier", "candidate_domain": "", "candidate_url": "", "from_email": ""},
        )
        pe = store.get(ids2[0])
        self.assertEqual(pe["source_url"], "https://e.fr/contact")
        self.assertEqual(pe["email_status"], "ok")
        self.assertEqual(len(pe["duplicate_emails"]), 1)
        self.assertTrue(any("Même adresse e-mail" in note for note in pe["audit"]["notes"]))
        self.assertEqual(len(store.list(email_filter="dup")), 2)

        # Ajout d'exclusion sur un prospect déjà en statut "replied" : statut conservé, email marqué suppressed
        store.update(ids[0], {"status": "replied"})
        store.add_suppression("shared@group.fr", reason="opt_out")
        self.assertEqual(store.get(ids[0])["status"], "replied")
        self.assertEqual(store.get(ids[0])["email_status"], "suppressed")
        self.assertEqual(store.get(ids2[0])["status"], "dropped")

        # Retrait de l'exclusion réinitialise email_status
        self.assertTrue(store.remove_suppression("shared@group.fr"))
        self.assertEqual(store.get(ids[0])["email_status"], "")

        # Remplacement de domaine
        swapped = store.swap_website(ids2[0], "https://e-nouveau.fr/")
        self.assertEqual(swapped["host_key"], "e-nouveau.fr")
        self.assertEqual(swapped["kind"], "pending")
        self.assertIsNone(swapped["domain_warning"])

    def test_service_csv_and_suppression_routes(self):
        svc = ProspectionService(db_path=self.db_path)
        code, meta = svc.handle("GET", "/api/prospection/meta", {}, {})
        self.assertEqual(code, 200)
        self.assertTrue(any(l["id"] == "pt-PT" for l in meta["locales"]))

        csv_text = "nom,site,email,pays\nCasa Lisboa,casa-lisboa.pt,ola@casa-lisboa.pt,Portugal\n"
        with mock.patch.object(deliverability, "check_email_mx", return_value={"status": "ok", "checked_at": "2026-12-16T12:00:00Z", "detail": "OK"}):
            code, res = svc.handle("POST", "/api/prospection/csv", {}, {"text": csv_text, "label": "Lisbonne", "audit": False})
            self.assertEqual(code, 200)
            self.assertTrue(res["started"])
            for _ in range(50):
                if not svc.job["running"]:
                    break
                time.sleep(0.05)
        self.assertIn("1 nouveau", svc.job["summary"])
        _, lst = svc.handle("GET", "/api/prospection/prospects", {"email": ["ok"]}, {})
        self.assertEqual(lst["total"], 1)
        pid = lst["prospects"][0]["id"]
        self.assertEqual(lst["prospects"][0]["locale"], "pt-PT")

        code, built = svc.handle("POST", f"/api/prospection/prospects/{pid}/message", {}, {"engine": "template", "locale": "pt-PT"})
        self.assertEqual(code, 200)
        self.assertEqual(built["locale"], "pt-PT")
