"""
@module: test_optcg_lists

BP-74, Emenda 6, item B5: the three full lists of One Piece are read one at a time (the one read is
gone before the next is asked for) and the printings they add up to have a ceiling, the one the
catalog service has for the game. Emenda 7, item B6: the request of each list says who asks, how
long it waits and that it is a stream.
"""

import gc
import weakref
from unittest import TestCase
from unittest.mock import patch

from application.domain.enums.card_game import CardGame
from application.services.card_catalog_service import CATALOG_CEILING_FACTOR, CATALOG_MIN_SIZE
from infrastructure.clients.card_image_client import USER_AGENT
from infrastructure.clients.optcg_client import FULL_LISTS, MAX_PRINTINGS, OptcgClient

from tests.unit.clients.test_card_catalog_clients import _answer, _optcg_card


class _Items(list):
    """A list that can be weakly referenced, as the answer of `.json()`."""


def _printings(first: int, last: int) -> list:
    """Printings `OP01-first` to `OP01-(last - 1)`."""
    return [_optcg_card(f"OP01-{number:05}") for number in range(first, last)]


@patch("infrastructure.clients.optcg_client._PACE")
@patch("infrastructure.clients.optcg_client.requests.get")
class TestTheListsAreReadOneAtATime(TestCase):
    """OptcgClient.iter_catalog: nothing of a list is alive when the next is asked for"""

    def test_the_list_read_is_collected_before_the_next_one_is_asked_for(
        self, mock_get, unused_pace
    ):
        """The answer's `.json()` of list 1 is dead when list 2 is requested, and list 2 when
        list 3 is"""
        seen, refs = [], []

        def serve(unused_url, **_):
            gc.collect()
            seen.append([ref() is None for ref in refs])
            response = _answer()
            body = _Items(_printings(len(refs) * 10, len(refs) * 10 + 5))
            refs.append(weakref.ref(body))
            response.json.side_effect = lambda body=body: body
            response.json.return_value = None
            del body

            return response

        mock_get.side_effect = serve

        cards = [card for lot in OptcgClient().iter_catalog() for card in lot]

        self.assertEqual(len(cards), 15)
        self.assertEqual(seen, [[], [True], [True, True]])


@patch("infrastructure.clients.optcg_client._PACE")
@patch("infrastructure.clients.optcg_client.requests.get")
class TestThePrintingsHaveACeiling(TestCase):
    """OptcgClient.iter_catalog: `MAX_PRINTINGS`"""

    def test_the_ceiling_is_the_one_of_the_catalog_service(self, unused_get, unused_pace):
        """4 times the floor of One Piece"""
        self.assertEqual(
            MAX_PRINTINGS, CATALOG_CEILING_FACTOR * CATALOG_MIN_SIZE[CardGame.ONE_PIECE]["en"]
        )
        self.assertEqual(MAX_PRINTINGS, 10_000)

    def test_10000_different_printings_pass_and_10001_are_refused_with_the_number(
        self, mock_get, unused_pace
    ):
        """Across two lists, the second one takes it past the ceiling"""
        mock_get.side_effect = [
            _answer(_printings(0, 6000)), _answer(_printings(6000, 10_000)), _answer([])
        ]

        self.assertEqual(sum(len(lot) for lot in OptcgClient().iter_catalog()), 10_000)

        mock_get.side_effect = [
            _answer(_printings(0, 6000)), _answer(_printings(6000, 10_001)), _answer([])
        ]

        with self.assertRaisesRegex(ValueError, "10001 printings.*more than 10000"):
            list(OptcgClient().iter_catalog())

        self.assertEqual(mock_get.call_count, 3 + 2)

    def test_the_same_printing_in_every_list_is_not_counted_again(self, mock_get, unused_pace):
        """The ceiling is on different printings: three lists of 10,000 that repeat are 10,000"""
        mock_get.side_effect = [_answer(_printings(0, 10_000)) for _ in FULL_LISTS]

        self.assertEqual(sum(len(lot) for lot in OptcgClient().iter_catalog()), 10_000)


@patch("infrastructure.clients.optcg_client._PACE")
@patch("infrastructure.clients.optcg_client.requests.get")
class TestTheRequestOfEachList(TestCase):
    """OptcgClient._read_list: the address, the timeout, the User-Agent and the stream"""

    def test_each_list_is_asked_with_the_user_agent_a_timeout_of_60_seconds_and_as_a_stream(
        self, mock_get, unused_pace
    ):
        """The same as the Digimon: a timeout of any other value, or none, is a different request"""
        mock_get.side_effect = [_answer([]) for _ in FULL_LISTS]

        list(OptcgClient().iter_catalog())

        self.assertEqual(
            [call.args[0] for call in mock_get.call_args_list],
            [f"https://optcgapi.com/api/{path}" for path in FULL_LISTS],
        )

        for call in mock_get.call_args_list:
            self.assertEqual(call.kwargs["timeout"], 60)
            self.assertEqual(call.kwargs["headers"]["User-Agent"], USER_AGENT)
            self.assertTrue(call.kwargs["stream"])
