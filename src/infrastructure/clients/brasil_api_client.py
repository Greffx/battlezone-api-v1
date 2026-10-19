"""
@module: brasil api client
"""

import logging
from http import HTTPStatus
from typing import Optional

import requests

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT_SECONDS = 10


class BrasilApiClient:
    """BrasilAPI client, the public Brazilian zip code directory

    Version 2 of the zip code endpoint answers street, city and state, and
    also the coordinates of the zip code when the underlying provider knows
    them, which keeps the address and its position in a single call.
    """

    def __init__(self):
        self._base_url = "https://brasilapi.com.br/api/cep/v2"

    def get_address(self, zip_code: str) -> Optional[dict]:
        """Look a zip code up in the directory

        Args:
            zip_code (str): zip code with digits only
        Returns:
            Optional[dict]: address payload, or None when the zip code is unknown
        Raises:
            requests.RequestException: the directory is unreachable
        """
        response = requests.get(
            f"{self._base_url}/{zip_code}",
            timeout=REQUEST_TIMEOUT_SECONDS,
        )

        # An unknown zip code answers 404, which is an answer and not an
        # outage: the caller decides what a missing zip code means.
        if response.status_code == HTTPStatus.NOT_FOUND:
            logger.info("Zip code %s is unknown to the directory.", zip_code)
            return None

        response.raise_for_status()

        return response.json()
