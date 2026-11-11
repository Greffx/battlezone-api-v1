"""
@module: test_scryfall_lines_not_objects

BP-74, Emenda 7, item B2: a line of the oracle file that is not a JSON object (a number, a text,
a list, `true`), or a card whose `layout` is not a text, does not stop the load. The line is counted
as skipped, the card goes on to `to_cards`, and the good cards around them enter.
"""

import gzip
import io
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from infrastructure.clients.scryfall_client import ScryfallClient

from tests.unit.clients.test_card_catalog_clients import _answer, _scryfall_card

ENTRY = {"jsonl_download_uri": "https://data.scryfall.io/oracle-cards/oracle.jsonl.gz"}


def _lines(*lines: str) -> SimpleNamespace:
    """The file made of these lines of text, gzipped, as `requests` gives it raw."""
    body = gzip.compress(("\n".join(lines) + "\n").encode("utf-8"))

    return SimpleNamespace(read=io.BytesIO(body).read)


@patch("infrastructure.clients.scryfall_client._PACE")
@patch("infrastructure.clients.scryfall_client.requests.get")
class TestScryfallLinesThatAreNotObjects(TestCase):
    """ScryfallClient.iter_catalog on a file with odd lines"""

    def _read(self, mock_get, *lines: str) -> tuple[list, int]:
        """The cards of the file and how many lines were skipped."""
        mock_get.side_effect = [_answer(ENTRY), _answer(raw=_lines(*lines))]
        cards, skipped = [], 0

        for lot in ScryfallClient().iter_catalog():
            cards += lot
            skipped += lot.skipped

        return cards, skipped

    def test_a_line_that_is_not_an_object_is_skipped_and_the_good_lines_beside_it_enter(
        self, mock_get, unused_pace
    ):
        """5, a text, a list, true and null: five lines out, two cards in, no error"""
        good = [json.dumps(_scryfall_card(1)), json.dumps(_scryfall_card(2))]

        cards, skipped = self._read(mock_get, good[0], "5", '"x"', "[1]", "true", "null", good[1])

        self.assertEqual([card.api_id for card in cards], ["id-1", "id-2"])
        self.assertEqual(skipped, 5)

    def test_a_layout_that_is_a_list_or_an_object_is_no_extra_and_goes_to_the_translation(
        self, mock_get, unused_pace
    ):
        """It is not looked up among the extras (a list cannot be hashed): the card with such a
        layout and the data of a card is a card; one with no name is skipped by `to_cards`"""
        odd = [
            _scryfall_card(2, layout=["token"]),
            _scryfall_card(3, layout={"a": 1}),
            {"layout": ["a"], "id": "z"},
            {"layout": {"a": 1}, "id": "y"},
        ]

        cards, skipped = self._read(
            mock_get, json.dumps(_scryfall_card(1)), *(json.dumps(card) for card in odd)
        )

        self.assertEqual([card.api_id for card in cards], ["id-1", "id-2", "id-3"])
        self.assertEqual(skipped, 2)

    def test_a_layout_that_is_a_text_in_the_extras_is_still_out(self, mock_get, unused_pace):
        """The old rule stays for the texts"""
        cards, skipped = self._read(
            mock_get,
            json.dumps(_scryfall_card(1, layout="token")),
            json.dumps(_scryfall_card(2)),
        )

        self.assertEqual([card.api_id for card in cards], ["id-2"])
        self.assertEqual(skipped, 1)
