"""Tests unitaires de la Phase 3 Prospection (séquences, fuseaux, MIME, IMAP classification, garde-fous).

Lancer depuis la racine : python -m unittest discover -s tests
"""
from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from leadradar.prospection import mailer
from leadradar.prospection.service import ProspectionService
from leadradar.prospection.store import ProspectStore


class TimezoneAndMimeTest(unittest.TestCase):
    def test_tz_offsets_and_business_hours_without_tzdata(self):
        # 16 déc 2026 (hiver UE, été Chili, pas de DST Brésil)
        winter = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)
        self.assertEqual(mailer.tz_offset_hours("fr", "fr-FR", winter), 1)
        self.assertEqual(mailer.tz_offset_hours("ch", "fr-CH", winter), 1)
        self.assertEqual(mailer.tz_offset_hours("pt", "pt-PT", winter), 0)
        self.assertEqual(mailer.tz_offset_hours("br", "pt-BR", winter), -3)
        self.assertEqual(mailer.tz_offset_hours("cl", "es-LATAM", winter), -3)
        self.assertEqual(mailer.tz_offset_hours("ca", "fr-CA", winter), -5)

        # 15 juil 2026 (été UE, hiver Chili)
        summer = datetime(2026, 7, 15, 10, 0, tzinfo=timezone.utc)
        self.assertEqual(mailer.tz_offset_hours("fr", "fr-FR", summer), 2)
        self.assertEqual(mailer.tz_offset_hours("pt", "pt-PT", summer), 1)
        self.assertEqual(mailer.tz_offset_hours("cl", "es-LATAM", summer), -4)
        self.assertEqual(mailer.tz_offset_hours("ca", "fr-CA", summer), -4)

        # Mercredi 16 déc 10:00 UTC -> 11:00 Paris (OK), 05:00 Montréal (KO)
        self.assertTrue(mailer.is_business_hours("fr", "fr-FR", winter))
        self.assertFalse(mailer.is_business_hours("ca", "fr-CA", winter))

        # Samedi -> reporté à lundi 09:00 local (08:00 UTC en hiver Paris)
        sat = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
        slot = mailer.next_business_slot("fr", "fr-FR", sat, hour_start=9, hour_end=17, weekdays_only=True)
        self.assertEqual(slot, datetime(2026, 12, 21, 8, 0, tzinfo=timezone.utc))

    def test_build_email_message_and_threading(self):
        msg = mailer.build_email_message(
            from_name="Alex Martin",
            from_email="alex@example-studio.com",
            to_email="contact@agence.fr",
            subject="Renfort WordPress",
            body="Bonjour,\nTest.",
            in_reply_to="<abc@example-studio.com>",
        )
        self.assertIn("example-studio.com", msg["Message-ID"])
        self.assertEqual(msg["In-Reply-To"], "<abc@example-studio.com>")
        self.assertEqual(msg["References"], "<abc@example-studio.com>")
        self.assertEqual(msg.get_content_type(), "text/plain")


class InboundClassificationTest(unittest.TestCase):
    def test_bounce_ooo_optout_and_reply(self):
        known_e = {"contact@agence.fr", "mort@inexistant.fr"}
        known_m = {"orig-123@example-studio.com"}

        # Rebond DSN
        ev = mailer.classify_inbound(
            sender="MAILER-DAEMON@mail.example-host.net",
            subject="Mail delivery failed: returning message to sender",
            body="Final-Recipient: rfc822; mort@inexistant.fr\n550 User unknown",
            known_emails=known_e, known_msgids=known_m,
        )
        self.assertEqual(ev["kind"], "bounced")
        self.assertEqual(ev["email"], "mort@inexistant.fr")

        # Absence (OOO) ignorée
        self.assertIsNone(mailer.classify_inbound(
            sender="contact@agence.fr",
            subject="Réponse automatique : Absent du bureau",
            body="Je suis en congés.",
            auto_submitted="auto-replied",
            known_emails=known_e, known_msgids=known_m,
        ))

        # Réponse courte « non » -> opt-out
        ev_opt = mailer.classify_inbound(
            sender="contact@agence.fr",
            subject="Re: Renfort WordPress",
            body="Non merci.\n\nLe 16/12/2026 à 09:00, Alex a écrit :\n> Bonjour...",
            known_emails=known_e, known_msgids=known_m,
        )
        self.assertEqual(ev_opt["kind"], "opt_out")

        # Réponse positive qui CITE notre pied de page « répondez non » -> NE DOIT PAS être opt-out !
        ev_ok = mailer.classify_inbound(
            sender="collegue@agence.fr",
            subject="Re: Renfort WordPress",
            body="Bonjour Alex, volontiers pour en discuter jeudi.\n\nLe 16/12/2026, Alex a écrit :\n> Si vous ne souhaitez plus recevoir de message, répondez simplement « non ».",
            in_reply_to="<orig-123@example-studio.com>",
            known_emails=known_e, known_msgids=known_m,
        )
        self.assertEqual(ev_ok["kind"], "replied")
        self.assertEqual(ev_ok["matched_msgid"], "orig-123@example-studio.com")

        # Expéditeur inconnu sans In-Reply-To -> ignoré
        self.assertIsNone(mailer.classify_inbound(
            sender="inconnu@autre.fr",
            subject="Newsletter",
            body="Promo",
            known_emails=known_e, known_msgids=known_m,
        ))


class SequenceAndDripTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "prospection.db"

    def tearDown(self):
        self.tmp.cleanup()

    def test_password_masked_in_get_settings(self):
        store = ProspectStore(self.db_path)
        self.assertFalse(store.get_settings()["mail_password_set"])
        store.set_settings({"mail_password": "secret-value-123"})
        safe = store.get_settings()
        self.assertTrue(safe["mail_password_set"])
        self.assertEqual(safe["mail_password"], "")
        self.assertEqual(store.get_mail_config()["mail_password"], "secret-value-123")
        # Sauvegarder avec mot de passe vide ne l'efface pas
        store.set_settings({"mail_password": "", "mail_daily_limit": "20"})
        self.assertEqual(store.get_mail_config()["mail_password"], "secret-value-123")
        self.assertEqual(store.get_mail_config()["mail_daily_limit"], 20)

    def test_approve_drip_send_and_inbound_stop(self):
        svc = ProspectionService(db_path=self.db_path)
        svc.store.set_settings({
            "mail_from_name": "Alex Martin",
            "mail_from_email": "alex@example-studio.com",
            "mail_smtp_host": "mail.example-host.net",
            "mail_imap_host": "mail.example-host.net",
            "mail_username": "alex@example-studio.com",
            "mail_password": "pw",
            "mail_daily_limit": "1",
            "mail_min_gap_min": "10",
            "mail_max_gap_min": "10",
        })
        ids, _ = svc.store.add_candidates(
            [
                {"name": "Agence FR", "website": "https://ag1.fr/", "host_key": "ag1.fr", "email": "contact@ag1.fr"},
                {"name": "Agence CA", "website": "https://ag2.ca/", "host_key": "ag2.ca", "email": "hi@ag2.ca"},
            ],
            trade="Agence web", place="Paris", campaign="Test", lang="fr", origin="csv", country="fr", locale="fr-FR",
        )
        svc.store.update(ids[1], {"country": "ca", "locale": "fr-CA"})
        for pid in ids:
            svc.store.save_ai_result(
                pid,
                {
                    "fit": "yes", "score": 8, "reason": "Top",
                    "sequence": [
                        {"step": 1, "day": 0, "subject": "S1", "body": "Bonjour, message initial suffisamment long."},
                        {"step": 2, "day": 5, "subject": "S2", "body": "Bonjour, relance à J+5 suffisamment longue."},
                    ],
                },
                playbook_id="agences-web",
            )

        q = svc.store.validation_queue()
        self.assertEqual(len(q), 2)

        # Approuve la séquence pour Agence FR
        rows = svc.approve_prospect_sequence(ids[0], q[0]["sequence_rows"])
        self.assertEqual(rows[0]["status"], "approved")
        self.assertEqual(rows[1]["status"], "pending_prev")
        # Force scheduled_at dans le passé pour tester le tick
        with svc.store._connect() as conn:
            conn.execute("UPDATE outreach_messages SET scheduled_at = '2026-12-16T08:00:00Z' WHERE id = ?", (rows[0]["id"],))

        # mail_enabled=0 -> aucun envoi
        t0 = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)
        with mock.patch.object(mailer, "scan_imap_replies", return_value=[]):
            r_off = svc.tick_outreach(now_utc=t0)
        self.assertFalse(r_off["sent"])
        self.assertEqual(r_off["skipped_reason"], "disabled")

        # Active l'envoi -> 1 e-mail envoyé, étape 2 débloquée
        svc.store.set_settings({"mail_enabled": "1"})
        with mock.patch.object(mailer, "scan_imap_replies", return_value=[]), \
             mock.patch.object(mailer, "send_smtp", return_value=(True, "<m1@example-studio.com>", "")) as spy:
            r_on = svc.tick_outreach(now_utc=t0)
            self.assertTrue(r_on["sent"])
            self.assertEqual(spy.call_count, 1)

        after = svc.store.get_sequence(ids[0])
        self.assertEqual(after[0]["status"], "sent")
        self.assertEqual(after[1]["status"], "approved")
        self.assertEqual(svc.store.get(ids[0])["status"], "contacted")

        # Limite quotidienne atteinte -> 2e tick bloqué
        with mock.patch.object(mailer, "scan_imap_replies", return_value=[]):
            r_lim = svc.tick_outreach(now_utc=t0)
        self.assertEqual(r_lim["skipped_reason"], "daily_limit")

        # Réponse opt-out via IMAP -> annule la relance J+5 et ajoute à suppression_list
        with mock.patch.object(mailer, "scan_imap_replies", return_value=[
            {"kind": "opt_out", "email": "contact@ag1.fr", "matched_msgid": "m1@example-studio.com", "detail": "Non merci"}
        ]):
            res_imap = svc.check_imap_inbound()
        self.assertEqual(res_imap["opt_out"], 1)
        self.assertEqual(svc.store.get_sequence(ids[0])[1]["status"], "cancelled")
        self.assertIsNotNone(svc.store.is_suppressed(email="contact@ag1.fr"))
        # Re-scan identique -> idempotent (0 nouvel événement)
        with mock.patch.object(mailer, "scan_imap_replies", return_value=[
            {"kind": "opt_out", "email": "contact@ag1.fr", "matched_msgid": "m1@example-studio.com", "detail": "Non merci"}
        ]):
            self.assertEqual(svc.check_imap_inbound()["opt_out"], 0)
