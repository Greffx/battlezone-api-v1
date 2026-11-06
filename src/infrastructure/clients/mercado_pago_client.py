"""
@module: mercado pago client
"""

import logging
from datetime import datetime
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

# A registration holds its seat for a short time, so its checkout leaves out
# what clears in days (boleto and ATM): it offers Pix and cards.
REGISTRATION_EXCLUDED_PAYMENT_TYPES = [
    {"id": "ticket"},
    {"id": "atm"},
]


class MercadoPagoClient:
    """Mercado Pago client, the payment gateway of plans and registrations

    The plan subscriptions are charged with the token of the platform. The
    registrations are charged with the token of the store hosting the
    tournament, passed to each call, so the money lands in its account.
    """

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
        expires_at: Optional[datetime] = None,
    ) -> dict:
        """Create a Checkout Pro preference for a single item

        Args:
            title (str): item title shown on the checkout
            unit_price (float): price in reais
            external_reference (str): our reference, sent back on the payment
            back_url (str): page the buyer returns to after the checkout
            notification_url (Optional[str]): webhook url, when not set on the panel
            expires_at (Optional[datetime]): when the link stops taking payments,
                timezone aware; the link never expires when omitted
        Returns:
            dict: the created preference, with the checkout url in init_point
        Raises:
            requests.RequestException: the gateway is unreachable or refused the request
        """
        body = self._preference_body(
            title=title,
            unit_price=unit_price,
            external_reference=external_reference,
            back_url=back_url,
            notification_url=notification_url,
            excluded_payment_types=EXCLUDED_PAYMENT_TYPES,
        )

        if expires_at:
            body["expires"] = True
            body["expiration_date_to"] = expires_at.isoformat(timespec="milliseconds")

        return self._post_preference(body, access_token=self._access_token)

    def create_registration_preference(
        self,
        *,
        access_token: str,
        title: str,
        unit_price: float,
        marketplace_fee: float,
        external_reference: str,
        back_url: str,
        expires_at: datetime,
        notification_url: Optional[str] = None,
    ) -> dict:
        """Create the Checkout Pro preference of a registration, split with the store

        Args:
            access_token (str): token of the store that receives the payment
            title (str): item title shown on the checkout
            unit_price (float): what the player pays, in reais
            marketplace_fee (float): share of the platform, in reais
            external_reference (str): our reference, sent back on the payment
            back_url (str): page the buyer returns to after the checkout
            expires_at (datetime): when the registration stops being payable, timezone
                aware: the preference stops taking payments and the Pix it generates
                expires with it
            notification_url (Optional[str]): webhook url, when not set on the panel
        Returns:
            dict: the created preference, with the checkout url in init_point
        Raises:
            requests.RequestException: the gateway is unreachable or refused the request
        """
        body = self._preference_body(
            title=title,
            unit_price=unit_price,
            external_reference=external_reference,
            back_url=back_url,
            notification_url=notification_url,
            excluded_payment_types=REGISTRATION_EXCLUDED_PAYMENT_TYPES,
        )
        body["marketplace_fee"] = marketplace_fee
        moment = expires_at.isoformat(timespec="milliseconds")
        body["expires"] = True
        body["expiration_date_to"] = moment
        # Checkout Pro: the validity of the Pix and of the offline methods is its own field
        body["date_of_expiration"] = moment

        return self._post_preference(body, access_token=access_token)

    def get_payment(self, payment_id: str, *, access_token: Optional[str] = None) -> dict:
        """Read a payment as the gateway holds it

        Args:
            payment_id (str): payment id received on the webhook
            access_token (Optional[str]): token of the store that received the
                payment, the token of the platform when omitted
        Returns:
            dict: payment, with status, external_reference and transaction_amount
        Raises:
            requests.RequestException: the gateway is unreachable or refused the request
        """
        response = requests.get(
            f"{self._base_url}/v1/payments/{payment_id}",
            headers=self._headers(access_token or self._access_token),
            timeout=REQUEST_TIMEOUT_SECONDS,
        )

        response.raise_for_status()

        return response.json()

    def search_payments(self, *, external_reference: str, access_token: str) -> list[dict]:
        """List the payments of a checkout, newest first, by our reference

        Args:
            external_reference (str): the reference sent when the checkout was opened
            access_token (str): token of the store that received the payments
        Returns:
            list[dict]: payments, each with status, date_created (with the zone
                offset of the gateway) and external_reference; empty when none exists
        Raises:
            requests.RequestException: the gateway is unreachable, refused the request
                or answered with something that is not a list of results
        """
        response = requests.get(
            f"{self._base_url}/v1/payments/search",
            headers=self._headers(access_token),
            params={
                "external_reference": external_reference,
                "sort": "date_created",
                "criteria": "desc",
            },
            timeout=REQUEST_TIMEOUT_SECONDS,
        )

        response.raise_for_status()

        body = response.json()
        results = body.get("results") if isinstance(body, dict) else None

        # An answer of another shape says nothing about the payments, and "none" would
        # let go of a seat: it is a failed query.
        if not isinstance(results, list):
            raise requests.RequestException("Unexpected answer to the payment search.")

        return results

    def refund_payment(
        self, *, access_token: str, payment_id: str, idempotency_key: str
    ) -> dict:
        """Refund the whole of a payment

        Args:
            access_token (str): token of the store that received the payment
            payment_id (str): payment to refund
            idempotency_key (str): sent as X-Idempotency-Key, so a retry never
                refunds twice
        Returns:
            dict: the refund, as the gateway answered it
        Raises:
            requests.RequestException: the gateway is unreachable or refused the refund
        """
        headers = self._headers(access_token)
        headers["X-Idempotency-Key"] = idempotency_key

        response = requests.post(
            f"{self._base_url}/v1/payments/{payment_id}/refunds",
            headers=headers,
            json={},
            timeout=REQUEST_TIMEOUT_SECONDS,
        )

        response.raise_for_status()

        return response.json()

    def exchange_code(self, *, code: str) -> dict:
        """Trade the authorization code of a store for its tokens

        Args:
            code (str): code the gateway sent to the OAuth callback
        Returns:
            dict: access_token, refresh_token, expires_in (seconds) and user_id
        Raises:
            requests.RequestException: the gateway is unreachable or refused the code
        """
        return self._oauth_token(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": ApiConfig.mercado_pago_oauth_redirect_url(),
            }
        )

    def refresh_token(self, *, refresh_token: str) -> dict:
        """Renew the tokens of a store

        Args:
            refresh_token (str): refresh token of the store
        Returns:
            dict: access_token, refresh_token, expires_in (seconds) and user_id
        Raises:
            requests.RequestException: the gateway is unreachable or refused the renewal
        """
        return self._oauth_token(
            {"grant_type": "refresh_token", "refresh_token": refresh_token}
        )

    def _oauth_token(self, grant: dict) -> dict:
        """Call the OAuth token endpoint with the credentials of the application

        Args:
            grant (dict): grant type and its own fields
        Returns:
            dict: the tokens
        Raises:
            requests.RequestException: the gateway is unreachable or refused the grant
        """
        response = requests.post(
            f"{self._base_url}/oauth/token",
            headers={"Content-Type": "application/json"},
            json={
                "client_id": ApiConfig.mercado_pago_client_id(),
                "client_secret": ApiConfig.mercado_pago_client_secret(),
                **grant,
            },
            timeout=REQUEST_TIMEOUT_SECONDS,
        )

        response.raise_for_status()

        return response.json()

    def _post_preference(self, body: dict, *, access_token: str) -> dict:
        """Send a preference to the gateway

        Args:
            body (dict): preference body
            access_token (str): token of the account that receives the payment
        Returns:
            dict: the created preference
        Raises:
            requests.RequestException: the gateway is unreachable or refused the request
        """
        response = requests.post(
            f"{self._base_url}/checkout/preferences",
            headers=self._headers(access_token),
            json=body,
            timeout=REQUEST_TIMEOUT_SECONDS,
        )

        response.raise_for_status()

        return response.json()

    @staticmethod
    def _preference_body(
        *,
        title: str,
        unit_price: float,
        external_reference: str,
        back_url: str,
        notification_url: Optional[str],
        excluded_payment_types: list[dict],
    ) -> dict:
        """Body shared by every preference: one item, the reference and the urls

        Args:
            title (str): item title shown on the checkout
            unit_price (float): price in reais
            external_reference (str): our reference, sent back on the payment
            back_url (str): page the buyer returns to after the checkout
            notification_url (Optional[str]): webhook url, when not set on the panel
            excluded_payment_types (list[dict]): payment types left out of the checkout
        Returns:
            dict: preference body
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
                "excluded_payment_types": excluded_payment_types,
            },
        }

        # The gateway refuses auto_return when the success url is not https,
        # which is the case of every local environment.
        if back_url.startswith("https://"):
            body["auto_return"] = "approved"

        if notification_url:
            # Without it the gateway also sends the old IPN (topic=...&id=...), which
            # carries no data.id and is refused by the signature check.
            separator = "&" if "?" in notification_url else "?"
            body["notification_url"] = f"{notification_url}{separator}source_news=webhooks"

        return body

    @staticmethod
    def _headers(access_token: str) -> dict:
        """Authorization headers of a request

        Args:
            access_token (str): token of the account the request acts for
        Returns:
            dict: request headers
        """
        return {
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        }
