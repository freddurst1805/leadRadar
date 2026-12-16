"""Lecture des alertes e-mail (lien, texte, titre). Lancer depuis la racine : python -m unittest discover -s tests"""
import email
import unittest
from email.message import EmailMessage

from leadradar.imap_ingestor import _decode_header, _extract_body

XHTML_HEAD = (
    '<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.0 Transitional//EN" '
    '"http://www.w3.org/TR/xhtml1/DTD/xhtml1-transitional.dtd">'
    '<html xmlns="http://www.w3.org/1999/xhtml"><head>'
    '<link href="https://fonts.googleapis.com/css?family=Roboto" rel="stylesheet"></head><body>'
    '<div itemscope itemtype="http://schema.org/EmailMessage"></div>'
)


def html_mail(body_html: str, plain: str = "") -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = "Alertas <no-reply@example-freelas.com.br>"
    msg["Subject"] = "Novo Projeto"
    if plain:
        msg.set_content(plain)
        msg.add_alternative(XHTML_HEAD + body_html + "</body></html>", subtype="html")
    else:
        msg.set_content(XHTML_HEAD + body_html + "</body></html>", subtype="html")
    return msg


class OfferLinkTest(unittest.TestCase):
    def link(self, msg: EmailMessage, sender: str = "no-reply@example-freelas.com.br") -> str:
        return _extract_body(msg, sender)[1]

    def test_offer_link_wins_over_doctype_and_account_links(self):
        msg = html_mail(
            '<a href="https://www.example-freelas.com.br/email/view?token=abc&amp;email=someone%40example.com">Ver no navegador</a>'
            '<a href="https://www.example-freelas.com.br/email/cancel-subscription?token=abc">Cancelar</a>'
            '<a href="https://www.example-freelas.com.br/"><img src="https://cdn.example.com/logo.png"></a>'
            '<a href="https://www.example-freelas.com.br/project/site-wordpress-com-seo-100001">Site WordPress com SEO</a>'
            '<a href="https://www.example-freelas.com.br/permissions">Configurações</a>'
            '<a href="https://www.facebook.com/examplefreelas"></a>'
        )
        self.assertEqual(self.link(msg), "https://www.example-freelas.com.br/project/site-wordpress-com-seo-100001")

    def test_offer_address_shown_as_link_text(self):
        msg = html_mail(
            '<a href="https://www.example-trabajos.cl/su.php?h=0a1b2c3d">https://www.example-trabajos.cl/trabajo/1000002</a>'
            '<a href="https://www.example-trabajos.cl/myjobs/editar-curriculum">aquí</a>'
        )
        self.assertEqual(self.link(msg, "info@example-trabajos.cl"), "https://www.example-trabajos.cl/trabajo/1000002")

    def test_linkedin_job_link_loses_tracking_and_login_tokens(self):
        msg = html_mail(
            '<a href="https://www.linkedin.com/comm/feed/?lipi=urn%3Ali">Accueil</a>'
            '<a href="https://www.linkedin.com/comm/jobs/view/1234567890/?trackingId=x%3D%3D&amp;refId=y&amp;'
            'lipi=urn%3Ali%3Apage&amp;midToken=AQH&amp;midSig=0x&amp;trk=eml">WordPress Senior Developer</a>'
        )
        self.assertEqual(self.link(msg, "jobs-noreply@linkedin.com"), "https://www.linkedin.com/jobs/view/1234567890/")

    def test_redirect_wrapper_is_unwrapped(self):
        msg = html_mail(
            '<a href="https://abc.r.us-east-1.awstrack.me/L0/https:%2F%2Fwww.example-board.com%2F/1/0100-x/sig=">Logo</a>'
            '<a href="https://abc.r.us-east-1.awstrack.me/L0/https:%2F%2Fwww.example-board.com%2Fjobs%2F'
            'full-stack-engineer-remote/1/0100-x/sig=">Full-Stack Engineer</a>'
        )
        self.assertEqual(
            self.link(msg, "no-reply@example-board.com"), "https://www.example-board.com/jobs/full-stack-engineer-remote"
        )

    def test_no_usable_link_gives_empty_url(self):
        msg = html_mail(
            '<a href="https://www.example-freelas.com.br/privacidade">Política de privacidade</a>'
            '<a href="https://www.example-freelas.com.br/termos">Termos</a>'
        )
        self.assertEqual(self.link(msg), "")

    def test_plain_text_mail_keeps_its_offer_link(self):
        msg = EmailMessage()
        msg.set_content(
            "Nouvelle mission : refonte WordPress\nhttps://www.example-missions.fr/missions/refonte-wordpress-42\n"
            "Se désinscrire : https://www.example-missions.fr/unsubscribe?u=1"
        )
        self.assertEqual(self.link(msg, "alerte@example-missions.fr"), "https://www.example-missions.fr/missions/refonte-wordpress-42")


class BodyTextTest(unittest.TestCase):
    def test_blank_text_part_falls_back_to_html_without_styles(self):
        msg = EmailMessage()
        msg.set_content("\r\n")
        msg.add_alternative(
            "<html><head><title>POSTULACION EXITOSA</title><style>body {margin:0px; color:#777777;}</style></head>"
            "<body><!--[if mso]><style>.x {width:100%;}</style><![endif]-->"
            "<script>var a = {b: 1};</script>"
            "<p>Tu postulación a Desarrollador Web Full Stack fue enviada correctamente.</p></body></html>",
            subtype="html",
        )
        body = _extract_body(msg, "info@example-trabajos.cl")[0]
        self.assertIn("Desarrollador Web Full Stack", body)
        for noise in ("margin", "width", "var a", "POSTULACION"):
            self.assertNotIn(noise, body)


class Cp1252Test(unittest.TestCase):
    def test_subject_with_c1_dash_written_in_utf8(self):
        raw = "(Desarrollador Web Full Stack =?UTF-8?q?=C2=96_Por_proyecto=2C_remoto=29?="
        self.assertEqual(_decode_header(raw), "(Desarrollador Web Full Stack – Por proyecto, remoto)")

    def test_subject_keeps_single_spaces_and_one_line(self):
        raw = "=?UTF-8?B?TsOjbw==?= se preocupe: o\r\n =?UTF-8?B?cHLDs3hpbW8=?= projeto =?UTF-8?Q?=C3=A9_seu?="
        self.assertEqual(_decode_header(raw), "Não se preocupe: o próximo projeto é seu")

    def test_latin1_body_with_cp1252_punctuation(self):
        raw = (
            b"From: info@example-trabajos.cl\r\nSubject: Trabajo\r\n"
            b'Content-Type: text/html; charset="iso-8859-1"\r\nContent-Transfer-Encoding: 8bit\r\n\r\n'
            b"<p>Desarrollador \x97 remoto, l\x92\xe9quipe \x93web\x94</p>"
        )
        body = _extract_body(email.message_from_bytes(raw), "info@example-trabajos.cl")[0]
        self.assertEqual(body, "Desarrollador — remoto, l’équipe “web”")


if __name__ == "__main__":
    unittest.main()
