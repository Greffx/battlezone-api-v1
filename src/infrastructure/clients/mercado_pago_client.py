"""
@module: mercado pago client
"""

import logging
from typing import Optional

import requests

from utils.config import ApiConfig

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT_SECONDS = 30

# Card payments are still under discussion, so the checkout offers what the
# previous gateway offered: Pix and boleto.
EXCLUDED_PAYMENT_TYPES = [
    {"id": "credit_card"},
    {"id": "debit_card"},
    {"id": "prepaid_card"},
]


class MercadoPagoClient:
    """Mercado Pago client, the payment gateway of the plan subscriptions"""

    def __init__(self):
        self._access_token = ApiConfig.mercado_pago_access_token()
        self._base_url = "https://api.mercadopago.com"

    def create_preference(
        self,
        *,
        title: str,
        unit_price: float,
        external_reference: str,
        back_url: str,
        notification_url: Optional[str] = None,
    ) -> dict:
        """Create a Checkout Pro preference for a single item

        Args:
            title (str): item title shown on the checkout
            unit_price (float): price in reais
            external_reference (str): our reference, sent back on the payment
            back_url (str): page the buyer returns to after the checkout
            notification_url (Optional[str]): webhook url, when not set on the panel
        Returns:
            dict: the created preference, with the checkout url in init_point
        Raises:
            requests.RequestException: the gateway is unreachable or refused the request
        """
        body = {
            "items": [
                {
                    "title": title,
                    "quantity": 1,
                    "currency_id": "BRL",
                    "unit_price": unit_price,
                }
            ],
            "external_reference": external_reference,
            "back_urls": {
                "success": back_url,
                "pending": back_url,
                "failure": back_url,
            },
            "payment_methods": {
                "excluded_payment_types": EXCLUDED_PAYMENT_TYPES,
            },
        }

        # The gateway refuses auto_return when the success url is not https,
        # which is the case of every local environment.
        if back_url.startswith("https://"):
            body["auto_return"] = "approved"

        if notification_url:
            body["notification_url"] = notification_url

        response = requests.post(
            f"{self._base_url}/checkout/preferences",
            headers=self._headers(),
            json=body,
            timeout=REQUEST_TIMEOUT_SECONDS,
        )

        response.raise_for_status()

        return response.json()

    def get_payment(self, payment_id: str) -> dict:
        """Read a payment as the gateway holds it

        Args:
            payment_id (str): payment id received on the webhook
        Returns:
            dict: payment, with status, external_reference and transaction_amount
        Raises:
            requests.RequestException: the gateway is unreachable or refused the request
        """
        response = requests.get(
            f"{self._base_url}/v1/payments/{payment_id}",
            headers=self._headers(),
            timeout=REQUEST_TIMEOUT_SECONDS,
        )

        response.raise_for_status()

        return response.json()

    def _headers(self) -> dict:
        """Authorization headers of every request

        Returns:
            dict: request headers
        """
        return {
            "Authorization": f"Bearer {self._access_token}",
            "Content-Type": "application/json",
        }
