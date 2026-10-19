"""
@module: test_brasil_api_client
"""

from unittest import TestCase
from unittest.mock import MagicMock, patch

import requests

from infrastructure.clients.brasil_api_client import BrasilApiClient

PAYLOAD = {
    "cep": "90160091",
    "state": "RS",
    "city": "Porto Alegre",
    "neighborhood": "Azenha",
    "street": "Avenida Ipiranga",
    "service": "open-cep",
    "location": {
        "type": "Point",
        "coordinates": {"longitude": "-51.23019", "latitude": "-30.03283"},
    },
}


def _response(status_code: int, payload: dict = None) -> MagicMock:
    """Build a fake requests response with the given status and body."""
    response = MagicMock()
    response.status_code = status_code
    response.json.return_value = payload

    if status_code >= 400:
        response.raise_for_status.side_effect = requests.HTTPError(str(status_code))

    return response


class TestBrasilApiClient(TestCase):
    """Test BrasilApiClient class"""

    def setUp(self):
        self.sut = BrasilApiClient()

    @patch("infrastructure.clients.brasil_api_client.requests.get")
    def test_get_address_returns_the_payload(self, mock_get):
        """A known zip code answers the whole payload, coordinates included"""
        mock_get.return_value = _response(200, PAYLOAD)

        result = self.sut.get_address(zip_code="90160091")

        self.assertEqual(result, PAYLOAD)

    @patch("infrastructure.clients.brasil_api_client.requests.get")
    def test_get_address_calls_the_v2_endpoint_with_a_timeout(self, mock_get):
        """Version 2 is the one that carries coordinates, and it never hangs"""
        mock_get.return_value = _response(200, PAYLOAD)

        self.sut.get_address(zip_code="90160091")

        args, kwargs = mock_get.call_args
        self.assertEqual(args[0], "https://brasilapi.com.br/api/cep/v2/90160091")
        self.assertEqual(kwargs["timeout"], 10)

    @patch("infrastructure.clients.brasil_api_client.requests.get")
    def test_get_address_of_an_unknown_zip_code(self, mock_get):
        """A 404 means the zip code does not exist, not that the directory failed"""
        mock_get.return_value = _response(404, {"message": "CEP não encontrado."})

        self.assertIsNone(self.sut.get_address(zip_code="99999999"))

    @patch("infrastructure.clients.brasil_api_client.requests.get")
    def test_get_address_when_the_directory_fails(self, mock_get):
        """A server error is raised, so the service can answer 503"""
        mock_get.return_value = _response(500)

        with self.assertRaises(requests.HTTPError):
            self.sut.get_address(zip_code="90160091")

    @patch("infrastructure.clients.brasil_api_client.requests.get")
    def test_get_address_when_the_directory_is_unreachable(self, mock_get):
        """A connection failure reaches the caller as a RequestException"""
        mock_get.side_effect = requests.ConnectionError("no route to host")

        with self.assertRaises(requests.RequestException):
            self.sut.get_address(zip_code="90160091")
