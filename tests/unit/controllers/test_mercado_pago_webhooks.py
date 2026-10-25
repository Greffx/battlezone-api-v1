"""
@module: test_mercado_pago_webhooks
"""

import hashlib
import hmac
from unittest.mock import patch

from utils.exceptions.common_exceptions import ExternalServiceException

from tests.unit.unit_support import ApiTestCase

SECRET = "webhook-secret"
URL = "/webhooks/mercadopago?data.id=123&type=payment"


def _headers(data_id="123", secret=SECRET) -> dict:
    """Headers of a notification signed the way the gateway does"""
    ts = "1704908010"
    manifest = f"id:{data_id};request-id:req-1;ts:{ts};"
    digest = hmac.new(secret.encode(), manifest.encode(), hashlib.sha256).hexdigest()
    return {"x-signature": f"ts={ts},v1={digest}", "x-request-id": "req-1"}


@patch(
    "api.validation.mercado_pago_signature.ApiConfig.mercado_pago_webhook_secret",
    return_value=SECRET,
)
@patch("api.webhooks.mercado_pago_webhooks.SubscriptionsService")
class TestMercadoPagoWebhooks(ApiTestCase):
    """Test the Mercado Pago webhook"""

    def test_payment_notification_confirms_the_payment(self, mock_service, _secret):
        """A signed payment notification confirms the payment by its id"""
        response = self.client.post(URL, headers=_headers(), json={"type": "payment"})

        self.assertEqual(response.status_code, 200)
        mock_service.return_value.confirm_payment.assert_called_once_with(payment_id="123")

    def test_other_notification_is_acknowledged(self, mock_service, _secret):
        """A signed notification of another type answers 200 and does nothing"""
        response = self.client.post(
            "/webhooks/mercadopago?data.id=123&type=plan",
            headers=_headers(),
        )

        self.assertEqual(response.status_code, 200)
        mock_service.return_value.confirm_payment.assert_not_called()

    def test_invalid_signature_returns_401(self, mock_service, _secret):
        """A notification signed with another secret is refused"""
        response = self.client.post(URL, headers=_headers(secret="other"))

        self.assertEqual(response.status_code, 401)
        mock_service.return_value.confirm_payment.assert_not_called()

    def test_missing_signature_returns_401(self, mock_service, _secret):
        """A notification with no signature is refused"""
        response = self.client.post(URL, json={"type": "payment", "data": {"id": "123"}})

        self.assertEqual(response.status_code, 401)
        mock_service.return_value.confirm_payment.assert_not_called()

    def test_signature_of_another_payment_returns_401(self, mock_service, _secret):
        """A signature taken from one payment does not confirm another"""
        response = self.client.post(URL, headers=_headers(data_id="999"))

        self.assertEqual(response.status_code, 401)
        mock_service.return_value.confirm_payment.assert_not_called()

    def test_unset_secret_returns_401(self, mock_service, secret):
        """Without a configured secret every notification is refused"""
        secret.return_value = None

        response = self.client.post(URL, headers=_headers())

        self.assertEqual(response.status_code, 401)
        mock_service.return_value.confirm_payment.assert_not_called()

    def test_gateway_unavailable_returns_503(self, mock_service, _secret):
        """A gateway outage answers 503, so the notification is resent"""
        mock_service.return_value.confirm_payment.side_effect = ExternalServiceException(
            "The payment gateway is unavailable. Try again later."
        )

        response = self.client.post(URL, headers=_headers())

        self.assertEqual(response.status_code, 503)
