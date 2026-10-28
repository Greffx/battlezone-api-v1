"""
@module: test_mercado_pago_client
"""

from unittest import TestCase
from unittest.mock import MagicMock, patch

import requests

from infrastructure.clients.mercado_pago_client import MercadoPagoClient

PREFERENCE = {
    "id": "pref-1",
    "init_point": "https://www.mercadopago.com.br/checkout/v1/redirect?pref_id=pref-1",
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
    def test_create_preference_returns_the_preference(self, mock_post, _token):
        """The created preference is handed back as the gateway answered it"""
        mock_post.return_value = _response(201, PREFERENCE)

        self.assertEqual(self._create(), PREFERENCE)

    @patch("infrastructure.clients.mercado_pago_client.requests.post")
    def test_create_preference_sends_token_reference_and_price(self, mock_post, _token):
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
    def test_create_preference_excludes_cards(self, mock_post, _token):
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
    def test_create_preference_auto_return_only_on_https(self, mock_post, _token):
        """The gateway refuses auto_return with a plain http back url"""
        mock_post.return_value = _response(201, PREFERENCE)

        self._create(back_url="http://localhost:5173/planos")
        _, kwargs = mock_post.call_args
        self.assertNotIn("auto_return", kwargs["json"])

        self._create(back_url="https://battlezone.net.br/planos")
        _, kwargs = mock_post.call_args
        self.assertEqual(kwargs["json"]["auto_return"], "approved")

    @patch("infrastructure.clients.mercado_pago_client.requests.post")
    def test_create_preference_notification_url_only_when_set(self, mock_post, _token):
        """Without a notification url the gateway uses the one on its panel"""
        mock_post.return_value = _response(201, PREFERENCE)

        self._create()
        _, kwargs = mock_post.call_args
        self.assertNotIn("notification_url", kwargs["json"])

        self._create(notification_url="https://api.battlezone.net.br/webhooks/mercadopago")
        _, kwargs = mock_post.call_args
        self.assertEqual(
            kwargs["json"]["notification_url"],
            "https://api.battlezone.net.br/webhooks/mercadopago",
        )

    @patch("infrastructure.clients.mercado_pago_client.requests.post")
    def test_create_preference_raises_on_error(self, mock_post, _token):
        """A refused request surfaces as a requests error for the service to map"""
        mock_post.return_value = _response(400, {"message": "invalid"})

        with self.assertRaises(requests.HTTPError):
            self._create()

    @patch("infrastructure.clients.mercado_pago_client.requests.get")
    def test_get_payment_reads_the_payment(self, mock_get, _token):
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
    def test_get_payment_raises_on_error(self, mock_get, _token):
        """An unknown payment surfaces as a requests error"""
        mock_get.return_value = _response(404)

        with self.assertRaises(requests.HTTPError):
            MercadoPagoClient().get_payment(payment_id="999")
