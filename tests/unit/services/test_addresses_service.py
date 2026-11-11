"""
@module: test_addresses_service
"""

from decimal import Decimal
from unittest import TestCase
from unittest.mock import MagicMock

import requests

from application.domain.models.address import Address
from application.services import addresses_service
from application.services.addresses_service import AddressesService
from utils.exceptions.common_exceptions import (
    ExternalServiceException,
    NotFoundException,
)

# The located zip codes are a private module cache the tests empty and fill on purpose.
# pylint: disable=protected-access

BRASIL_API_PAYLOAD = {
    "cep": "90160091",
    "state": "rs",
    "city": "Porto Alegre",
    "neighborhood": "Azenha",
    "street": "Avenida Ipiranga",
    "service": "open-cep",
    "location": {
        "type": "Point",
        "coordinates": {
            "longitude": "-51.23019",
            "latitude": "-30.03283",
        },
    },
}

ADDRESS = Address(
    street="Avenida Ipiranga, 100",
    city="Porto Alegre",
    state="RS",
    zip_code="90160091",
)

PLACE = {
    "place_id": 1,
    "lat": "-30.048233",
    "lon": "-51.225717",
    "display_name": "Avenida Ipiranga, Porto Alegre, RS, Brasil",
}


class _AddressesServiceTestCase(TestCase):
    """The service with both of its clients mocked, and the cache emptied."""

    def setUp(self):
        # The located zip codes live in a module level cache, so one test
        # would otherwise answer with what another one put there.
        addresses_service._LOCATED_ZIP_CODES.clear()
        self.client = MagicMock()
        self.nominatim_client = MagicMock()
        self.sut = AddressesService(
            brasil_api_client=self.client,
            nominatim_client=self.nominatim_client,
        )


class TestAddressesService(_AddressesServiceTestCase):
    """Test AddressesService class"""

    def test_find_by_zip_code_success(self):
        """A known zip code answers with street, city and uppercase state"""
        self.client.get_address.return_value = BRASIL_API_PAYLOAD

        address = self.sut.find_by_zip_code(zip_code="90160-091")

        self.assertEqual(address.street, "Avenida Ipiranga")
        self.assertEqual(address.city, "Porto Alegre")
        self.assertEqual(address.state, "RS")
        self.assertEqual(address.zip_code, "90160091")

    def test_find_by_zip_code_does_not_answer_coordinates(self):
        """The zip code only prefills the form: locating is a separate job"""
        self.client.get_address.return_value = BRASIL_API_PAYLOAD

        address = self.sut.find_by_zip_code(zip_code="90160091")

        self.assertIsNone(address.latitude)
        self.assertIsNone(address.longitude)

    def test_find_by_zip_code_never_calls_the_geocoder(self):
        """Prefilling a form must not spend a geocoding call"""
        self.client.get_address.return_value = BRASIL_API_PAYLOAD

        self.sut.find_by_zip_code(zip_code="90160091")

        self.nominatim_client.search.assert_not_called()

    def test_find_by_zip_code_strips_formatting(self):
        """The directory is always called with digits only"""
        self.client.get_address.return_value = BRASIL_API_PAYLOAD

        self.sut.find_by_zip_code(zip_code="90160-091")

        self.client.get_address.assert_called_once_with(zip_code="90160091")

    def test_find_by_zip_code_accepts_an_empty_street(self):
        """Zip codes covering a whole city answer without a street"""
        self.client.get_address.return_value = {**BRASIL_API_PAYLOAD, "street": ""}

        address = self.sut.find_by_zip_code(zip_code="90160091")

        self.assertEqual(address.street, "")
        self.assertEqual(address.city, "Porto Alegre")

    def test_find_by_zip_code_unknown(self):
        """A zip code the directory answered 404 for becomes a 404 here"""
        self.client.get_address.return_value = None

        with self.assertRaises(NotFoundException) as ctx:
            self.sut.find_by_zip_code(zip_code="99999999")

        self.assertEqual(ctx.exception.status_code, 404)

    def test_find_by_zip_code_with_wrong_length(self):
        """A malformed zip code never reaches the directory"""
        with self.assertRaises(NotFoundException):
            self.sut.find_by_zip_code(zip_code="123")

        self.client.get_address.assert_not_called()

    def test_find_by_zip_code_directory_down(self):
        """A directory outage answers 503, not 500"""
        self.client.get_address.side_effect = requests.RequestException("timeout")

        with self.assertRaises(ExternalServiceException) as ctx:
            self.sut.find_by_zip_code(zip_code="90160091")

        self.assertEqual(ctx.exception.status_code, 503)

    def test_locate_success(self):
        """A known address answers its coordinates as exact Decimals"""
        self.nominatim_client.search.return_value = PLACE

        latitude, longitude = self.sut.locate(address=ADDRESS)

        self.assertEqual(latitude, Decimal("-30.048233"))
        self.assertEqual(longitude, Decimal("-51.225717"))

    def test_locate_builds_the_query_with_the_whole_address(self):
        """The street already carries the house number, and the country is pinned"""
        self.nominatim_client.search.return_value = PLACE

        self.sut.locate(address=ADDRESS)

        self.nominatim_client.search.assert_called_once_with(
            query="Avenida Ipiranga, 100, Porto Alegre, RS, Brasil"
        )

    def test_locate_skips_the_empty_parts_of_the_address(self):
        """A zip code that covers a whole city has no street to write down"""
        self.nominatim_client.search.return_value = PLACE

        self.sut.locate(address=ADDRESS.model_copy(update={"street": "  "}))

        self.nominatim_client.search.assert_called_once_with(
            query="Porto Alegre, RS, Brasil"
        )

    def test_locate_address_not_found(self):
        """An address the geocoder does not know answers empty, and does not raise"""
        self.nominatim_client.search.return_value = None

        latitude, longitude = self.sut.locate(address=ADDRESS)

        self.assertIsNone(latitude)
        self.assertIsNone(longitude)

    def test_locate_with_half_a_coordinate(self):
        """One coordinate alone locates nothing, so both are dropped"""
        self.nominatim_client.search.return_value = {"lat": "-30.048233"}

        latitude, longitude = self.sut.locate(address=ADDRESS)

        self.assertIsNone(latitude)
        self.assertIsNone(longitude)

    def test_locate_with_an_unreadable_coordinate(self):
        """Junk in the coordinate field is logged and ignored, not raised"""
        self.nominatim_client.search.return_value = {"lat": "N/A", "lon": "-51.225717"}

        latitude, longitude = self.sut.locate(address=ADDRESS)

        self.assertIsNone(latitude)
        self.assertIsNone(longitude)

    def test_locate_geocoder_down(self):
        """A geocoder outage answers 503, not 500"""
        self.nominatim_client.search.side_effect = requests.RequestException("timeout")

        with self.assertRaises(ExternalServiceException) as ctx:
            self.sut.locate(address=ADDRESS)

        self.assertEqual(ctx.exception.status_code, 503)

    def test_locate_never_calls_the_zip_code_directory(self):
        """There is no coarser fallback: the zip code is not a position"""
        self.nominatim_client.search.return_value = None

        self.sut.locate(address=ADDRESS)

        self.client.get_address.assert_not_called()


class TestAddressesServiceLocateZipCode(_AddressesServiceTestCase):
    """A typed zip code is how a person corrects a position the browser got wrong"""

    def setUp(self):
        super().setUp()
        self.client.get_address.return_value = BRASIL_API_PAYLOAD
        self.nominatim_client.search.return_value = PLACE

    def test_a_known_zip_code_answers_the_point_it_sits_on(self):
        """The whole purpose: a zip code becomes a position"""
        address = self.sut.locate_zip_code(zip_code="90160-091")

        self.assertEqual(address.latitude, Decimal("-30.048233"))
        self.assertEqual(address.longitude, Decimal("-51.225717"))
        self.assertEqual(address.city, "Porto Alegre")

    def test_the_position_is_the_geocoded_one_not_the_directory_one(self):
        """The directory answers the centre of the city, which is not a position"""
        address = self.sut.locate_zip_code(zip_code="90160091")

        self.assertNotEqual(address.latitude, Decimal("-30.03283"))

    def test_the_same_zip_code_is_geocoded_only_once(self):
        """The geocoder allows one request per second for the whole application"""
        self.sut.locate_zip_code(zip_code="90160091")
        self.sut.locate_zip_code(zip_code="90160-091")

        self.nominatim_client.search.assert_called_once()

    def test_the_cache_is_shared_between_instances(self):
        """A new service is built on every request, so a per instance cache is none"""
        self.sut.locate_zip_code(zip_code="90160091")

        other = AddressesService(
            brasil_api_client=self.client,
            nominatim_client=self.nominatim_client,
        )
        other.locate_zip_code(zip_code="90160091")

        self.nominatim_client.search.assert_called_once()

    def test_the_cache_is_dropped_before_it_grows_without_bound(self):
        """A long running process must not keep every zip code ever asked"""
        addresses_service._LOCATED_ZIP_CODES.update(
            {str(index).zfill(8): ADDRESS for index in range(
                addresses_service._LOCATED_ZIP_CODES_LIMIT
            )}
        )

        self.sut.locate_zip_code(zip_code="90160091")

        self.assertEqual(len(addresses_service._LOCATED_ZIP_CODES), 1)

    def test_a_zip_code_the_geocoder_cannot_place_is_a_404(self):
        """The centre of the city would be a confident answer that is wrong"""
        self.nominatim_client.search.return_value = None

        with self.assertRaises(NotFoundException) as ctx:
            self.sut.locate_zip_code(zip_code="90160091")

        self.assertEqual(ctx.exception.status_code, 404)

    def test_a_zip_code_that_cannot_be_placed_is_not_cached(self):
        """A geocoder that was down once must be asked again next time"""
        self.nominatim_client.search.return_value = None

        with self.assertRaises(NotFoundException):
            self.sut.locate_zip_code(zip_code="90160091")

        self.assertEqual(addresses_service._LOCATED_ZIP_CODES, {})

    def test_an_unknown_zip_code_is_a_404(self):
        """Nothing to locate when the directory does not know the zip code"""
        self.client.get_address.return_value = None

        with self.assertRaises(NotFoundException):
            self.sut.locate_zip_code(zip_code="99999999")

        self.nominatim_client.search.assert_not_called()

    def test_a_malformed_zip_code_never_reaches_the_directory(self):
        """Eight digits or it is not a zip code"""
        with self.assertRaises(NotFoundException):
            self.sut.locate_zip_code(zip_code="123")

        self.client.get_address.assert_not_called()

    def test_the_geocoder_being_down_is_a_503(self):
        """An outage is not the same as a zip code that does not exist"""
        self.nominatim_client.search.side_effect = requests.RequestException("timeout")

        with self.assertRaises(ExternalServiceException) as ctx:
            self.sut.locate_zip_code(zip_code="90160091")

        self.assertEqual(ctx.exception.status_code, 503)
