"""
@module: test_tcgdex_lean

BP-74, Emenda 6, item B1 (and Emenda 7, B2 to B4): the English card TCGdex gave is kept (for the
Portuguese catalog) as only
what the Portuguese catalog reads, the texts cut at one past what a card may have, so a page of a
few fat cards does not pile up in memory until the end of the load.
"""

import gc
import weakref
from unittest import TestCase
from unittest.mock import patch

from infrastructure.clients.card_results import MAX_FIELD_LENGTH, MAX_IMAGE_URL_LENGTH
from infrastructure.clients.tcgdex_client import CATALOG_PAGE, TcgdexClient

from tests.unit.clients.test_tcgdex_catalog import DAYS, SEND, SERIE, _en, _response

ONE_MIB = 1024 * 1024


class _Page(list):
    """A list that can be weakly referenced, as the `cards` of a page."""


LEAN_KEYS = {"id", "name", "image", "category", "regulationMark", "set", "released_on"}


class TestTheEnglishCardIsKeptLean(TestCase):
    """TcgdexClient.iter_catalog_en: what `english` holds of each card"""

    def setUp(self):
        for target, kwargs in (
            (f"{SEND}.get", {"return_value": _response(200, SERIE)}),
            (f"{TcgdexClient.__module__}.TcgdexClient._release_dates", {"return_value": DAYS}),
        ):
            patcher = patch(target, **kwargs)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _read(self, *cards: dict) -> tuple[list, dict]:
        """The lots of a one-page catalog of these cards, and the `english` they filled."""
        english = {}

        with patch(f"{SEND}.post") as post:
            post.side_effect = [
                _response(200, {"data": {"cards": list(cards)}}),
                _response(200, {"data": {"cards": []}}),
            ]

            return list(TcgdexClient().iter_catalog_en(english)), english

    def test_a_normal_card_keeps_the_seven_fields_the_portuguese_catalog_reads(self):
        """id, name, image, category, mark, edition (id and name) and the day; nothing else"""
        _, english = self._read(
            _en(
                1,
                regulationMark="G",
                pad="x",
                types=["Grass"],
                hp=70,
                set={**_en(1)["set"], "n": 1},
            )
        )

        card = english["sv01-1"]
        self.assertEqual(set(card), LEAN_KEYS)
        self.assertEqual(set(card["set"]), {"id", "name"})
        self.assertEqual(card["regulationMark"], "G")
        self.assertEqual(card["released_on"], DAYS["sv01"])
        self.assertEqual(card["set"], {"id": "sv01", "name": "Scarlet & Violet"})
        self.assertEqual(card["image"], "https://assets.tcgdex.net/en/sv/sv01/1")

    def test_a_card_of_pocket_adds_only_the_pocket_flag(self):
        """Seven fields and `pocket: True`, by the picture and by the edition"""
        by_picture = _en(2, id="A1-94", image="https://assets.tcgdex.net/en/tcgp/A1/094")
        by_edition = _en(4, id="B2a-1", image=None, set={"id": "B2a", "name": "Pocket"})

        lots, english = self._read(by_picture, by_edition, _en(3))

        self.assertEqual(set(english["A1-94"]), LEAN_KEYS | {"pocket"})
        self.assertEqual(set(english["B2a-1"]), LEAN_KEYS | {"pocket"})
        self.assertIs(english["A1-94"]["pocket"], True)
        self.assertNotIn("pocket", english["sv01-3"])
        self.assertEqual([(len(lot), lot.skipped) for lot in lots], [(1, 2)])

    def test_a_field_of_a_megabyte_beside_the_card_is_not_kept(self):
        """A `pad` of 1 MiB is read and thrown away; the card is still a row"""
        lots, english = self._read(_en(1, pad="x" * ONE_MIB))

        self.assertNotIn("pad", english["sv01-1"])
        self.assertEqual([(len(lot), lot.skipped) for lot in lots], [(1, 0)])

    def test_a_name_of_a_megabyte_is_cut_and_the_card_stays_refused(self):
        """The entry holds at most 501 characters of the name; the card is skipped, as before"""
        lots, english = self._read(_en(1, name="n" * ONE_MIB), _en(2, pad="x" * ONE_MIB))

        self.assertEqual(len(english["sv01-1"]["name"]), MAX_FIELD_LENGTH + 1)
        self.assertEqual(len(english["sv01-2"]["name"]), len("Sprigatito 2"))
        self.assertEqual([(len(lot), lot.skipped) for lot in lots], [(1, 1)])
        self.assertEqual([card.api_id for card in lots[0]], ["sv01-2"])

    def test_the_cut_is_one_past_the_limit_so_the_card_of_the_limit_stays(self):
        """500 characters are a row, 501 are refused and the entry keeps all 501, not 500"""
        lots, english = self._read(_en(1, name="a" * 500), _en(2, name="b" * 501))

        self.assertEqual(len(english["sv01-1"]["name"]), 500)
        self.assertEqual(len(english["sv01-2"]["name"]), 501)
        self.assertEqual([(len(lot), lot.skipped) for lot in lots], [(1, 1)])

    def test_the_picture_is_cut_one_past_its_limit(self):
        """A picture address of a megabyte keeps 2,001 characters, and the card is refused"""
        lots, english = self._read(_en(1, image="https://x/" + "i" * ONE_MIB))

        self.assertEqual(len(english["sv01-1"]["image"]), MAX_IMAGE_URL_LENGTH + 1)
        self.assertEqual([(len(lot), lot.skipped) for lot in lots], [(0, 1)])

    def test_the_other_texts_are_cut_too(self):
        """Id, category, mark, edition id and edition name"""
        long = "t" * ONE_MIB
        _, english = self._read(
            _en(1, id=long, category=long, regulationMark=long, set={"id": long, "name": long})
        )

        self.assertEqual(len(english), 1)
        card = next(iter(english.values()))
        for text in (card["id"], card["category"], card["regulationMark"]):
            self.assertEqual(len(text), MAX_FIELD_LENGTH + 1)
        self.assertEqual(
            [len(card["set"]["id"]), len(card["set"]["name"])], [MAX_FIELD_LENGTH + 1] * 2
        )

    def test_what_is_not_a_text_is_none_and_the_card_is_refused(self):
        """A number, a list or an object where a text goes: None in the entry, a skipped card"""
        lots, english = self._read(
            _en(1, name=5, category=["x"], regulationMark={"a": 1}, image=7, set=[1, 2])
        )

        card = english["sv01-1"]
        self.assertEqual(
            [card[key] for key in ("name", "category", "regulationMark", "image")], [None] * 4
        )
        self.assertEqual(card["set"], {"id": None, "name": None})
        self.assertEqual([(len(lot), lot.skipped) for lot in lots], [(0, 1)])

    def test_a_page_is_collected_before_the_next_one_is_requested(self):
        """What a page held (its cards, the lots) is gone when page 2 and the empty page are asked
        for, so 50 pages of 19 MiB are never in memory together"""
        pages, seen = [], []

        def serve(unused_url, json=None, **_):  # pylint: disable=redefined-outer-name
            gc.collect()
            seen.append([ref() is None for ref in pages])
            number = json["variables"]["page"] if json and "variables" in json else 0
            cards = _Page(_en(n) for n in range(number * 10, number * 10 + 3) if number < 3)
            pages.append(weakref.ref(cards))
            response = _response(200)
            response.json.side_effect = lambda cards=cards: {"data": {"cards": cards}}
            response.json.return_value = None

            return response

        with patch(f"{SEND}.post", side_effect=serve):
            lots = list(TcgdexClient().iter_catalog_en({}))

        self.assertEqual([len(lot) for lot in lots], [3, 3])
        self.assertEqual(seen, [[], [True], [True, True]])

    def test_an_item_that_is_not_an_object_is_skipped_and_the_cards_beside_it_enter(self):
        """Emenda 7, B2: a text, a null, a number and a list in the page are read as `{}`: no id,
        so not kept in `english`, and counted as skipped; the good ones around them are rows"""
        lots, english = self._read(_en(1), "oops", None, 5, [1], True, _en(2))

        self.assertEqual([(len(lot), lot.skipped) for lot in lots], [(2, 5)])
        self.assertEqual(list(english), ["sv01-1", "sv01-2"])

    def test_a_card_with_no_id_or_a_number_for_an_id_leaves_no_key_none_in_english(self):
        """Emenda 7, B3: both are skipped (and the log says so: they still go to `to_cards`), and
        `english` holds the good one by its id alone"""
        no_id = {key: value for key, value in _en(1).items() if key != "id"}

        with self.assertLogs("infrastructure.clients.card_results", "INFO") as logs:
            lots, english = self._read(no_id, _en(1, id=5), _en(2))

        self.assertEqual([(len(lot), lot.skipped) for lot in lots], [(1, 2)])
        self.assertTrue(any("Skipped 2 pokemon cards" in line for line in logs.output))
        self.assertEqual(list(english), ["sv01-2"])
        self.assertTrue(all(isinstance(key, str) for key in english))


class TestAPageLargerThanTheSizeAskedIsRefused(TestCase):
    """Emenda 7, B4: `iter_catalog_en` with more cards in a page than `CATALOG_PAGE`"""

    def setUp(self):
        for target, kwargs in (
            (f"{SEND}.get", {"return_value": _response(200, SERIE)}),
            (f"{TcgdexClient.__module__}.TcgdexClient._release_dates", {"return_value": DAYS}),
        ):
            patcher = patch(target, **kwargs)
            patcher.start()
            self.addCleanup(patcher.stop)

    @staticmethod
    def _pages(*sizes: int) -> list:
        """The answers of the pages of these sizes, then the empty page."""
        return [
            _response(200, {"data": {"cards": [_en(n) for n in range(size)]}}) for size in sizes
        ] + [_response(200, {"data": {"cards": []}})]

    def test_a_page_of_exactly_the_size_asked_is_read(self):
        """10,000 are a page, not an excess"""
        with patch(f"{SEND}.post", side_effect=self._pages(CATALOG_PAGE)):
            lots = list(TcgdexClient().iter_catalog_en({}))

        self.assertEqual([len(lot) for lot in lots], [CATALOG_PAGE])

    def test_a_page_of_one_more_is_a_source_that_ignored_the_size_and_no_card_is_read(self):
        """The error names the number and the size, and `_lean` was never called"""
        with patch(f"{SEND}.post", side_effect=self._pages(CATALOG_PAGE + 1)):
            with patch("infrastructure.clients.tcgdex_client._lean") as lean:
                with self.assertRaises(ValueError) as raised:
                    list(TcgdexClient().iter_catalog_en({}))

        lean.assert_not_called()
        self.assertIn(str(CATALOG_PAGE + 1), str(raised.exception))
        self.assertIn(f"page of {CATALOG_PAGE}", str(raised.exception))

    def test_a_short_page_is_not_the_end_of_the_catalog(self):
        """Three cards, then three more, then the empty page: both are read"""
        with patch(f"{SEND}.post", side_effect=self._pages(3, 3)) as post:
            lots = list(TcgdexClient().iter_catalog_en({}))

        self.assertEqual([len(lot) for lot in lots], [3, 3])
        self.assertEqual(post.call_count, 3)

    def test_a_later_page_of_one_more_is_refused_too_after_the_first_one_was_read(self):
        """The size is asked of every page, not only of the first"""
        english = {}

        with patch(f"{SEND}.post", side_effect=self._pages(3, CATALOG_PAGE + 1)):
            lots = TcgdexClient().iter_catalog_en(english)
            self.assertEqual(len(next(lots)), 3)

            with self.assertRaisesRegex(ValueError, f"{CATALOG_PAGE + 1} cards.*page 2"):
                next(lots)

        self.assertEqual(len(english), 3)
