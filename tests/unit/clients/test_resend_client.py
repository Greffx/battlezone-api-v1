"""
@module: test_resend_client
"""

from unittest import TestCase
from unittest.mock import patch

import resend

from infrastructure.clients.resend_client import ResendClient

MALICIOUS = "<b>x</b>&\"'"
ESCAPED = "&lt;b&gt;x&lt;/b&gt;&amp;&quot;&#x27;"


class TestResendClient(TestCase):
    """The three emails: template, escape, text version. Resend itself is mocked"""

    def setUp(self):
        config = patch("infrastructure.clients.resend_client.ApiConfig").start()
        config.app_link.return_value = "https://app.test"
        config.verification_link.return_value = "https://app.test"
        config.email_sender.return_value = "BattleZone <no-reply@app.test>"
        config.resend_api_key.return_value = "re_test"
        self.send = patch("infrastructure.clients.resend_client.resend.Emails.send").start()
        self.send.return_value = {"id": "provider-id"}
        self.addCleanup(patch.stopall)
        self.addCleanup(setattr, resend, "api_key", resend.api_key)

    def _sent(self) -> dict:
        """The params the provider was given."""
        return self.send.call_args.kwargs["params"]

    def test_waitlist_email_escapes_every_typed_value_in_the_html(self):
        """A tournament called <b>x</b>&"' must not become markup, in the body or the title"""
        ResendClient.send_waitlist_seat_email(
            email="p@example.com", player_name=MALICIOUS, tournament_name=MALICIOUS, tournament_id=7
        )

        body = self._sent()["html"]

        self.assertNotIn("<b>x</b>", body)
        self.assertIn(f"Olá, {ESCAPED}!", body)
        self.assertIn(f"<strong style=\"color:#ffffff\">{ESCAPED}</strong>", body)
        self.assertIn(f"<title>Abriu uma vaga em {ESCAPED}</title>", body)

    def test_waitlist_email_keeps_its_subject_and_gives_back_the_provider_id(self):
        """The subject and the return value are what the callers rely on"""
        result = ResendClient.send_waitlist_seat_email(
            email="p@example.com", player_name="Ana", tournament_name="Copa", tournament_id=7
        )

        self.assertEqual(result, "provider-id")
        self.assertEqual(self._sent()["subject"], "Vaga liberada em Copa")
        self.assertEqual(self._sent()["to"], "p@example.com")

    def test_waitlist_email_text_version_has_the_link_in_full_and_the_raw_names(self):
        """The text is not HTML, so nothing is escaped there"""
        ResendClient.send_waitlist_seat_email(
            email="p@example.com", player_name="Ana", tournament_name=MALICIOUS, tournament_id=7
        )

        text = self._sent()["text"]

        self.assertIn("https://app.test/tournaments/7", text)
        self.assertIn(f"Abriu uma vaga em {MALICIOUS}.", text)

    def test_a_value_that_looks_like_a_marker_is_not_filled_in_again(self):
        """The name {link} stays the literal text {link}"""
        ResendClient.send_waitlist_seat_email(
            email="p@example.com", player_name="{link}", tournament_name="{nome}", tournament_id=7
        )

        self.assertIn("Olá, {link}!", self._sent()["html"])
        self.assertIn("<strong style=\"color:#ffffff\">{nome}</strong>", self._sent()["html"])

    def test_verification_email_has_button_link_in_full_logo_and_text(self):
        """Confirmation: same subject as before, now with the template and a text version"""
        ResendClient.send_verification_email(email="p@example.com", token="tok.en")

        params = self._sent()
        link = "https://app.test/verifyEmail?token=tok.en"

        self.assertEqual(params["subject"], "Confirme seu cadastro")
        self.assertIn(f'<a href="{link}" style=', params["html"])
        self.assertIn(f">{link}</a>", params["html"])
        self.assertIn(link, params["text"])
        self.assertIn('src="https://app.test/battlezone-logo.png"', params["html"])
        self.assertIn('alt="BattleZone"', params["html"])
        self.assertIn("O link vale 30 minutos.", params["html"])

    def test_the_link_is_escaped_in_the_html_but_not_in_the_text(self):
        """A token with & or quotes can not break out of the href"""
        ResendClient.send_verification_email(email="p@example.com", token='a&b"c')

        params = self._sent()

        self.assertIn("token=a&amp;b&quot;c", params["html"])
        self.assertNotIn('b"c', params["html"])
        self.assertIn('token=a&b"c', params["text"])

    def test_password_reset_email(self):
        """Reset: subject, button to the front route, link in full, text version"""
        ResendClient.send_password_reset_email(email="p@example.com", token="tok.en")

        params = self._sent()
        link = "https://app.test/redefinir-senha?token=tok.en"

        self.assertEqual(params["subject"], "Redefinir sua senha")
        self.assertEqual(params["to"], "p@example.com")
        self.assertIn(f'<a href="{link}" style=', params["html"])
        self.assertIn("Criar senha nova", params["html"])
        self.assertIn("O link vale 30 minutos e serve uma vez só.", params["html"])
        self.assertIn(link, params["text"])

    def test_waitlist_subject_has_no_line_break(self):
        """A tournament named "x\r\nBcc: a@b" can not add a header to the email"""
        ResendClient.send_waitlist_seat_email(
            email="p@example.com",
            player_name="Ana",
            tournament_name="x\r\nBcc: a@b",
            tournament_id=7,
        )

        subject = self._sent()["subject"]

        self.assertEqual(subject, "Vaga liberada em x Bcc: a@b")
        self.assertNotIn("\r", subject)
        self.assertNotIn("\n", subject)

    def test_the_three_emails_hand_the_provider_the_key_of_the_config(self):
        """resend.api_key is set from the config on every send"""
        senders = (
            lambda: ResendClient.send_verification_email(email="p@example.com", token="t"),
            lambda: ResendClient.send_password_reset_email(email="p@example.com", token="t"),
            lambda: ResendClient.send_waitlist_seat_email(
                email="p@example.com", player_name="Ana", tournament_name="Copa", tournament_id=7
            ),
        )

        for send in senders:
            resend.api_key = None

            send()

            self.assertEqual(resend.api_key, "re_test")

    def test_every_template_has_the_button_the_logo_and_the_alt(self):
        """href of the button, src and alt of the logo, in the three models"""
        ResendClient.send_verification_email(email="p@example.com", token="t")
        confirmation = self._sent()["html"]
        ResendClient.send_password_reset_email(email="p@example.com", token="t")
        reset = self._sent()["html"]
        ResendClient.send_waitlist_seat_email(
            email="p@example.com", player_name="Ana", tournament_name="Copa", tournament_id=7
        )
        waitlist = self._sent()["html"]

        for body, link in (
            (confirmation, "https://app.test/verifyEmail?token=t"),
            (reset, "https://app.test/redefinir-senha?token=t"),
            (waitlist, "https://app.test/tournaments/7"),
        ):
            self.assertEqual(body.count(f'<a href="{link}" style='), 2)  # button and written link
            self.assertIn('<img src="https://app.test/battlezone-logo.png"', body)
            self.assertIn('alt="BattleZone"', body)

    def test_the_text_versions_say_the_link_lasts_30_minutes(self):
        """Confirmation and reset promise 30 minutes in the text too"""
        ResendClient.send_verification_email(email="p@example.com", token="t")
        self.assertIn("O link vale 30 minutos.", self._sent()["text"])

        ResendClient.send_password_reset_email(email="p@example.com", token="t")
        self.assertIn("O link vale 30 minutos e serve uma vez só.", self._sent()["text"])
