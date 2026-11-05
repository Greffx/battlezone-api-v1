"""
@module: test_digimon_client

The client of the Digimon Card Game (digimoncard.io). The payloads are cut from what the
API answered on 05/11/2026; the HTTP is replaced, so no test touches the network.
"""

from unittest import TestCase
from unittest.mock import MagicMock, patch

import requests

from application.domain.enums.card_game import CardGame
from infrastructure.clients.card_image_client import USER_AGENT
from infrastructure.clients.digimon_client import CODES_PER_CALL, NO_CARDS_ERROR, DigimonClient

AGUMON = {
    "name": "Agumon",
    "type": "Digimon",
    "id": "BT1-010",
    "set_name": ["25th Special Memorial Pack", "BT-01: Booster New Evolution"],
}
YOKOMON = {"name": "Yokomon", "type": "Digi-Egg", "id": "BT1-001", "set_name": ["BT-01"]}


def _response(status_code: int, payload=None, text: str = "") -> MagicMock:
    """A fake requests response."""
    response = MagicMock()
    response.status_code = status_code
    response.json.return_value = payload
    response.text = text

    if status_code >= 400:
        response.raise_for_status.side_effect = requests.HTTPError(str(status_code))

    return response


@patch("infrastructure.clients.digimon_client._PACE")
@patch("infrastructure.clients.digimon_client.requests.get")
class TestDigimonClient(TestCase):
    """DigimonClient"""

    def test_search_asks_by_name_in_the_game_series_and_builds_the_cards(self, mock_get, _pace):
        """The name goes in `n`, the series is fixed, the picture is the CDN one of the
        number and the first product is the set"""
        mock_get.return_value = _response(200, [AGUMON, YOKOMON])

        cards = DigimonClient().search("agumon")

        args, kwargs = mock_get.call_args
        self.assertEqual(args[0], "https://digimoncard.io/api-public/search")
        self.assertEqual(kwargs["params"], {"n": "agumon", "series": "Digimon Card Game"})
        self.assertEqual(kwargs["timeout"], 10)
        self.assertEqual(kwargs["headers"]["User-Agent"], USER_AGENT)
        self.assertEqual(
            [(c.game, c.api_id, c.name, c.image_url, c.type, c.set_name) for c in cards],
            [
                (CardGame.DIGIMON, "BT1-010", "Agumon",
                 "https://images.digimoncard.io/images/cards/BT1-010.jpg", "Digimon",
                 "25th Special Memorial Pack"),
                (CardGame.DIGIMON, "BT1-001", "Yokomon",
                 "https://images.digimoncard.io/images/cards/BT1-001.jpg", "Digi-Egg", "BT-01"),
            ],
        )
        self.assertTrue(cards.complete)

    def test_search_skips_a_bad_card_and_keeps_the_others(self, mock_get, _pace):
        """A card with no number is skipped, one with no product has an empty set"""
        no_set = {"name": "Koromon", "type": "Digi-Egg", "id": "BT1-002", "set_name": None}
        mock_get.return_value = _response(200, [{"name": "No number", "type": "Digimon"}, no_set])

        cards = DigimonClient().search("koromon")

        self.assertEqual([(c.api_id, c.set_name) for c in cards], [("BT1-002", "")])

    def test_a_search_with_no_card_is_an_empty_answer(self, mock_get, _pace):
        """The API says it with a 400 and a message; that is not an outage"""
        mock_get.return_value = _response(400, {"error": NO_CARDS_ERROR}, NO_CARDS_ERROR)

        cards = DigimonClient().search("zzzzzz")

        self.assertEqual(list(cards), [])
        self.assertTrue(cards.complete)

    def test_another_400_is_a_failure(self, mock_get, _pace):
        """A 400 that is not the empty answer reaches the caller as an HTTP error"""
        mock_get.return_value = _response(400, {"error": "bad"}, "bad")

        with self.assertRaises(requests.HTTPError):
            DigimonClient().search("agumon")

    def test_an_outage_reaches_the_caller(self, mock_get, _pace):
        """A 500 and a dead connection are errors for the service to turn into a 502"""
        for outage in (_response(500), requests.ConnectionError("down")):
            with self.subTest(outage=repr(outage)):
                mock_get.reset_mock(return_value=True, side_effect=True)
                mock_get.side_effect = [outage]

                with self.assertRaises(requests.RequestException):
                    DigimonClient().search("agumon")

    def test_get_cards_asks_the_numbers_in_one_call(self, mock_get, _pace):
        """The numbers go comma separated in `card`"""
        mock_get.return_value = _response(200, [AGUMON, YOKOMON])

        cards = DigimonClient().get_cards(["BT1-010", "BT1-001"])

        self.assertEqual(mock_get.call_count, 1)
        self.assertEqual(
            mock_get.call_args.kwargs["params"],
            {"card": "BT1-010,BT1-001", "series": "Digimon Card Game"},
        )
        self.assertEqual([c.api_id for c in cards], ["BT1-010", "BT1-001"])

    def test_get_cards_splits_a_long_list(self, mock_get, _pace):
        """More numbers than one call takes go in more calls"""
        mock_get.return_value = _response(200, [])
        codes = [f"BT1-{number:03d}" for number in range(CODES_PER_CALL + 1)]

        DigimonClient().get_cards(codes)

        self.assertEqual(mock_get.call_count, 2)

    def test_get_cards_without_numbers_asks_nothing(self, mock_get, _pace):
        """An empty list is not a call"""
        self.assertEqual(DigimonClient().get_cards([]), [])
        mock_get.assert_not_called()

    def test_get_card_is_none_when_the_number_is_unknown(self, mock_get, _pace):
        """No such number: None, and a known one is the card"""
        mock_get.return_value = _response(400, {"error": NO_CARDS_ERROR}, NO_CARDS_ERROR)
        self.assertIsNone(DigimonClient().get_card("BT9-999"))

        mock_get.return_value = _response(200, [AGUMON])
        self.assertEqual(DigimonClient().get_card("BT1-010").name, "Agumon")

    def test_every_call_waits_for_the_pace(self, mock_get, pace):
        """The API blocks past 15 calls in 10 seconds: each call goes through the pace"""
        mock_get.return_value = _response(200, [])

        DigimonClient().search("a")
        DigimonClient().get_cards(["BT1-010"])

        self.assertEqual(pace.wait.call_count, 2)
