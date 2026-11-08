"""
@module: test_lorcast_one_print

BP-74, Emenda 3, item 1: the Lorcana catalog keeps one print for each name, chosen by a rule
written down: the numbered sets before the others (promos, D23, Coconut...), the older set first,
and in a set the lower collector number (the base card before its Enchanted).
"""

from unittest import TestCase
from unittest.mock import patch

from infrastructure.clients.card_results import CATALOG_LOT_SIZE
from infrastructure.clients.lorcast_client import LorcastClient

from tests.unit.clients.test_card_catalog_clients import _answer


def _set(code: str, released_at: str = "2023-08-18") -> dict:
    """A set as `/sets` lists it."""
    return {"code": code, "name": f"Set {code}", "released_at": released_at}


def _print(set_code: str, number: str, name: str = "Elsa", version: str = "Snow Queen",
           picture: bool = True) -> dict:
    """A card of a set, its id telling where it comes from."""
    return {
        "id": f"crd_{set_code}_{number}",
        "name": name,
        "version": version,
        "collector_number": number,
        "image_uris": {"digital": {"small": f"https://cards.lorcast.io/{set_code}/{number}.avif"}}
        if picture
        else None,
        "type": ["Character"],
        "set": {"name": f"Set {set_code}"},
    }


@patch("infrastructure.clients.lorcast_client._PACE")
@patch("infrastructure.clients.lorcast_client.requests.get")
class TestLorcastOnePrintForEachName(TestCase):
    """LorcastClient.iter_catalog with a fake server of sets that come out of order"""

    @staticmethod
    def _load(mock_get, sets: list, cards: dict) -> list:
        """The lots of a catalog whose sets are listed in this order and hold these cards."""

        def serve(url, **_):
            if url.endswith("/sets"):
                return _answer({"results": sets})

            return _answer(cards[url.rsplit("/", 2)[-2]])

        mock_get.side_effect = serve

        return list(LorcastClient().iter_catalog())

    def _ids(self, mock_get, sets, cards) -> list:
        """The ids of every card yielded, lot after lot."""
        return [card.api_id for lot in self._load(mock_get, sets, cards) for card in lot]

    def test_a_name_in_a_promo_and_in_a_numbered_set_is_the_numbered_one(self, mock_get, _pace):
        """(a) The same release date: set 1 wins over P1 whichever the API lists first"""
        sets = [_set("P1"), _set("1")]
        cards = {"P1": [_print("P1", "1")], "1": [_print("1", "9")]}

        self.assertEqual(self._ids(mock_get, sets, cards), ["crd_1_9"])

    def test_a_promo_older_than_the_numbered_set_still_loses_to_it_and_the_older_set_wins(
        self, mock_get, _pace
    ):
        """(b) P1 of 2023-08-18 against set 2 of 2023-11-17: the numbered one; and of two
        numbered sets, the older"""
        sets = [_set("2", "2023-11-17"), _set("P1", "2023-08-18"), _set("1", "2023-08-18")]
        cards = {
            "P1": [_print("P1", "1")],
            "2": [_print("2", "1")],
            "1": [_print("1", "1", name="Other")],
        }

        self.assertEqual(self._ids(mock_get, sets, cards), ["crd_1_1", "crd_2_1"])

    def test_the_older_numbered_set_wins_whatever_the_collector_number(self, mock_get, _pace):
        """(c) number 188 of set 4 against number 1 of set 9: set 4, the older"""
        sets = [_set("9", "2025-08-29"), _set("4", "2024-05-17")]
        cards = {"9": [_print("9", "1")], "4": [_print("4", "188")]}

        self.assertEqual(self._ids(mock_get, sets, cards), ["crd_4_188"])

    def test_the_base_card_comes_before_the_enchanted_one_of_its_set(self, mock_get, _pace):
        """(d) 88 and 210 of one set, the API listing the 210 first: the 88"""
        sets = [_set("1")]
        cards = {"1": [_print("1", "210"), _print("1", "88")]}

        self.assertEqual(self._ids(mock_get, sets, cards), ["crd_1_88"])

    def test_a_name_only_in_a_set_that_is_not_numbered_is_that_print(self, mock_get, _pace):
        """(e) Promos and the like are the only print of some names (66 of them, 07/11/2026)"""
        sets = [_set("1"), _set("Coconut", "2026-07-28")]
        cards = {"1": [_print("1", "1")], "Coconut": [_print("Coconut", "3", name="Stitch")]}

        self.assertEqual(self._ids(mock_get, sets, cards), ["crd_1_1", "crd_Coconut_3"])

    def test_a_print_with_a_picture_is_kept_over_one_without_it_that_came_first(
        self, mock_get, _pace
    ):
        """(f) The normal print has no picture, the promo has: the promo"""
        sets = [_set("1"), _set("P1")]
        cards = {"1": [_print("1", "5", picture=False)], "P1": [_print("P1", "5")]}

        self.assertEqual(self._ids(mock_get, sets, cards), ["crd_P1_5"])

    def test_a_name_with_no_picture_anywhere_is_one_card_with_an_empty_address(
        self, mock_get, _pace
    ):
        """(g) The first of them by the rule, in the last lot"""
        sets = [_set("1"), _set("2", "2023-11-17")]
        cards = {
            "1": [_print("1", "5", picture=False), _print("1", "6", name="Anna")],
            "2": [_print("2", "5", picture=False)],
        }

        lots = self._load(mock_get, sets, cards)

        self.assertEqual([[card.api_id for card in lot] for lot in lots], [["crd_1_6"], ["crd_1_5"]])
        self.assertEqual(lots[-1][0].image_url, "")

    def test_a_collector_number_that_is_not_a_number_goes_last_in_its_set(self, mock_get, _pace):
        """(h) "4a" and "25ja" after 300; the number is compared as a number (9 before 10)"""
        sets = [_set("1")]
        cards = {
            "1": [
                _print("1", "4a", name="A"),
                _print("1", "10", name="C"),
                _print("1", "9", name="B"),
                _print("1", "25ja", name="D"),
                _print("1", "", name="E"),
                {"id": "crd_x", "name": "F", "version": None, "image_uris": None, "type": []},
            ]
        }

        ids = self._ids(mock_get, sets, cards)

        self.assertEqual(ids[:2], ["crd_1_9", "crd_1_10"])
        self.assertEqual(set(ids[2:5]), {"crd_1_4a", "crd_1_25ja", "crd_1_"})

    def test_no_name_comes_twice_and_no_lot_is_over_a_thousand(self, mock_get, _pace):
        """(i) 2,300 names in one set, each also printed in a later set and in a promo, plus a
        no-picture print waiting: every name once, lots of the size of a commit at most"""
        names = [f"Name {index:04}" for index in range(2300)]
        sets = [_set("1"), _set("2", "2023-11-17"), _set("P1", "2023-08-18")]
        cards = {
            "1": [_print("1", str(i + 1), name=name, version="") for i, name in enumerate(names)],
            "2": [_print("2", str(i + 1), name=name, version="") for i, name in enumerate(names)],
            "P1": [_print("P1", "1", name=names[0], version="", picture=False)],
        }

        lots = self._load(mock_get, sets, cards)
        flat = [card for lot in lots for card in lot]

        self.assertEqual(len(flat), 2300)
        self.assertEqual(len({card.name for card in flat}), 2300)
        self.assertTrue(all(card.api_id.startswith("crd_1_") for card in flat))
        self.assertEqual([len(lot) for lot in lots], [1000, 1000, 300])
        self.assertLessEqual(max(len(lot) for lot in lots), CATALOG_LOT_SIZE)

    def test_the_cards_discarded_are_counted_in_the_first_lot_of_their_set(self, mock_get, _pace):
        """A card with an address that is not https is thrown away, and `skipped` says so, so
        the ceiling of the service counts it; a set of only such cards yields an empty lot"""
        bad = _print("1", "3", name="Bad")
        bad["image_uris"] = {"digital": {"small": "http://insecure.example/x.png"}}
        sets = [_set("1"), _set("2", "2023-11-17")]
        cards = {"1": [_print("1", "1"), bad], "2": [bad]}

        lots = self._load(mock_get, sets, cards)

        self.assertEqual([(len(lot), lot.skipped) for lot in lots], [(1, 1), (0, 1)])

    def test_sets_of_the_same_kind_and_day_keep_the_order_lorcast_listed_them(
        self, mock_get, _pace
    ):
        """Two promo sets of 2024-08-09 (D23 and P2): the one Lorcast lists first holds the
        print, whichever way they are listed"""
        for listed in (["D23", "P2"], ["P2", "D23"]):
            with self.subTest(listed=listed):
                sets = [_set(code, "2024-08-09") for code in listed]
                cards = {code: [_print(code, "1")] for code in listed}

                self.assertEqual(self._ids(mock_get, sets, cards), [f"crd_{listed[0]}_1"])

    def test_the_request_order_is_the_order_of_the_rule_not_the_one_of_the_api(
        self, mock_get, _pace
    ):
        """The sets are asked by the rule: 1, 2, then the promos"""
        sets = [_set("P1", "2023-01-01"), _set("2", "2023-11-17"), _set("1")]
        cards = {"P1": [], "2": [], "1": []}

        self._load(mock_get, sets, cards)

        self.assertEqual(
            [call.args[0].rsplit("/", 2)[-2] for call in mock_get.call_args_list[1:]],
            ["1", "2", "P1"],
        )
