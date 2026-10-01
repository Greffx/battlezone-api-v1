"""
@module: abacate pay client
"""

import logging

import requests

from utils.config import ApiConfig

logger = logging.getLogger(__name__)


class AbacatePayClient:
    """Abacate Pay client"""

    def __init__(self):
        self._api_key = ApiConfig.abacate_pay_key()
        self._base_url = "https://api.abacatepay.com/v2"

    def create_checkout(
        self,
        product_id: str,
        external_id: str,
    ) -> dict:

        response = requests.post(
            f"{self._base_url}/checkouts/create",
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
            },
            json={
                "items": [
                    {
                        "id": product_id,
                        "quantity": 1,
                    }
                ],
                "externalId": external_id,
                "methods": [
                    "PIX",
                    "CARD",
                    "BOLETO",
                ],
            },
            timeout=60,
        )

        response.raise_for_status()

        return response.json()
