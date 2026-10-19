"""
@module: nominatim client
"""

import logging
from typing import Optional

import requests

from utils.config import ApiConfig

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT_SECONDS = 10


class NominatimClient:
    """Nominatim client, the OpenStreetMap geocoder

    It turns a written address into a point. Unlike a zip code directory, it
    reads the street and the house number, so two addresses in the same city
    answer with different coordinates, which is what ordering stores by
    distance needs.

    The usage policy of the public instance requires a User-Agent that
    identifies the application and refuses the request without one, so it is
    sent on every call.
    """

    def __init__(self):
        self._base_url = "https://nominatim.openstreetmap.org/search"
        self._user_agent = ApiConfig.nominatim_user_agent()

    def search(self, query: str) -> Optional[dict]:
        """Geocode a written address into the first place that matches

        Args:
            query (str): address as free text, such as "Avenida Ipiranga, 100,
                Porto Alegre, RS, Brasil"
        Returns:
            Optional[dict]: first place found, with `lat` and `lon` as text,
                or None when the geocoder knows no such address
        Raises:
            requests.RequestException: the geocoder is unreachable
        """
        response = requests.get(
            self._base_url,
            params={
                "q": query,
                "format": "json",
                "limit": 1,
                # Without it a street name shared with another country can win
                # the match and drop the store on the wrong continent.
                "countrycodes": "br",
            },
            headers={"User-Agent": self._user_agent},
            timeout=REQUEST_TIMEOUT_SECONDS,
        )

        response.raise_for_status()

        places = response.json() or []

        # An empty list is an answer, not an outage: the geocoder simply does
        # not know that address, and the caller decides what that means.
        if not places:
            logger.info("The geocoder found no place for %s.", query)
            return None

        return places[0]
