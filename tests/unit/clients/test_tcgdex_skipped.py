"""
@module: test_tcgdex_skipped

BP-74, Emenda 5, item B4: what a page of TCGdex brings and does not become a row of the catalog
(a card of Pocket, an invalid one) counts toward the ceiling of the service, in the first lot of
the page, and a page of nothing else still hands that lot over.
"""

from unittest import TestCase
from unittest.mock import patch

from infrastructure.clients.tcgdex_client import TcgdexClient

from tests.unit.clients.test_tcgdex_catalog import DAYS, SEND, SERIE, _en, _response

POCKET_SET = {"id": "A1", "name": "Genetic Apex"}


def _pocket(index: int) -> dict:
    """A card of an edition of Pocket."""
    return _en(index, id=f"A1-{index}", set=POCKET_SET)


def _invalid(index: int) -> dict:
    """A card with no name, which `to_cards` cannot make a row of."""
    card = _en(index, id=f"sv01-bad{index}")
    del card["name"]

    return card


class TestThePageCountsEveryCardItBrought(TestCase):
    """TcgdexClient.iter_catalog("en"): len(lot) + skipped adds up to the page"""

    def setUp(self):
        for target, kwargs in (
            (f"{SEND}.get", {"return_value": _response(200, SERIE)}),
            (f"{TcgdexClient.__module__}.TcgdexClient._release_dates", {"return_value": DAYS}),
        ):
            patcher = patch(target, **kwargs)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _lots(self, pages: list) -> list:
        """The lots of the English catalog whose pages are these, then the empty one."""
        with patch(f"{SEND}.post") as post:
            post.side_effect = [
                *(_response(200, {"data": {"cards": page}}) for page in pages),
                _response(200, {"data": {"cards": []}}),
            ]

            return list(TcgdexClient().iter_catalog("en"))

    @staticmethod
    def _counted(lots: list) -> int:
        """The cards the service counts: the rows and the ones left out."""
        return sum(len(lot) + lot.skipped for lot in lots)

    def test_a_page_of_pocket_alone_hands_over_an_empty_lot_that_counts_them_all(self):
        """100 cards of Pocket: no row, and the service still sees 100"""
        lots = self._lots([[_pocket(n) for n in range(100)]])

        self.assertEqual([(len(lot), lot.skipped) for lot in lots], [(0, 100)])

    def test_the_invalid_cards_of_a_page_count_as_well(self):
        """90 good and 10 with no name: 90 rows and 10 counted"""
        lots = self._lots([[_en(n) for n in range(90)] + [_invalid(n) for n in range(10)]])

        self.assertEqual([(len(lot), lot.skipped) for lot in lots], [(90, 10)])

    def test_pocket_and_invalid_and_good_add_up_to_the_page(self):
        """60 good, 30 of Pocket and 10 invalid are 100"""
        page = [_en(n) for n in range(60)] + [_pocket(n) for n in range(30)]
        page += [_invalid(n) for n in range(10)]

        lots = self._lots([page])

        self.assertEqual(self._counted(lots), 100)
        self.assertEqual(sum(len(lot) for lot in lots), 60)

    def test_the_count_is_in_the_first_lot_of_the_page_only(self):
        """1,200 good and 300 of Pocket: the lots of 1,000 and 200, and the 300 in the first, so
        the ceiling is checked before the first lot is stored"""
        page = [_en(n) for n in range(1200)] + [_pocket(n) for n in range(300)]

        lots = self._lots([page])

        self.assertEqual([(len(lot), lot.skipped) for lot in lots], [(1000, 300), (200, 0)])

    def test_every_page_counts_its_own(self):
        """Two pages: each one's left out are in its own first lot"""
        lots = self._lots(
            [
                [_en(n) for n in range(5)] + [_pocket(n) for n in range(3)],
                [_pocket(n) for n in range(10, 17)],
            ]
        )

        self.assertEqual([(len(lot), lot.skipped) for lot in lots], [(5, 3), (0, 7)])

    def test_the_english_cards_of_pocket_stay_in_the_dictionary_the_portuguese_is_made_from(self):
        """What is counted is not dropped from `english`: the Portuguese list needs the card to
        know it is of Pocket"""
        with patch(f"{SEND}.post") as post:
            post.side_effect = [
                _response(200, {"data": {"cards": [_en(1), _pocket(2)]}}),
                _response(200, {"data": {"cards": []}}),
            ]
            client = TcgdexClient()
            list(client.iter_catalog("en"))

        self.assertEqual(client._catalog_english["A1-2"]["pocket"], True)  # pylint: disable=protected-access
