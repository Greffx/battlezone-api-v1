"""
@module: via cep client
"""

import logging
from typing import Optional

import requests

logger = logging.getLogger(__name__)


class ViaCepClient:
    """ViaCEP client, the public Brazilian zip code directory"""

    def __init__(self):
        self._base_url = "https://viacep.com.br/ws"

    def get_address(self, zip_code: str) -> Optional[dict]:
        """Look a zip code up in the directory

        Args:
            zip_code (str): zip code with digits only
        Returns:
            Optional[dict]: address payload, or None when the zip code is unknown
        Raises:
            requests.RequestException: the directory is unreachable
        """
        response = requests.get(f"{self._base_url}/{zip_code}/json/", timeout=10)
        response.raise_for_status()

        payload = response.json()

        # An unknown zip code answers 200 with {"erro": "true"} instead of a 404.
        if payload.get("erro"):
            return None

        return payload
