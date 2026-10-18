"""
@module: test_nominatim_client
"""

from unittest import TestCase
from unittest.mock import MagicMock, patch

import requests

from infrastructure.clients.nominatim_client import NominatimClient

QUERY = "Avenida Ipiranga, 100, Porto Alegre, RS, Brasil"
PLACE = {
    "place_id": 1,
    "lat": "-30.048233",
    "lon": "-51.225717",
    "display_name": "Avenida Ipiranga, Porto Alegre, RS, Brasil",
}


def _response(status_code: int, payload=None) -> MagicMock:
    """Build a fake requests response with the given status and body."""
    response = MagicMock()
    response.status_code = status_code
    response.json.return_value = payload

    if status_code >= 400:
        response.raise_for_status.side_effect = requests.HTTPError(str(status_code))

    return response


class TestNominatimClient(TestCase):
    """Test NominatimClient class"""

    def setUp(self):
        self.sut = NominatimClient()

    @patch("infrastructure.clients.nominatim_client.requests.get")
    def test_search_returns_the_first_place(self, mock_get):
        """A known address answers with the first match of the list"""
        mock_get.return_value = _response(200, [PLACE, {"lat": "0", "lon": "0"}])

        result = self.sut.search(query=QUERY)

        self.assertEqual(result, PLACE)

    @patch("infrastructure.clients.nominatim_client.requests.get")
    def test_search_sends_the_user_agent(self, mock_get):
        """The usage policy blocks a request with no User-Agent, so one is always sent"""
        mock_get.return_value = _response(200, [PLACE])

        self.sut.search(query=QUERY)

        _, kwargs = mock_get.call_args
        self.assertEqual(kwargs["headers"]["User-Agent"], "BattleZone/1.0 (battlezone.net.br)")

    @patch("infrastructure.clients.nominatim_client.ApiConfig.nominatim_user_agent")
    @patch("infrastructure.clients.nominatim_client.requests.get")
    def test_search_takes_the_user_agent_from_the_config(self, mock_get, mock_user_agent):
        """Whoever runs the deployment can identify itself with its own name"""
        mock_user_agent.return_value = "Outro/2.0 (outro.example)"
        mock_get.return_value = _response(200, [PLACE])

        NominatimClient().search(query=QUERY)

        _, kwargs = mock_get.call_args
        self.assertEqual(kwargs["headers"]["User-Agent"], "Outro/2.0 (outro.example)")

    @patch("infrastructure.clients.nominatim_client.requests.get")
    def test_search_calls_the_endpoint_with_the_expected_params(self, mock_get):
        """One result, json, Brazil only, and it never hangs"""
        mock_get.return_value = _response(200, [PLACE])

        self.sut.search(query=QUERY)

        args, kwargs = mock_get.call_args
        self.assertEqual(args[0], "https://nominatim.openstreetmap.org/search")
        self.assertEqual(kwargs["params"]["q"], QUERY)
        self.assertEqual(kwargs["params"]["format"], "json")
        self.assertEqual(kwargs["params"]["limit"], 1)
        self.assertEqual(kwargs["params"]["countrycodes"], "br")
        self.assertEqual(kwargs["timeout"], 10)

    @patch("infrastructure.clients.nominatim_client.requests.get")
    def test_search_of_an_unknown_address(self, mock_get):
        """An empty list means the address was not found, not that the geocoder failed"""
        mock_get.return_value = _response(200, [])

        self.assertIsNone(self.sut.search(query="Rua Que Nao Existe, 1, Porto Alegre, RS, Brasil"))

    @patch("infrastructure.clients.nominatim_client.requests.get")
    def test_search_when_the_geocoder_fails(self, mock_get):
        """A server error is raised, so the service can answer 503"""
        mock_get.return_value = _response(500)

        with self.assertRaises(requests.HTTPError):
            self.sut.search(query=QUERY)

    @patch("infrastructure.clients.nominatim_client.requests.get")
    def test_search_when_the_geocoder_is_unreachable(self, mock_get):
        """A connection failure reaches the caller as a RequestException"""
        mock_get.side_effect = requests.ConnectionError("no route to host")

        with self.assertRaises(requests.RequestException):
            self.sut.search(query=QUERY)
