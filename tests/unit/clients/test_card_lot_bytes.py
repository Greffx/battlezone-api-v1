"""
@module: test_card_lot_bytes

BP-74, Emenda 5, items B2, B3, B6 and B7: a lot of a catalog is cut by bytes as well as by items,
an item of a streamed list has a size, the lines and commas that are no item count, a body nested
too deep is a failed answer and a `Content-Length` that is no number is no reason to fail.
"""

import gzip
import io
import json
import tracemalloc
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

import requests

from infrastructure.clients.card_results import (
    API_ERRORS,
    CATALOG_LOT_BYTES,
    MAX_ITEM_BYTES,
    Weighed,
    capped,
    in_lots,
    iter_json_array,
)
from infrastructure.clients.scryfall_client import ScryfallClient
from infrastructure.clients.ygoprodeck_client import YgoprodeckClient

from tests.unit.clients.test_card_catalog_clients import (
    _answer,
    _scryfall_card,
    _stream,
    _ygo_card,
)

MIB = 1024 * 1024


class TestInLotsByBytes(TestCase):
    """The lot closes at 1,000 items or 8 MiB of raw text, whichever comes first"""

    def test_the_limits_are_eight_mib_a_lot_and_a_mib_an_item(self):
        """The numbers of the contract: 24 times 9 MiB is about 215 MB of objects"""
        self.assertEqual(CATALOG_LOT_BYTES, 8 * MIB)
        self.assertEqual(MAX_ITEM_BYTES, MIB)

    def test_ten_items_of_a_mib_are_lots_of_eight_and_two(self):
        """The eighth reaches 8 MiB and closes its lot"""
        lots = list(in_lots((Weighed(n, MIB) for n in range(10)), weighed=True))

        self.assertEqual(lots, [list(range(8)), [8, 9]])

    def test_a_thousand_items_of_700_bytes_are_one_lot(self):
        """The real lots (5.3 MB for Magic, the biggest 5.2 MiB) are cut by the count, as before
        the weight existed"""
        lots = list(in_lots((Weighed(n, 700) for n in range(1001)), weighed=True))

        self.assertEqual([len(lot) for lot in lots], [1000, 1])

    def test_the_lot_closes_at_exactly_eight_mib_and_not_a_byte_after(self):
        """8 MiB reached: closed, the next item opens another; a byte short: the next item
        goes in and, being the one that reaches it, closes the lot"""
        exact = [Weighed("a", 8 * MIB - 100), Weighed("b", 100), Weighed("c", 1)]
        short = [Weighed("a", 8 * MIB - 100), Weighed("b", 99), Weighed("c", 1)]

        self.assertEqual(list(in_lots(exact, weighed=True)), [["a", "b"], ["c"]])
        self.assertEqual(list(in_lots(short, weighed=True)), [["a", "b", "c"]])

    def test_an_item_over_the_limit_alone_is_a_lot_of_its_own(self):
        """Cut, never refused"""
        lots = list(in_lots([Weighed("a", 9 * MIB), Weighed("b", 1)], weighed=True))

        self.assertEqual(lots, [["a"], ["b"]])

    def test_without_weights_only_the_count_cuts(self):
        """The other clients hand over plain items"""
        self.assertEqual(list(in_lots(range(5), 2)), [[0, 1], [2, 3], [4]])


def _padded(card: dict, size: int) -> dict:
    """The card with a text field that makes its JSON exactly `size` characters."""
    base = len(json.dumps({**card, "pad": ""}))

    return {**card, "pad": "x" * (size - base)}


class TestMagicLotsAreCutByBytes(TestCase):
    """ScryfallClient.iter_catalog with lines of a MiB"""

    @staticmethod
    def _lots(mock_get, data: bytes) -> list:
        mock_get.side_effect = [
            _answer({"jsonl_download_uri": "https://data.scryfall.io/o.jsonl.gz"}),
            _answer(raw=SimpleNamespace(read=io.BytesIO(gzip.compress(data)).read)),
        ]

        return list(ScryfallClient().iter_catalog())

    @patch("infrastructure.clients.scryfall_client._PACE")
    @patch("infrastructure.clients.scryfall_client.requests.get")
    def test_ten_lines_of_a_mib_are_lots_of_eight_and_two(self, mock_get, unused_pace):
        """The line break counts: each line is exactly MAX_LINE_BYTES"""
        lines = [json.dumps(_padded(_scryfall_card(n), MIB - 1)) + "\n" for n in range(10)]

        lots = self._lots(mock_get, "".join(lines).encode("utf-8"))

        self.assertEqual([len(line.encode("utf-8")) for line in lines], [MIB] * 10)
        self.assertEqual([len(lot) for lot in lots], [8, 2])

    @patch("infrastructure.clients.scryfall_client._PACE")
    @patch("infrastructure.clients.scryfall_client.requests.get")
    def test_a_blank_line_is_a_discarded_one_and_counts_toward_the_ceiling(
        self, mock_get, unused_pace
    ):
        """1,500 blank lines and a card: the blank ones are in `skipped` of the lot they are in,
        so a file of nothing else reaches the ceiling of the service and not the deadline"""
        data = b"\n" * 1500 + (json.dumps(_scryfall_card(1)) + "\n").encode("utf-8")

        lots = self._lots(mock_get, data)

        self.assertEqual([(len(lot), lot.skipped) for lot in lots], [(0, 1000), (1, 500)])

    @patch("infrastructure.clients.scryfall_client._PACE")
    @patch("infrastructure.clients.scryfall_client.requests.get")
    def test_a_blank_line_in_the_middle_does_not_move_the_cards(self, mock_get, unused_pace):
        """Only the count changes; the cards are the same and in order"""
        data = (
            json.dumps(_scryfall_card(1))
            + "\n\n  \n"
            + json.dumps(_scryfall_card(2))
            + "\n"
        ).encode("utf-8")

        lots = self._lots(mock_get, data)

        self.assertEqual([card.api_id for lot in lots for card in lot], ["id-1", "id-2"])
        self.assertEqual(sum(lot.skipped for lot in lots), 2)


class TestYugiohLotsAreCutByBytes(TestCase):
    """YgoprodeckClient.iter_catalog with items of about a MB"""

    @patch("infrastructure.clients.ygoprodeck_client._PACE")
    @patch("infrastructure.clients.ygoprodeck_client.requests.get")
    def test_ten_items_of_a_million_bytes_are_lots_of_nine_and_one(self, mock_get, unused_pace):
        """The ninth item takes the lot past 8 MiB (8.39 million bytes) and closes it"""
        items = [_padded(_ygo_card(n), 1_000_000) for n in range(10)]
        mock_get.return_value = _answer(pieces=_stream({"data": items}, 65536))

        lots = list(YgoprodeckClient().iter_catalog("en"))

        self.assertEqual([len(lot) for lot in lots], [9, 1])


def _pieces(body: bytes, size: int) -> list:
    """The body in pieces of `size` bytes."""
    return [body[start : start + size] for start in range(0, len(body), size)]


class TestJsonArrayBounds(TestCase):
    """iter_json_array: the size of an item and of what is no item"""

    HEAD = b'{"data": ['

    @staticmethod
    def _string(size: int) -> bytes:
        """A JSON string of exactly `size` bytes."""
        return b'"' + b"x" * (size - 2) + b'"'

    def test_the_weight_of_an_item_is_the_text_it_took_with_the_separators_before_it(self):
        """`1`, then ` , 22`, then a line break and `333`"""
        weighed = list(iter_json_array([b'{"data": [1, 22 ,\n333]}'], "data"))

        self.assertEqual(weighed, [Weighed(1, 1), Weighed(22, 4), Weighed(333, 6)])

    def test_the_weight_is_the_same_whatever_the_size_of_the_pieces(self):
        """The text of the item is counted when it ends, not by the piece it came in"""
        body = b'{"data": [{"a": 1}, {"b": [2, 3]}]}'

        for size in (1, 3, 8, len(body)):
            with self.subTest(size=size):
                self.assertEqual(
                    [w.weight for w in iter_json_array(_pieces(body, size), "data")], [8, 15]
                )

    def test_an_item_of_a_mib_passes_and_one_byte_more_is_refused(self):
        """The edge, whole in a piece and in pieces of 100 KiB"""
        ok = self.HEAD + self._string(MAX_ITEM_BYTES) + b"]}"
        big = self.HEAD + self._string(MAX_ITEM_BYTES + 1) + b"]}"

        for size in (len(big), 100 * 1024):
            with self.subTest(pieces=size):
                [item] = list(iter_json_array(_pieces(ok, size), "data"))
                self.assertEqual(item.weight, MAX_ITEM_BYTES)

                with self.assertRaisesRegex(ValueError, f"longer than {MAX_ITEM_BYTES} characters"):
                    list(iter_json_array(_pieces(big, size), "data"))

    def test_an_item_that_never_ends_is_refused_while_it_grows(self):
        """2 MiB of an open string in pieces of 64 KiB: the error is about the item, raised as
        it passes the limit and not at the end of the body (no quadratic reading to the deadline)"""
        read = []

        def pieces():
            for piece in [self.HEAD, b'"'] + [b"x" * 65536] * 32:
                read.append(len(piece))
                yield piece

        with self.assertRaisesRegex(ValueError, "longer than"):
            list(iter_json_array(pieces(), "data"))

        self.assertLess(sum(read), MAX_ITEM_BYTES + 2 * 65536)

    def test_more_than_a_mib_of_blanks_and_commas_with_no_item_is_refused(self):
        """A MiB passes, a byte more does not: it cannot hold the lock of the game until the
        deadline"""
        filler = b" ," * (MAX_ITEM_BYTES // 2)

        self.assertEqual(list(iter_json_array([self.HEAD + filler + b"]}"], "data")), [])

        with self.assertRaisesRegex(ValueError, "longer than"):
            list(iter_json_array([self.HEAD + filler + b" ]}"], "data"))

        with self.assertRaisesRegex(ValueError, "longer than"):
            list(iter_json_array([self.HEAD] + [b" " * 65536] * 17, "data"))

    def test_the_separators_before_an_item_count_in_its_weight_and_its_limit(self):
        """A MiB less a byte of blanks and an item of one byte fits; of two bytes does not"""
        filler = b" " * (MAX_ITEM_BYTES - 1)

        self.assertEqual(
            [w.weight for w in iter_json_array([self.HEAD + filler + b"1]}"], "data")],
            [MAX_ITEM_BYTES],
        )

        with self.assertRaisesRegex(ValueError, "longer than"):
            list(iter_json_array([self.HEAD + filler + b"12]}"], "data"))


class TestTheStretchBeforeTheBracket(TestCase):
    """B2 of Emenda 6: what is held between the marker `"data"` and the `[` has a ceiling too"""

    MARKER = b'{"data"'

    def test_blanks_with_no_bracket_are_refused_while_they_come_and_hold_little(self):
        """A MiB and a byte of blanks in pieces of 64 KiB: ValueError about the length, raised
        after about 17 pieces of the 64 sent and holding less than 3 MiB"""
        delivered = []

        def pieces():
            for piece in [self.MARKER] + [b" " * 65536] * 64:
                delivered.append(piece)
                yield piece

        tracemalloc.start()
        try:
            with self.assertRaisesRegex(ValueError, "longer than"):
                list(iter_json_array(pieces(), "data"))

            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()

        self.assertLessEqual(len(delivered), 18)
        self.assertLess(peak, 3 * MIB)

    def test_a_mib_from_the_marker_passes_and_a_byte_more_is_refused(self):
        """The marker counts: its 6 characters and 1 MiB less 6 of blanks are 1 MiB, the limit"""
        blanks = MAX_ITEM_BYTES - len(b'"data"')

        self.assertEqual(
            [w.item for w in iter_json_array([self.MARKER + b" " * blanks, b"[1]}"], "data")], [1]
        )

        with self.assertRaisesRegex(ValueError, "longer than"):
            list(iter_json_array([self.MARKER + b" " * (blanks + 1), b"[1]}"], "data"))

    def test_900_kb_of_blanks_then_the_array_gives_its_items(self):
        """Under the limit the array is read as before, in pieces of 64 KiB"""
        body = self.MARKER + b" " * 900_000 + b'[{"a": 1}, {"b": 2}]}'

        self.assertEqual(
            [w.item for w in iter_json_array(_pieces(body, 65536), "data")], [{"a": 1}, {"b": 2}]
        )

    def test_the_marker_cut_between_two_pieces_is_still_found(self):
        """In pieces of 1 byte, the marker, the blanks and the bracket all come apart"""
        body = b'{"x": 1, "data" \n [1, 2]}'

        self.assertEqual([w.item for w in iter_json_array(_pieces(body, 1), "data")], [1, 2])

    def test_the_real_shape_of_the_body_is_the_same_as_before(self):
        """`{"data":[...]}`, whole and in small pieces"""
        body = b'{"data":[{"id": 1},{"id": 2}]}'

        for size in (1, 7, len(body)):
            with self.subTest(pieces=size):
                self.assertEqual(
                    [w.item for w in iter_json_array(_pieces(body, size), "data")],
                    [{"id": 1}, {"id": 2}],
                )


class TestAFailedAnswerIsNotAnErrorOfTheProgram(TestCase):
    """B6: a body nested too deep is a failed answer"""

    def test_recursion_error_is_one_of_the_errors_of_a_card_api(self):
        """The service falls back to the name, or to the stored answer"""
        self.assertIn(RecursionError, API_ERRORS)
        self.assertIn(requests.RequestException, API_ERRORS)

    def test_the_json_of_a_body_nested_too_deep_raises_one_of_them(self):
        """What the body of 19 MiB of `[` does to `.json()`"""
        response = requests.Response()
        response._content = b"[" * 200_000  # pylint: disable=protected-access

        with self.assertRaises(API_ERRORS):
            response.json()


class TestCappedWithAContentLengthThatIsNoNumber(TestCase):
    """B7: the header is ignored when it is not an integer, and the bytes are counted anyway"""

    @staticmethod
    def _response(length: str, size: int) -> MagicMock:
        response = MagicMock()
        response.headers = {"Content-Length": length}
        response.iter_content.return_value = [b"x" * MIB] * (size // MIB)

        return response

    def test_a_small_body_is_returned(self):
        """`abc`, `3, 3` (two headers joined), empty and blank"""
        for length in ("abc", "3, 3", "", " "):
            with self.subTest(length=length):
                response = self._response(length, 2 * MIB)

                self.assertEqual(len(capped(response)._content), 2 * MIB)  # pylint: disable=protected-access

    def test_a_big_body_is_refused_by_the_count_and_not_by_the_header(self):
        """21 MiB: the error is the limit's, not `invalid literal for int()`"""
        for length in ("abc", "3, 3"):
            with self.subTest(length=length):
                with self.assertRaisesRegex(ValueError, "longer than 20971520 bytes"):
                    capped(self._response(length, 21 * MIB))

    def test_a_number_over_the_limit_is_still_refused_before_any_byte(self):
        """The header that is a number keeps working"""
        response = self._response(str(21 * MIB), 2 * MIB)

        with self.assertRaisesRegex(ValueError, "longer than"):
            capped(response)

        response.iter_content.assert_not_called()
