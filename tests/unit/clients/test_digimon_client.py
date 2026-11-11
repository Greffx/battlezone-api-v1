"""
@module: test_digimon_client

The client of the Digimon Card Game (digimoncard.io). The payloads are cut from what the
API answered on 05/11/2026; the HTTP is replaced, so no test touches the network.
"""

from unittest import TestCase
from unittest.mock import MagicMock, patch

import threading
import time

import requests

from application.domain.enums.card_game import CardGame
from infrastructure.clients.card_image_client import USER_AGENT
from infrastructure.clients import digimon_client
from infrastructure.clients.card_results import Pace, QueueFull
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
    # The body is read through `capped`: no declared length, and nothing left to read.
    response.headers = {}
    response.iter_content.return_value = []
    response.text = text

    if status_code >= 400:
        response.raise_for_status.side_effect = requests.HTTPError(str(status_code))

    return response


@patch("infrastructure.clients.digimon_client._PACE")
@patch("infrastructure.clients.digimon_client.requests.get")
class TestDigimonClient(TestCase):
    """DigimonClient"""

    def test_search_asks_by_name_in_the_game_series_and_builds_the_cards(
        self, mock_get, unused_pace
    ):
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

    def test_search_skips_a_bad_card_and_keeps_the_others(self, mock_get, unused_pace):
        """A card with no number is skipped, one with no product has an empty set"""
        no_set = {"name": "Koromon", "type": "Digi-Egg", "id": "BT1-002", "set_name": None}
        mock_get.return_value = _response(200, [{"name": "No number", "type": "Digimon"}, no_set])

        cards = DigimonClient().search("koromon")

        self.assertEqual([(c.api_id, c.set_name) for c in cards], [("BT1-002", "")])

    def test_a_search_with_no_card_is_an_empty_answer(self, mock_get, unused_pace):
        """The API says it with a 400 and a message; that is not an outage"""
        mock_get.return_value = _response(400, {"error": NO_CARDS_ERROR}, NO_CARDS_ERROR)

        cards = DigimonClient().search("zzzzzz")

        self.assertEqual(list(cards), [])
        self.assertTrue(cards.complete)

    def test_another_400_is_a_failure(self, mock_get, unused_pace):
        """A 400 that is not the empty answer reaches the caller as an HTTP error"""
        mock_get.return_value = _response(400, {"error": "bad"}, "bad")

        with self.assertRaises(requests.HTTPError):
            DigimonClient().search("agumon")

    def test_an_outage_reaches_the_caller(self, mock_get, unused_pace):
        """A 500 and a dead connection are errors for the service to turn into a 502"""
        for outage in (_response(500), requests.ConnectionError("down")):
            with self.subTest(outage=repr(outage)):
                mock_get.reset_mock(return_value=True, side_effect=True)
                mock_get.side_effect = [outage]

                with self.assertRaises(requests.RequestException):
                    DigimonClient().search("agumon")

    def test_get_cards_asks_the_numbers_in_one_call(self, mock_get, unused_pace):
        """The numbers go comma separated in `card`"""
        mock_get.return_value = _response(200, [AGUMON, YOKOMON])

        cards = DigimonClient().get_cards(["BT1-010", "BT1-001"])

        self.assertEqual(mock_get.call_count, 1)
        self.assertEqual(
            mock_get.call_args.kwargs["params"],
            {"card": "BT1-010,BT1-001", "series": "Digimon Card Game"},
        )
        self.assertEqual([c.api_id for c in cards], ["BT1-010", "BT1-001"])

    def test_get_cards_splits_a_long_list(self, mock_get, unused_pace):
        """More numbers than one call takes go in more calls"""
        mock_get.return_value = _response(200, [])
        codes = [f"BT1-{number:03d}" for number in range(CODES_PER_CALL + 1)]

        DigimonClient().get_cards(codes)

        self.assertEqual(mock_get.call_count, 2)

    def test_get_cards_without_numbers_asks_nothing(self, mock_get, unused_pace):
        """An empty list is not a call"""
        self.assertEqual(DigimonClient().get_cards([]), [])
        mock_get.assert_not_called()

    def test_get_card_is_none_when_the_number_is_unknown(self, mock_get, unused_pace):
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

    def test_a_200_that_is_not_a_list_is_a_failed_answer_not_an_empty_one(
        self, mock_get, unused_pace
    ):
        """An error object, a string or nothing: ValueError, which the services turn into a 502.
        Taken for "no cards" it would be stored as a complete search for 30 days"""
        for body in ({"error": "rate limit"}, "Too many requests", None, 42):
            with self.subTest(body=body):
                mock_get.return_value = _response(200, body)

                with self.assertRaises(ValueError):
                    DigimonClient().search("agumon")

                with self.assertRaises(ValueError):
                    DigimonClient().get_cards(["BT1-010"])

    def test_85_numbers_go_in_three_calls_of_at_most_40_and_none_is_lost(
        self, mock_get, unused_pace
    ):
        """40 + 40 + 5, every number asked once, in order"""
        mock_get.return_value = _response(200, [])
        codes = [f"BT1-{n:03d}" for n in range(85)]

        DigimonClient().get_cards(codes)

        asked = [call.kwargs["params"]["card"].split(",") for call in mock_get.call_args_list]
        self.assertEqual([len(group) for group in asked], [40, 40, 5])
        self.assertEqual([code for group in asked for code in group], codes)

    def test_exactly_40_numbers_are_one_call(self, mock_get, unused_pace):
        """The boundary of the batch"""
        mock_get.return_value = _response(200, [])

        DigimonClient().get_cards([f"BT1-{n:03d}" for n in range(40)])

        self.assertEqual(mock_get.call_count, 1)

    def test_the_cards_of_every_batch_come_back(self, mock_get, unused_pace):
        """The answers of the calls add up"""
        mock_get.side_effect = [_response(200, [AGUMON]), _response(200, [YOKOMON])]

        cards = DigimonClient().get_cards([f"BT1-{n:03d}" for n in range(41)])

        self.assertEqual([c.api_id for c in cards], ["BT1-010", "BT1-001"])


class TestDigimonPace(TestCase):
    """The pace of the client as it ships: 0.7 s, a queue of 5 s, and no thread held past it"""

    def test_the_pace_is_the_one_the_upstream_allows(self):
        """15 calls in 10 s is the limit and an hour of block the price: 0.7 s apart, 5 s of
        queue"""
        self.assertEqual(digimon_client.MIN_INTERVAL_SECONDS, 0.7)
        self.assertEqual(digimon_client.MAX_QUEUE_SECONDS, 5.0)
        self.assertEqual(digimon_client.CODES_PER_CALL, 40)
        self.assertEqual(digimon_client._PACE._interval, 0.7)  # pylint: disable=protected-access
        self.assertEqual(digimon_client._PACE._max_wait, 5.0)  # pylint: disable=protected-access

    @patch("infrastructure.clients.digimon_client.requests.get")
    def test_two_calls_in_a_row_leave_the_api_the_interval(self, mock_get):
        """As the HTTP mock saw them, with the pace that ships"""
        sent = []
        mock_get.side_effect = lambda *_, **__: sent.append(time.monotonic()) or _response(200, [])
        # A fresh pace, so what the other tests did to the shared one does not count.
        with patch.object(digimon_client, "_PACE", Pace(0.7, max_wait=5.0)):
            DigimonClient().search("agumon")
            DigimonClient().search("koromon")

        self.assertGreaterEqual(sent[1] - sent[0], 0.68)

    @patch("infrastructure.clients.digimon_client.requests.get")
    def test_sixty_searches_at_once_hold_no_thread_past_the_queue(self, mock_get):
        """60 new terms together: the ones past the turns the queue has fail at once with
        QueueFull (a RequestException, so a 502 for the service); no thread waits more than
        the ceiling (scaled: 20 ms apart, 100 ms of queue)"""
        mock_get.return_value = _response(200, [])
        barrier = threading.Barrier(60)
        results = []

        def search(n):
            barrier.wait()
            started = time.monotonic()
            try:
                DigimonClient().search(f"term{n}")
                outcome = "served"
            except QueueFull as exc:
                self.assertIsInstance(exc, requests.RequestException)
                outcome = "refused"
            results.append((outcome, time.monotonic() - started))

        with patch.object(digimon_client, "_PACE", Pace(0.02, max_wait=0.1)):
            threads = [threading.Thread(target=search, args=(n,)) for n in range(60)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=10)

        self.assertEqual(len(results), 60)
        self.assertLessEqual([o for o, _ in results].count("served"), 8)
        self.assertGreaterEqual([o for o, _ in results].count("refused"), 50)
        self.assertLess(max(elapsed for _, elapsed in results), 0.25)
        self.assertEqual(mock_get.call_count, [o for o, _ in results].count("served"))
