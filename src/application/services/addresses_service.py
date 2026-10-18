"""
@module: address service class
"""

import logging
import re
from decimal import Decimal, InvalidOperation
from typing import Optional

import requests

from application.domain.models.address import Address
from infrastructure.clients.brasil_api_client import BrasilApiClient
from infrastructure.clients.nominatim_client import NominatimClient
from utils.exceptions.common_exceptions import (
    ExternalServiceException,
    NotFoundException,
)

logger = logging.getLogger(__name__)

ZIP_CODE_DIGITS = 8
COUNTRY = "Brasil"

# The geocoder allows one request per second for the whole application, and
# the public endpoint is reachable without a login, so the same zip code must
# never be geocoded twice. A zip code does not move, which makes the answer
# safe to keep for the life of the process.
_LOCATED_ZIP_CODES: dict[str, Address] = {}
# The cache is a convenience, not storage: past this many entries it is
# dropped whole, so a long-running process cannot grow without bound.
_LOCATED_ZIP_CODES_LIMIT = 512


class AddressesService:
    """Address service class

    It talks to two directories, each for one job. The zip code directory
    completes what the user is typing, and the geocoder turns a finished
    address into a point on the map. They are not interchangeable: a zip code
    resolves to the centre of the city it belongs to, which would place every
    store of a city at the very same spot.
    """

    def __init__(
        self,
        brasil_api_client: Optional[BrasilApiClient] = None,
        nominatim_client: Optional[NominatimClient] = None,
    ):
        self._brasil_api_client = brasil_api_client or BrasilApiClient()
        self._nominatim_client = nominatim_client or NominatimClient()

    def find_by_zip_code(self, zip_code: str) -> Address:
        """Resolve a zip code into the street, city and state it belongs to

        The result is meant to prefill a form, never to replace what the user
        types: the directory has no house number and some zip codes cover a
        whole city, answering with an empty street.

        It carries no coordinates on purpose. At this point the user has not
        typed the house number yet, so geocoding here would both waste a call
        and answer with a position too coarse to rank stores by distance.

        Args:
            zip_code (str): zip code, with or without formatting
        Returns:
            Address: address of the zip code, without an id and without coordinates
        Raises:
            NotFoundException: the zip code has 8 digits but does not exist
            ExternalServiceException: the directory is unreachable
        """
        digits = re.sub(r"\D", "", zip_code or "")

        if len(digits) != ZIP_CODE_DIGITS:
            raise NotFoundException("Zip code not found.")

        try:
            payload = self._brasil_api_client.get_address(zip_code=digits)
        except requests.RequestException as exc:
            logger.error("Zip code directory is unreachable: %s", exc)
            raise ExternalServiceException(
                "The zip code service is unavailable. Fill the address manually."
            ) from exc

        if not payload:
            raise NotFoundException("Zip code not found.")

        return Address(
            street=payload.get("street") or "",
            city=payload.get("city") or "",
            state=(payload.get("state") or "").upper(),
            zip_code=digits,
        )

    def locate(self, address: Address) -> tuple[Optional[Decimal], Optional[Decimal]]:
        """Geocode a complete address into the point it sits on

        The street of the project already carries the house number, because
        the form field is "Rua e número", so the query the geocoder gets is
        precise enough to tell two stores of the same city apart.

        There is no coarser fallback: an address the geocoder does not know
        answers empty, and empty is better than the centre of the city, which
        would show up in the ranking as a wrong distance instead of a missing
        one.

        Args:
            address (Address): complete address, street with the house number
        Returns:
            tuple[Optional[Decimal], Optional[Decimal]]: latitude and longitude,
                both None when the address cannot be located
        Raises:
            ExternalServiceException: the geocoder is unreachable
        """
        query = self._build_query(address)

        try:
            place = self._nominatim_client.search(query=query)
        except requests.RequestException as exc:
            logger.error("Geocoder is unreachable: %s", exc)
            raise ExternalServiceException(
                "The geocoding service is unavailable. Try again later."
            ) from exc

        if not place:
            return None, None

        latitude = self._to_decimal(place.get("lat"))
        longitude = self._to_decimal(place.get("lon"))

        if latitude is None or longitude is None:
            return None, None

        return latitude, longitude

    def locate_zip_code(self, zip_code: str) -> Address:
        """Resolve a zip code straight into the point it sits on

        This is what a person uses to say where they are when the browser
        cannot tell: on a desktop there is no GPS, so the position is guessed
        from the network and can land kilometres away, in the wrong
        neighbourhood. A zip code is typed by hand and lands on the right
        street.

        A zip code that the geocoder cannot place answers 404 instead of
        falling back to the centre of the city. The centre would come back as
        a confident position that is wrong by kilometres, which is the very
        problem this method exists to fix.

        Args:
            zip_code (str): zip code, with or without formatting
        Returns:
            Address: address of the zip code, with its coordinates filled
        Raises:
            NotFoundException: the zip code does not exist or cannot be placed
            ExternalServiceException: the directory or the geocoder is unreachable
        """
        digits = re.sub(r"\D", "", zip_code or "")
        cached = _LOCATED_ZIP_CODES.get(digits)

        if cached is not None:
            return cached

        address = self.find_by_zip_code(zip_code=digits)
        latitude, longitude = self.locate(address=address)

        if latitude is None or longitude is None:
            raise NotFoundException("Could not locate this zip code on the map.")

        located = address.model_copy(
            update={"latitude": latitude, "longitude": longitude}
        )

        if len(_LOCATED_ZIP_CODES) >= _LOCATED_ZIP_CODES_LIMIT:
            _LOCATED_ZIP_CODES.clear()

        _LOCATED_ZIP_CODES[digits] = located

        return located

    @staticmethod
    def _build_query(address: Address) -> str:
        """Write the address the way the geocoder reads it.

        Args:
            address (Address): address to be written out
        Returns:
            str: street with the house number, city, state and country,
                separated by commas
        """
        parts = [address.street, address.city, address.state, COUNTRY]

        return ", ".join(part.strip() for part in parts if part and part.strip())

    @staticmethod
    def _to_decimal(value: Optional[str]) -> Optional[Decimal]:
        """Turn a coordinate answered as text into a Decimal.

        Args:
            value (Optional[str]): coordinate as the geocoder answered it
        Returns:
            Optional[Decimal]: the coordinate, or None when it is absent or junk
        """
        if value is None or value == "":
            return None

        try:
            return Decimal(str(value))
        except InvalidOperation:
            logger.error("Geocoder answered an unreadable coordinate: %s", value)
            return None
