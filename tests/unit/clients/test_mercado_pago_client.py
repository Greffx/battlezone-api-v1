"""
@module: test_mercado_pago_client
"""

from datetime import datetime
from unittest import TestCase
from unittest.mock import MagicMock, patch

import requests

from infrastructure.clients.mercado_pago_client import MercadoPagoClient
from utils.datetime_utils import APP_TIMEZONE

PREFERENCE = {
    "id": "pref-1",
    "init_point": "https://www.mercadopago.com.br/checkout/v1/redirect?pref_id=pref-1",
}
BACK_URL = "https://battlezone.net.br/campeonatos/30/pagamento"
TOKENS = {
    "access_token": "APP_USR-store",
    "refresh_token": "TG-refresh",
    "expires_in": 15552000,
    "user_id": 123456,
}


def _response(status_code: int, payload=None) -> MagicMock:
    """Build a fake requests response with the given status and body."""
    response = MagicMock()
    response.status_code = status_code
    response.json.return_value = payload

    if status_code >= 400:
        response.raise_for_status.side_effect = requests.HTTPError(str(status_code))

    return response


@patch(
    "infrastructure.clients.mercado_pago_client.ApiConfig.mercado_pago_access_token",
    return_value="TEST-token",
)
class TestMercadoPagoClient(TestCase):
    """Test MercadoPagoClient class"""

    @staticmethod
    def _create(back_url="https://battlezone.net.br/planos", notification_url=None):
        """Create a preference with the values the service sends"""
        return MercadoPagoClient().create_preference(
            title="BattleZone - plano Normal",
            unit_price=49.9,
            external_reference="ref-1",
            back_url=back_url,
            notification_url=notification_url,
        )

    @patch("infrastructure.clients.mercado_pago_client.requests.post")
    def test_create_preference_returns_the_preference(self, mock_post, unused_token):
        """The created preference is handed back as the gateway answered it"""
        mock_post.return_value = _response(201, PREFERENCE)

        self.assertEqual(self._create(), PREFERENCE)

    @patch("infrastructure.clients.mercado_pago_client.requests.post")
    def test_create_preference_sends_token_reference_and_price(self, mock_post, unused_token):
        """The token goes in the header, the reference and the price in the body"""
        mock_post.return_value = _response(201, PREFERENCE)

        self._create()

        args, kwargs = mock_post.call_args
        self.assertEqual(args[0], "https://api.mercadopago.com/checkout/preferences")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer TEST-token")
        self.assertEqual(kwargs["json"]["external_reference"], "ref-1")
        self.assertEqual(kwargs["json"]["items"][0]["unit_price"], 49.9)
        self.assertEqual(kwargs["json"]["items"][0]["currency_id"], "BRL")
        self.assertIn("timeout", kwargs)

    @patch("infrastructure.clients.mercado_pago_client.requests.post")
    def test_create_preference_excludes_cards(self, mock_post, unused_token):
        """The checkout offers Pix and boleto only"""
        mock_post.return_value = _response(201, PREFERENCE)

        self._create()

        _, kwargs = mock_post.call_args
        excluded = kwargs["json"]["payment_methods"]["excluded_payment_types"]
        self.assertEqual(
            {item["id"] for item in excluded},
            {"credit_card", "debit_card", "prepaid_card"},
        )

    @patch("infrastructure.clients.mercado_pago_client.requests.post")
    def test_create_preference_auto_return_only_on_https(self, mock_post, unused_token):
        """The gateway refuses auto_return with a plain http back url"""
        mock_post.return_value = _response(201, PREFERENCE)

        self._create(back_url="http://localhost:5173/planos")
        _, kwargs = mock_post.call_args
        self.assertNotIn("auto_return", kwargs["json"])

        self._create(back_url="https://battlezone.net.br/planos")
        _, kwargs = mock_post.call_args
        self.assertEqual(kwargs["json"]["auto_return"], "approved")

    @patch("infrastructure.clients.mercado_pago_client.requests.post")
    def test_create_preference_notification_url_only_when_set(self, mock_post, unused_token):
        """Without a notification url the gateway uses the one on its panel"""
        mock_post.return_value = _response(201, PREFERENCE)

        self._create()
        _, kwargs = mock_post.call_args
        self.assertNotIn("notification_url", kwargs["json"])

        self._create(notification_url="https://api.battlezone.net.br/webhooks/mercadopago")
        _, kwargs = mock_post.call_args
        self.assertEqual(
            kwargs["json"]["notification_url"],
            "https://api.battlezone.net.br/webhooks/mercadopago?source_news=webhooks",
        )

    @patch("infrastructure.clients.mercado_pago_client.requests.post")
    def test_create_preference_link_expires_when_asked(self, mock_post, unused_token):
        """expires_at becomes expires and expiration_date_to, in the zone it came with"""
        mock_post.return_value = _response(201, PREFERENCE)

        MercadoPagoClient().create_preference(
            title="BattleZone - plano Normal",
            unit_price=49.9,
            external_reference="ref-1",
            back_url="https://battlezone.net.br/planos",
            expires_at=datetime(2026, 11, 12, 12, 0, tzinfo=APP_TIMEZONE),
        )

        body = mock_post.call_args.kwargs["json"]
        self.assertTrue(body["expires"])
        self.assertEqual(body["expiration_date_to"], "2026-11-12T12:00:00.000-03:00")

    @patch("infrastructure.clients.mercado_pago_client.requests.post")
    def test_create_preference_link_never_expires_when_not_asked(self, mock_post, unused_token):
        """No expires_at, no expiry fields: the registrations keep their own"""
        mock_post.return_value = _response(201, PREFERENCE)

        self._create()

        body = mock_post.call_args.kwargs["json"]
        self.assertNotIn("expires", body)
        self.assertNotIn("expiration_date_to", body)

    @patch("infrastructure.clients.mercado_pago_client.requests.post")
    def test_create_preference_raises_on_error(self, mock_post, unused_token):
        """A refused request surfaces as a requests error for the service to map"""
        mock_post.return_value = _response(400, {"message": "invalid"})

        with self.assertRaises(requests.HTTPError):
            self._create()

    @patch("infrastructure.clients.mercado_pago_client.requests.get")
    def test_get_payment_reads_the_payment(self, mock_get, unused_token):
        """The payment is read by id with the token"""
        payment = {"id": 123, "status": "approved", "external_reference": "ref-1"}
        mock_get.return_value = _response(200, payment)

        result = MercadoPagoClient().get_payment(payment_id="123")

        self.assertEqual(result, payment)
        args, kwargs = mock_get.call_args
        self.assertEqual(args[0], "https://api.mercadopago.com/v1/payments/123")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer TEST-token")
        self.assertIn("timeout", kwargs)

    @patch("infrastructure.clients.mercado_pago_client.requests.get")
    def test_get_payment_raises_on_error(self, mock_get, unused_token):
        """An unknown payment surfaces as a requests error"""
        mock_get.return_value = _response(404)

        with self.assertRaises(requests.HTTPError):
            MercadoPagoClient().get_payment(payment_id="999")

    @staticmethod
    def _create_registration(back_url=BACK_URL):
        """Create a registration preference with the values the service sends"""
        return MercadoPagoClient().create_registration_preference(
            access_token="STORE-token",
            title="Inscrição - Cup do Bairro",
            unit_price=42.8,
            marketplace_fee=2.8,
            external_reference="ref-2",
            back_url=back_url,
            expires_at=datetime(2026, 10, 26, 12, 15, tzinfo=APP_TIMEZONE),
            notification_url="https://api.battlezone.net.br/webhooks/mercadopago?company_id=10",
        )

    @patch("infrastructure.clients.mercado_pago_client.requests.post")
    def test_create_registration_preference_splits_with_the_store(self, mock_post, unused_token):
        """The store token pays, the fee goes to the platform, the hold sets the expiry"""
        mock_post.return_value = _response(201, PREFERENCE)

        self.assertEqual(self._create_registration(), PREFERENCE)

        args, kwargs = mock_post.call_args
        body = kwargs["json"]
        self.assertEqual(args[0], "https://api.mercadopago.com/checkout/preferences")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer STORE-token")
        self.assertEqual(body["items"][0]["title"], "Inscrição - Cup do Bairro")
        self.assertEqual(body["items"][0]["unit_price"], 42.8)
        self.assertEqual(body["items"][0]["currency_id"], "BRL")
        self.assertEqual(body["marketplace_fee"], 2.8)
        self.assertEqual(body["external_reference"], "ref-2")
        self.assertTrue(body["expires"])
        self.assertEqual(body["expiration_date_to"], "2026-10-26T12:15:00.000-03:00")
        # The Pix and the offline methods have a validity of their own: the same moment,
        # in the zone of the platform, so the Pix that is not paid expires with the seat.
        self.assertEqual(body["date_of_expiration"], "2026-10-26T12:15:00.000-03:00")
        self.assertEqual(
            body["notification_url"],
            "https://api.battlezone.net.br/webhooks/mercadopago?company_id=10"
            "&source_news=webhooks",
        )
        self.assertEqual(body["back_urls"]["success"], BACK_URL)
        self.assertIn("timeout", kwargs)

    @patch("infrastructure.clients.mercado_pago_client.requests.post")
    def test_create_registration_preference_offers_pix_and_cards(self, mock_post, unused_token):
        """Boleto and ATM clear in days, longer than the hold, so they are left out"""
        mock_post.return_value = _response(201, PREFERENCE)

        self._create_registration()

        _, kwargs = mock_post.call_args
        excluded = kwargs["json"]["payment_methods"]["excluded_payment_types"]
        self.assertEqual({item["id"] for item in excluded}, {"ticket", "atm"})

    @patch("infrastructure.clients.mercado_pago_client.requests.post")
    def test_create_registration_preference_raises_on_error(self, mock_post, unused_token):
        """A refused preference surfaces as a requests error"""
        mock_post.return_value = _response(400, {"message": "invalid"})

        with self.assertRaises(requests.HTTPError):
            self._create_registration()

    @patch("infrastructure.clients.mercado_pago_client.requests.get")
    def test_get_payment_with_the_token_of_a_store(self, mock_get, unused_token):
        """A store payment is read with the token of the store"""
        mock_get.return_value = _response(200, {"id": 123})

        MercadoPagoClient().get_payment(payment_id="123", access_token="STORE-token")

        _, kwargs = mock_get.call_args
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer STORE-token")

    @patch("infrastructure.clients.mercado_pago_client.requests.post")
    def test_refund_payment_sends_the_idempotency_key(self, mock_post, unused_token):
        """A whole refund, with the token of the store and the idempotency key"""
        mock_post.return_value = _response(201, {"id": 9, "status": "approved"})

        result = MercadoPagoClient().refund_payment(
            access_token="STORE-token", payment_id="123", idempotency_key="ref-2"
        )

        self.assertEqual(result, {"id": 9, "status": "approved"})
        args, kwargs = mock_post.call_args
        self.assertEqual(args[0], "https://api.mercadopago.com/v1/payments/123/refunds")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer STORE-token")
        self.assertEqual(kwargs["headers"]["X-Idempotency-Key"], "ref-2")
        self.assertEqual(kwargs["json"], {})
        self.assertIn("timeout", kwargs)

    @patch("infrastructure.clients.mercado_pago_client.requests.post")
    def test_refund_payment_raises_on_error(self, mock_post, unused_token):
        """A refused refund, such as a store with no balance, surfaces as an error"""
        mock_post.return_value = _response(400, {"message": "insufficient balance"})

        with self.assertRaises(requests.HTTPError):
            MercadoPagoClient().refund_payment(
                access_token="STORE-token", payment_id="123", idempotency_key="ref-2"
            )

    @patch("infrastructure.clients.mercado_pago_client.ApiConfig")
    @patch("infrastructure.clients.mercado_pago_client.requests.post")
    def test_exchange_code_sends_the_application_credentials(self, mock_post, config, unused_token):
        """The code is traded with the client id, the secret and the redirect uri"""
        config.mercado_pago_client_id.return_value = "client-1"
        config.mercado_pago_client_secret.return_value = "secret-1"
        config.mercado_pago_oauth_redirect_url.return_value = "https://api.test/callback"
        mock_post.return_value = _response(200, TOKENS)

        self.assertEqual(MercadoPagoClient().exchange_code(code="TG-code"), TOKENS)

        args, kwargs = mock_post.call_args
        self.assertEqual(args[0], "https://api.mercadopago.com/oauth/token")
        self.assertEqual(
            kwargs["json"],
            {
                "client_id": "client-1",
                "client_secret": "secret-1",
                "grant_type": "authorization_code",
                "code": "TG-code",
                "redirect_uri": "https://api.test/callback",
            },
        )
        self.assertNotIn("Authorization", kwargs["headers"])
        self.assertIn("timeout", kwargs)

    @patch("infrastructure.clients.mercado_pago_client.ApiConfig")
    @patch("infrastructure.clients.mercado_pago_client.requests.post")
    def test_refresh_token_sends_the_refresh_grant(self, mock_post, config, unused_token):
        """The renewal sends the refresh token with the application credentials"""
        config.mercado_pago_client_id.return_value = "client-1"
        config.mercado_pago_client_secret.return_value = "secret-1"
        mock_post.return_value = _response(200, TOKENS)

        MercadoPagoClient().refresh_token(refresh_token="TG-refresh")

        _, kwargs = mock_post.call_args
        self.assertEqual(
            kwargs["json"],
            {
                "client_id": "client-1",
                "client_secret": "secret-1",
                "grant_type": "refresh_token",
                "refresh_token": "TG-refresh",
            },
        )

    @patch("infrastructure.clients.mercado_pago_client.requests.post")
    def test_exchange_code_raises_on_error(self, mock_post, unused_token):
        """A refused code surfaces as a requests error"""
        mock_post.return_value = _response(400, {"error": "invalid_grant"})

        with self.assertRaises(requests.HTTPError):
            MercadoPagoClient().exchange_code(code="bad")

    @patch("infrastructure.clients.mercado_pago_client.requests.get")
    def test_search_payments_asks_by_our_reference_with_the_token_of_the_store(
        self, mock_get, unused_token
    ):
        """GET /v1/payments/search?external_reference=..., newest first, the results come back"""
        results = [
            {"id": 1, "status": "in_process", "date_created": "2026-11-03T19:19:50.000-03:00"}
        ]
        mock_get.return_value = _response(200, {"results": results, "paging": {"total": 1}})

        found = MercadoPagoClient().search_payments(
            external_reference="ref-1", access_token="STORE-token"
        )

        self.assertEqual(found, results)
        args, kwargs = mock_get.call_args
        self.assertEqual(args[0], "https://api.mercadopago.com/v1/payments/search")
        self.assertEqual(kwargs["params"]["external_reference"], "ref-1")
        self.assertEqual(kwargs["params"]["sort"], "date_created")
        self.assertEqual(kwargs["params"]["criteria"], "desc")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer STORE-token")
        self.assertIn("timeout", kwargs)

    @patch("infrastructure.clients.mercado_pago_client.requests.get")
    def test_search_payments_without_a_payment_answers_an_empty_list(self, mock_get, unused_token):
        """A checkout nobody paid is an answer, not an error"""
        mock_get.return_value = _response(200, {"results": [], "paging": {"total": 0}})

        self.assertEqual(
            MercadoPagoClient().search_payments(external_reference="ref-1", access_token="t"), []
        )

    @patch("infrastructure.clients.mercado_pago_client.requests.get")
    def test_search_payments_of_another_shape_is_a_failed_query(self, mock_get, unused_token):
        """The root as a list, or results that are not a list: nothing is said about the
        payments, so it is an error the service reads as 'could not ask', never 'none'"""
        for body in ([{"id": 1}], {"results": "x"}, {"results": None}, {}, "text", None):
            with self.subTest(body=body):
                mock_get.return_value = _response(200, body)

                with self.assertRaises(requests.RequestException):
                    MercadoPagoClient().search_payments(
                        external_reference="ref-1", access_token="t"
                    )

    @patch("infrastructure.clients.mercado_pago_client.requests.get")
    def test_search_payments_raises_when_the_gateway_fails(self, mock_get, unused_token):
        """5xx surfaces as a requests error, which the service reads as 'could not ask'"""
        mock_get.return_value = _response(503)

        with self.assertRaises(requests.HTTPError):
            MercadoPagoClient().search_payments(external_reference="ref-1", access_token="t")
