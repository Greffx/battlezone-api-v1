"""
@module: address service class
"""

import logging
import re
from typing import Optional

import requests

from application.domain.models.address import Address
from infrastructure.clients.via_cep_client import ViaCepClient
from utils.exceptions.common_exceptions import (
    ExternalServiceException,
    NotFoundException,
)

logger = logging.getLogger(__name__)

ZIP_CODE_DIGITS = 8


class AddressesService:
    """Address service class"""

    def __init__(self, via_cep_client: Optional[ViaCepClient] = None):
        self._via_cep_client = via_cep_client or ViaCepClient()

    def find_by_zip_code(self, zip_code: str) -> Address:
        """Resolve a zip code into the street, city and state it belongs to

        The result is meant to prefill a form, never to replace what the user
        types: the directory has no house number and some zip codes cover a
        whole city, answering with an empty street.

        Args:
            zip_code (str): zip code, with or without formatting
        Returns:
            Address: address of the zip code, without an id
        Raises:
            NotFoundException: the zip code has 8 digits but does not exist
            ExternalServiceException: the directory is unreachable
        """
        digits = re.sub(r"\D", "", zip_code or "")

        if len(digits) != ZIP_CODE_DIGITS:
            raise NotFoundException("Zip code not found.")

        try:
            payload = self._via_cep_client.get_address(zip_code=digits)
        except requests.RequestException as exc:
            logger.error("Zip code directory is unreachable: %s", exc)
            raise ExternalServiceException(
                "The zip code service is unavailable. Fill the address manually."
            ) from exc

        if not payload:
            raise NotFoundException("Zip code not found.")

        return Address(
            street=payload.get("logradouro") or "",
            city=payload.get("localidade") or "",
            state=(payload.get("uf") or "").upper(),
            zip_code=digits,
        )
