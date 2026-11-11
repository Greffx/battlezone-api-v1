"""
@module: test_resend_client
"""

from datetime import datetime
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

    def _offer(self, **overrides):
        """Send the email of the seat that is the player's."""
        data = {
            "email": "p@example.com",
            "player_name": "Ana",
            "tournament_name": "Copa",
            "tournament_id": 7,
            "held_until": datetime(2099, 11, 3, 14, 5),
            "paid": False,
        }
        data.update(overrides)

        return ResendClient.send_waitlist_offer_email(**data)

    def test_offer_email_escapes_every_typed_value_in_the_html(self):
        """A tournament called <b>x</b>&"' must not become markup, in the body or the title"""
        self._offer(player_name=MALICIOUS, tournament_name=MALICIOUS)

        body = self._sent()["html"]

        self.assertNotIn("<b>x</b>", body)
        self.assertIn(f"Olá, {ESCAPED}!", body)
        self.assertIn(f"<strong style=\"color:#ffffff\">{ESCAPED}</strong>", body)
        self.assertIn(f"<title>A vaga é sua em {ESCAPED}</title>", body)

    def test_offer_email_says_the_seat_is_theirs_until_the_deadline(self):
        """Title, deadline as 'até HH:MM de dd/mm', subject and the id given back"""
        result = self._offer()

        params = self._sent()
        self.assertEqual(result, "provider-id")
        self.assertEqual(params["subject"], "A vaga é sua em Copa")
        self.assertEqual(params["to"], "p@example.com")
        self.assertIn(">A vaga é sua</h1>", params["html"])
        self.assertIn("até 14:05 de 03/11", params["html"])
        self.assertIn("até 14:05 de 03/11", params["text"])
        self.assertIn("é sua por 30 minutos", params["html"])

    def test_offer_email_highlights_the_deadline_above_the_button(self):
        """The deadline has a block of its own, before the button, with its label"""
        self._offer(paid=True)

        body = self._sent()["html"]

        self.assertIn("Prazo para aceitar", body)
        self.assertLess(body.index("Prazo para aceitar"), body.index(">Pagar inscrição</a>"))
        self.assertIn(">até 14:05 de 03/11</p>", body)
        text = self._sent()["text"]
        self.assertIn("Prazo para aceitar: até 14:05 de 03/11", text)

    def test_offer_email_deadline_block_is_big_and_green_and_the_rule_sentence_is_there(self):
        """The block is the loudest thing of the mail, and says what happens without an answer"""
        self._offer()
        params = self._sent()
        sentence = "Se você não aceitar dentro do prazo, ela passa para o próximo da fila."

        self.assertIn(
            "font-size:24px;line-height:30px;font-weight:700;color:#6ee7c4;\">"
            "até 14:05 de 03/11</p>",
            params["html"],
        )
        self.assertIn(sentence, params["html"])
        self.assertIn(sentence, params["text"])
        self.assertIn("Prazo para aceitar</p>", params["html"])

    def test_the_lost_turn_email_greets_the_player_by_name(self):
        """'Olá, Ana!' in both versions"""
        ResendClient.send_waitlist_expired_email(
            email="p@example.com", player_name="Ana", tournament_name="Copa", tournament_id=7
        )

        self.assertIn(">Olá, Ana!</p>", self._sent()["html"])
        self.assertIn("Olá, Ana!\n", self._sent()["text"])
        self.assertIn(
            "O prazo de 30 minutos terminou e sua inscrição em Copa saiu da fila. "
            "Se ainda quiser jogar, entre na fila de novo.",
            self._sent()["text"],
        )

    def test_offer_email_of_a_paid_seat_says_payment_inside_the_deadline_counts(self):
        """The sentence of the rules, in the html and in the text"""
        self._offer(paid=True)
        sentence = (
            "Em torneio pago, a vaga é garantida pelo pagamento feito dentro do prazo, "
            "mesmo que a confirmação do pagamento chegue depois. "
            "O PIX gerado dentro desse prazo vale por pelo menos 30 minutos, e a vaga "
            "fica reservada para você até ele ser pago ou vencer."
        )

        self.assertIn(sentence, self._sent()["html"])
        self.assertIn(sentence, self._sent()["text"])

    def test_offer_email_of_a_paid_seat_says_cancelling_before_the_start_refunds_at_once(self):
        """The sentence of the refunds, literal and the same as the screen, in the html and in
        the text of a paid seat only: a free one has no payment to refund"""
        sentence = (
            "Se você cancelar a inscrição antes do torneio começar, o valor volta para você "
            "pelo Mercado Pago na hora. Depois que ele começa, não dá mais para cancelar."
        )

        self._offer(paid=True)
        paid = self._sent()
        self._offer(paid=False)
        free = self._sent()

        self.assertIn(sentence, paid["html"])
        self.assertIn(sentence, paid["text"])
        self.assertNotIn("Mercado Pago", free["html"])
        self.assertNotIn("Mercado Pago", free["text"])
        self.assertNotIn("check-in não é estornada", paid["text"])

    def test_refund_email_tells_why_and_when_in_both_formats_with_the_values_escaped(self):
        """The reason and the time the money is back, literal; typed values never become markup"""
        ResendClient.send_payment_refunded_email(
            email="p@example.com",
            player_name=MALICIOUS,
            tournament_name=MALICIOUS,
            link_path="/campeonatos/7",
            reason_text="O organizador cancelou o torneio.",
            when_text=(
                "No PIX, o valor volta em instantes. No cartão, aparece conforme a sua fatura."
            ),
        )

        sent = self._sent()

        self.assertEqual(sent["to"], "p@example.com")
        self.assertEqual(sent["subject"], f"Seu pagamento foi devolvido em {MALICIOUS}")
        for kind in ("html", "text"):
            with self.subTest(kind=kind):
                self.assertIn("Seu pagamento foi devolvido", sent[kind])
                self.assertIn("Motivo: O organizador cancelou o torneio.", sent[kind])
                self.assertIn(
                    "No PIX, o valor volta em instantes. No cartão, aparece conforme a sua fatura.",
                    sent[kind],
                )
                self.assertIn("https://app.test/campeonatos/7", sent[kind])
        self.assertNotIn("<b>x</b>", sent["html"])
        self.assertIn(f"Olá, {ESCAPED}!", sent["html"])
        self.assertIn(f"Olá, {MALICIOUS}!", sent["text"])

    def test_refund_email_names_the_tournament_in_the_title_the_body_and_the_text(self):
        """The three places of the name, escaped in the html and as typed in the text, and the
        button and the plain link both go where the notice says"""
        ResendClient.send_payment_refunded_email(
            email="p@example.com",
            player_name="Ana",
            tournament_name=MALICIOUS,
            link_path="/campeonatos/7",
            reason_text="r",
            when_text="w",
        )

        html, text = self._sent()["html"], self._sent()["text"]

        self.assertIn(f"<title>Seu pagamento foi devolvido: {ESCAPED}</title>", html)
        self.assertIn(
            "Devolvemos o pagamento da sua inscrição em "
            f'<strong style="color:#ffffff">{ESCAPED}</strong>.',
            html,
        )
        self.assertIn(f"Devolvemos o pagamento da sua inscrição em {MALICIOUS}.", text)
        self.assertIn('href="https://app.test/campeonatos/7" style="display:inline-block', html)
        self.assertIn(">https://app.test/campeonatos/7</a>", html)
        self.assertIn("Olá, Ana!", html)

    def test_refund_email_opens_the_page_it_is_given(self):
        """A cancelled tournament does not open to a visitor: the link is the registrations"""
        ResendClient.send_payment_refunded_email(
            email="p@example.com",
            player_name="Ana",
            tournament_name="Copa",
            link_path="/minhas-inscricoes",
            reason_text="r",
            when_text="w",
        )

        for kind in ("html", "text"):
            with self.subTest(kind=kind):
                self.assertIn("https://app.test/minhas-inscricoes", self._sent()[kind])
                self.assertNotIn("/campeonatos/", self._sent()[kind])

    def test_offer_email_of_a_free_seat_says_accepting_is_enough(self):
        """Nothing about payment where there is none"""
        self._offer(paid=False)

        self.assertIn("basta aceitar dentro do prazo", self._sent()["html"])
        self.assertNotIn("Em torneio pago", self._sent()["html"])
        self.assertNotIn("PIX", self._sent()["html"])

    def test_offer_email_button_is_accept_in_a_free_tournament_and_pay_in_a_paid_one(self):
        """The button changes with the tournament; a paid seat opens the payment page, a free
        one the tournament, and declining is the tournament page for both"""
        self._offer(paid=False)
        free = self._sent()
        self._offer(paid=True)
        paid = self._sent()

        self.assertIn(">Aceitar vaga</a>", free["html"])
        self.assertNotIn("Pagar inscrição", free["html"])
        self.assertIn(">Pagar inscrição</a>", paid["html"])
        self.assertIn("Pagar inscrição", paid["text"])
        for params, link in (
            (free, "https://app.test/campeonatos/7"),
            (paid, "https://app.test/campeonatos/7/pagamento"),
        ):
            with self.subTest(link=link):
                self.assertEqual(params["html"].count(f'<a href="{link}" style='), 2)
                self.assertIn(f"{link}\n", params["text"])
                self.assertIn(
                    '<a href="https://app.test/campeonatos/7?acao=recusar" style=', params["html"]
                )
                self.assertIn("https://app.test/campeonatos/7?acao=recusar", params["text"])
        self.assertNotIn('<a href="https://app.test/campeonatos/7" style=', paid["html"])
        self.assertNotIn("/pagamento", free["html"])

    def test_offer_email_text_version_has_the_links_in_full_and_the_raw_names(self):
        """The text is not HTML, so nothing is escaped there"""
        self._offer(tournament_name=MALICIOUS)

        text = self._sent()["text"]

        self.assertIn("https://app.test/campeonatos/7\n", text)
        self.assertIn(f"A vaga em {MALICIOUS} é sua por 30 minutos.", text)

    def test_a_value_that_looks_like_a_marker_is_not_filled_in_again(self):
        """The name {link} stays the literal text {link}"""
        self._offer(player_name="{link}", tournament_name="{prazo}")

        self.assertIn("Olá, {link}!", self._sent()["html"])
        self.assertIn("<strong style=\"color:#ffffff\">{prazo}</strong>", self._sent()["html"])

    def test_the_subjects_have_no_line_break(self):
        """A tournament named "x\r\nBcc: a@b" can not add a header to the email"""
        self._offer(tournament_name="x\r\nBcc: a@b")
        offer = self._sent()["subject"]
        ResendClient.send_waitlist_expired_email(
            email="p@example.com",
            player_name="Ana",
            tournament_name="x\r\nBcc: a@b",
            tournament_id=7,
        )
        lost = self._sent()["subject"]

        self.assertEqual(offer, "A vaga é sua em x Bcc: a@b")
        self.assertEqual(lost, "Você perdeu a vez em x Bcc: a@b")
        for subject in (offer, lost):
            self.assertNotIn("\r", subject)
            self.assertNotIn("\n", subject)

    def test_the_lost_turn_email_is_short_and_escaped(self):
        """No deadline, no button to accept: it says the 30 minutes ended and the way back"""
        result = ResendClient.send_waitlist_expired_email(
            email="p@example.com", player_name=MALICIOUS, tournament_name=MALICIOUS, tournament_id=7
        )

        params = self._sent()
        self.assertEqual(result, "provider-id")
        self.assertIn(">Você perdeu a vez</h1>", params["html"])
        self.assertIn(">O prazo de 30 minutos terminou.&nbsp;", params["html"])
        self.assertIn(
            f'O prazo de 30 minutos terminou e sua inscrição em <strong style="color:#ffffff">'
            f"{ESCAPED}</strong> saiu da fila. Se ainda quiser jogar, entre na fila de novo.",
            params["html"],
        )
        self.assertNotIn("<b>x</b>", params["html"])
        self.assertIn(f"<title>Você perdeu a vez em {ESCAPED}</title>", params["html"])
        self.assertNotIn("Recusar", params["html"])
        self.assertIn("https://app.test/campeonatos/7", params["text"])
        self.assertIn(f"em {MALICIOUS} saiu da fila", params["text"])

    def test_the_lost_connection_email_names_the_store_and_opens_my_stores_escaped(self):
        """Sent to the organizer: the store in the subject and the body, the way back in the
        link, and typed names never become markup"""
        result = ResendClient.send_payment_connection_lost_email(
            email="o@example.com", organizer_name="Matheus", company_name=MALICIOUS
        )

        params = self._sent()
        self.assertEqual(result, "provider-id")
        self.assertEqual(params["to"], "o@example.com")
        self.assertEqual(
            params["subject"], f"A conexão com o Mercado Pago caiu na loja {MALICIOUS}"
        )
        self.assertIn(">A conexão com o Mercado Pago caiu</h1>", params["html"])
        self.assertIn(
            f'A conexão da loja <strong style="color:#ffffff">{ESCAPED}</strong> com o '
            "Mercado Pago caiu. Os jogadores não conseguem pagar a inscrição até você reconectar.",
            params["html"],
        )
        self.assertIn("Reconectar Mercado Pago</a>", params["html"])
        self.assertNotIn("<b>x</b>", params["html"])
        self.assertIn("Olá, Matheus!", params["html"])
        self.assertIn("Olá, Matheus!", params["text"])
        self.assertIn(
            f"A conexão da loja {MALICIOUS} com o Mercado Pago caiu. "
            "Os jogadores não conseguem pagar a inscrição até você reconectar.",
            params["text"],
        )
        for kind in ("html", "text"):
            with self.subTest(kind=kind):
                self.assertIn("https://app.test/organizador/lojas", params[kind])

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

    def test_the_three_emails_hand_the_provider_the_key_of_the_config(self):
        """resend.api_key is set from the config on every send"""
        senders = (
            lambda: ResendClient.send_verification_email(email="p@example.com", token="t"),
            lambda: ResendClient.send_password_reset_email(email="p@example.com", token="t"),
            self._offer,
            lambda: ResendClient.send_waitlist_expired_email(
                email="p@example.com", player_name="Ana", tournament_name="Copa", tournament_id=7
            ),
        )

        for send in senders:
            resend.api_key = None

            send()

            self.assertEqual(resend.api_key, "re_test")

    def test_every_template_has_the_button_the_logo_and_the_alt(self):
        """href of the button, src and alt of the logo, in the models"""
        ResendClient.send_verification_email(email="p@example.com", token="t")
        confirmation = self._sent()["html"]
        ResendClient.send_password_reset_email(email="p@example.com", token="t")
        reset = self._sent()["html"]
        self._offer()
        waitlist = self._sent()["html"]
        ResendClient.send_waitlist_expired_email(
            email="p@example.com", player_name="Ana", tournament_name="Copa", tournament_id=7
        )
        lost = self._sent()["html"]

        for body, link in (
            (confirmation, "https://app.test/verifyEmail?token=t"),
            (reset, "https://app.test/redefinir-senha?token=t"),
            (waitlist, "https://app.test/campeonatos/7"),
            (lost, "https://app.test/campeonatos/7"),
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
