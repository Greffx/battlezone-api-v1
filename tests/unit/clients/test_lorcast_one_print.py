"""
@module: test_lorcast_one_print

BP-74, Emenda 3, item 1: the Lorcana catalog keeps one print for each name, chosen by a rule
written down: the numbered sets before the others (promos, D23, Coconut...), the older set first,
and in a set the lower collector number (the base card before its Enchanted).
"""

from unittest import TestCase
from unittest.mock import MagicMock, patch
from urllib.parse import quote

from application.domain.enums.card_game import CardGame
from application.services.card_catalog_service import CardCatalogService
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

    def test_a_name_in_a_promo_and_in_a_numbered_set_is_the_numbered_one(
        self, mock_get, unused_pace
    ):
        """(a) The same release date: set 1 wins over P1 whichever the API lists first"""
        sets = [_set("P1"), _set("1")]
        cards = {"P1": [_print("P1", "1")], "1": [_print("1", "9")]}

        self.assertEqual(self._ids(mock_get, sets, cards), ["crd_1_9"])

    def test_a_promo_older_than_the_numbered_set_still_loses_to_it_and_the_older_set_wins(
        self, mock_get, unused_pace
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

    def test_the_older_numbered_set_wins_whatever_the_collector_number(self, mock_get, unused_pace):
        """(c) number 188 of set 4 against number 1 of set 9: set 4, the older"""
        sets = [_set("9", "2025-08-29"), _set("4", "2024-05-17")]
        cards = {"9": [_print("9", "1")], "4": [_print("4", "188")]}

        self.assertEqual(self._ids(mock_get, sets, cards), ["crd_4_188"])

    def test_the_base_card_comes_before_the_enchanted_one_of_its_set(self, mock_get, unused_pace):
        """(d) 88 and 210 of one set, the API listing the 210 first: the 88"""
        sets = [_set("1")]
        cards = {"1": [_print("1", "210"), _print("1", "88")]}

        self.assertEqual(self._ids(mock_get, sets, cards), ["crd_1_88"])

    def test_a_name_only_in_a_set_that_is_not_numbered_is_that_print(self, mock_get, unused_pace):
        """(e) Promos and the like are the only print of some names (66 of them, 07/11/2026)"""
        sets = [_set("1"), _set("Coconut", "2026-07-28")]
        cards = {"1": [_print("1", "1")], "Coconut": [_print("Coconut", "3", name="Stitch")]}

        self.assertEqual(self._ids(mock_get, sets, cards), ["crd_1_1", "crd_Coconut_3"])

    def test_a_print_with_a_picture_is_kept_over_one_without_it_that_came_first(
        self, mock_get, unused_pace
    ):
        """(f) The normal print has no picture, the promo has: the promo"""
        sets = [_set("1"), _set("P1")]
        cards = {"1": [_print("1", "5", picture=False)], "P1": [_print("P1", "5")]}

        self.assertEqual(self._ids(mock_get, sets, cards), ["crd_P1_5"])

    def test_a_name_with_no_picture_anywhere_is_one_card_with_an_empty_address(
        self, mock_get, unused_pace
    ):
        """(g) The first of them by the rule, in the last lot"""
        sets = [_set("1"), _set("2", "2023-11-17")]
        cards = {
            "1": [_print("1", "5", picture=False), _print("1", "6", name="Anna")],
            "2": [_print("2", "5", picture=False)],
        }

        lots = self._load(mock_get, sets, cards)

        self.assertEqual(
            [[card.api_id for card in lot] for lot in lots], [["crd_1_6"], ["crd_1_5"]]
        )
        self.assertEqual(lots[-1][0].image_url, "")

    def test_a_collector_number_that_is_not_a_number_goes_last_in_its_set(
        self, mock_get, unused_pace
    ):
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

    def test_no_name_comes_twice_and_no_lot_is_over_a_thousand(self, mock_get, unused_pace):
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

    def test_the_cards_discarded_are_counted_in_the_first_lot_of_their_set(
        self, mock_get, unused_pace
    ):
        """A card with an address that is not https is thrown away, and `skipped` says so, so
        the ceiling of the service counts it; a set of only such cards yields an empty lot"""
        bad = _print("1", "3", name="Bad")
        bad["image_uris"] = {"digital": {"small": "http://insecure.example/x.png"}}
        sets = [_set("1"), _set("2", "2023-11-17")]
        cards = {"1": [_print("1", "1"), bad], "2": [bad]}

        lots = self._load(mock_get, sets, cards)

        self.assertEqual([(len(lot), lot.skipped) for lot in lots], [(1, 1), (0, 1)])

    def test_sets_of_the_same_kind_and_day_keep_the_order_lorcast_listed_them(
        self, mock_get, unused_pace
    ):
        """Two promo sets of 2024-08-09 (D23 and P2): the one Lorcast lists first holds the
        print, whichever way they are listed"""
        for listed in (["D23", "P2"], ["P2", "D23"]):
            with self.subTest(listed=listed):
                sets = [_set(code, "2024-08-09") for code in listed]
                cards = {code: [_print(code, "1")] for code in listed}

                self.assertEqual(self._ids(mock_get, sets, cards), [f"crd_{listed[0]}_1"])

    def test_the_request_order_is_the_order_of_the_rule_not_the_one_of_the_api(
        self, mock_get, unused_pace
    ):
        """The sets are asked by the rule: 1, 2, then the promos"""
        sets = [_set("P1", "2023-01-01"), _set("2", "2023-11-17"), _set("1")]
        cards = {"P1": [], "2": [], "1": []}

        self._load(mock_get, sets, cards)

        self.assertEqual(
            [call.args[0].rsplit("/", 2)[-2] for call in mock_get.call_args_list[1:]],
            ["1", "2", "P1"],
        )


def _spelled(set_code: str, number: str, name: str, **fields) -> dict:
    """A print whose card name is spelled as given (no version)."""
    return _print(set_code, number, name=name, version="", **fields)


# A picture address that does not carry the (huge) collector number, which would be too long.
SMALL = {"digital": {"small": "https://cards.lorcast.io/x.avif"}}


def _order_of_requests(mock_get) -> list:
    """The codes of the sets asked for, in order (the first call is the list of sets)."""
    return [call.args[0].rsplit("/", 2)[-2] for call in mock_get.call_args_list[1:]]


@patch("infrastructure.clients.lorcast_client._PACE")
@patch("infrastructure.clients.lorcast_client.requests.get")
class TestLorcanaNamesAreOneWhateverTheCaseAndTheQuotes(TestCase):
    """Emenda 4, item 1: two prints are one name when they differ only in case or in double
    quotes (nine pairs of the real catalog differ in case, 24 Format Coconut prints in quotes)"""

    load = staticmethod(TestLorcastOnePrintForEachName._load)  # pylint: disable=protected-access

    def _cards(self, mock_get, sets, cards) -> list:
        """The cards yielded, lot after lot."""
        return [card for lot in self.load(mock_get, sets, cards) for card in lot]

    def test_a_print_in_another_case_is_the_same_name_and_the_first_by_the_rule_wins(
        self, mock_get, unused_pace
    ):
        """(a) `Foo Bar` in set 1 and `foo bar` in P1, in both orders of the API: the set 1 print,
        with the spelling it has"""
        for listed in (["1", "P1"], ["P1", "1"]):
            with self.subTest(listed=listed):
                sets = [_set(code) for code in listed]
                cards = {
                    "1": [_spelled("1", "1", "Foo Bar")],
                    "P1": [_spelled("P1", "1", "foo bar")],
                }

                [card] = self._cards(mock_get, sets, cards)

                self.assertEqual((card.api_id, card.name), ("crd_1_1", "Foo Bar"))

    def test_the_case_is_folded_and_not_only_lowered(self, mock_get, unused_pace):
        """(a) `Straße` and `STRASSE` are one name: `casefold` and not `lower`"""
        sets = [_set("1"), _set("P1")]
        cards = {
            "1": [_spelled("1", "1", "Straße")],
            "P1": [_spelled("P1", "1", "STRASSE")],
        }

        [card] = self._cards(mock_get, sets, cards)

        self.assertEqual((card.api_id, card.name), ("crd_1_1", "Straße"))

    def test_two_spellings_in_one_set_leave_the_lower_collector_number_with_its_spelling(
        self, mock_get, unused_pace
    ):
        """(b) `Foo Bar` 5 and `foo bar` 3 in the same set: number 3, spelled `foo bar`"""
        sets = [_set("1")]
        cards = {"1": [_spelled("1", "5", "Foo Bar"), _spelled("1", "3", "foo bar")]}

        [card] = self._cards(mock_get, sets, cards)

        self.assertEqual((card.api_id, card.name), ("crd_1_3", "foo bar"))

    def test_a_print_with_no_picture_in_another_case_waits_and_does_not_enter(
        self, mock_get, unused_pace
    ):
        """(c) The picture-less `Foo Bar` of set 1 waits; the `foo bar` of P1 has a picture and is
        the card. The reverse: `foo bar` with a picture first, the picture-less one after, which
        is dropped. Nothing waits in the end"""
        sets = [_set("1"), _set("P1")]

        for first, second in ((False, True), (True, False)):
            with self.subTest(picture_first=first):
                cards = {
                    "1": [_spelled("1", "1", "Foo Bar", picture=first)],
                    "P1": [_spelled("P1", "1", "foo bar", picture=second)],
                }

                self.assertEqual(
                    [card.api_id for card in self._cards(mock_get, sets, cards)],
                    ["crd_P1_1"] if second else ["crd_1_1"],
                )

    def test_a_print_that_waits_keeps_its_spelling_and_is_dropped_by_the_other_case(
        self, mock_get, unused_pace
    ):
        """(c) The waiting card is `Foo Bar`, the print with a picture is `foo bar`: it is the
        card, and the waiting one is not yielded again at the end"""
        sets = [_set("1"), _set("2", "2023-11-17")]
        cards = {
            "1": [_spelled("1", "1", "Foo Bar", picture=False)],
            "2": [_spelled("2", "1", "foo bar")],
        }

        flat = self._cards(mock_get, sets, cards)

        self.assertEqual([(card.api_id, card.name) for card in flat], [("crd_2_1", "foo bar")])

    def test_the_format_coconut_print_is_the_normal_card_and_does_not_enter(
        self, mock_get, unused_pace
    ):
        """(d) `Mickey Mouse - "Brave Little Tailor"` of the Coconut and the one without quotes
        of set 1: the normal one, only"""
        sets = [_set("Coconut", "2026-07-28"), _set("1")]
        cards = {
            "Coconut": [_spelled("Coconut", "1", 'Mickey Mouse - "Brave Little Tailor"')],
            "1": [_spelled("1", "115", "Mickey Mouse - Brave Little Tailor")],
        }

        [card] = self._cards(mock_get, sets, cards)

        self.assertEqual(
            (card.api_id, card.name), ("crd_1_115", "Mickey Mouse - Brave Little Tailor")
        )

    def test_the_quotes_are_taken_out_of_the_key_and_not_of_the_name(self, mock_get, unused_pace):
        """(e) A name with quotes and no plain twin is a card of its own, written as it is"""
        sets = [_set("Coconut", "2026-07-28")]
        cards = {"Coconut": [_spelled("Coconut", "9", "Flotsam - Ursula's \"Baby\"")]}

        [card] = self._cards(mock_get, sets, cards)

        self.assertEqual(card.name, "Flotsam - Ursula's \"Baby\"")

    def test_the_straight_and_the_curly_apostrophe_are_two_names(self, mock_get, unused_pace):
        """(f) The apostrophe stays in the key: the real catalog has three pairs that differ only
        in it (Ursula's Lair - Eye of the Storm, We Don't Talk About Bruno, I Find 'Em), and
        both cards of each pair enter"""
        sets = [_set("1")]
        cards = {
            "1": [
                _spelled("1", "1", "Ursula's Lair - Eye of the Storm"),
                _spelled("1", "2", "Ursula\u2019s Lair - Eye of the Storm"),
                _spelled("1", "3", "Ursulas Lair - Eye of the Storm"),
            ]
        }

        names = [card.name for card in self._cards(mock_get, sets, cards)]

        # The third, with no apostrophe at all, is a name of its own too: the key does not take
        # the apostrophe out, straight or curly.
        self.assertEqual(
            names,
            [
                "Ursula's Lair - Eye of the Storm",
                "Ursula\u2019s Lair - Eye of the Storm",
                "Ursulas Lair - Eye of the Storm",
            ],
        )

    def test_the_catalog_of_the_real_size_is_2720_names(self, mock_get, unused_pace):
        """The nine pairs of case and the 24 of quotes of the real catalog: 2,753 prints, 2,720
        names. A small copy of each kind"""
        sets = [_set("1"), _set("Coconut", "2026-07-28")]
        cards = {
            "1": [
                _spelled("1", "1", "Can't Hold It Back Anymore"),
                _spelled("1", "2", "Brave Little Tailor"),
                _spelled("1", "3", "Other"),
            ],
            "Coconut": [
                _spelled("Coconut", "1", "Can't hold it back anymore"),
                _spelled("Coconut", "2", '"Brave Little Tailor"'),
                _spelled("Coconut", "3", 'Only "Quoted"'),
            ],
        }

        flat = self._cards(mock_get, sets, cards)

        self.assertEqual(
            [card.name for card in flat],
            ["Can't Hold It Back Anymore", "Brave Little Tailor", "Other", 'Only "Quoted"'],
        )


@patch("infrastructure.clients.lorcast_client._PACE")
@patch("infrastructure.clients.lorcast_client.requests.get")
class TestLorcanaPrintsHeldBackCountTowardTheCeiling(TestCase):
    """Emenda 4, item 3: a print with no picture waits in memory, so it counts as an item of the
    ceiling when it starts to wait"""

    load = staticmethod(TestLorcastOnePrintForEachName._load)  # pylint: disable=protected-access

    def test_a_set_of_prints_with_no_picture_counts_them_all_in_the_skipped(
        self, mock_get, unused_pace
    ):
        """10 names with no picture: they wait, 10 are counted, and they are yielded at the end"""
        sets = [_set("1")]
        cards = {"1": [_spelled("1", str(i + 1), f"Name {i}", picture=False) for i in range(10)]}

        lots = self.load(mock_get, sets, cards)

        self.assertEqual(sum(lot.skipped for lot in lots), 10)
        self.assertEqual(sum(len(lot) for lot in lots), 10)

    def test_the_held_back_of_every_set_are_summed(self, mock_get, unused_pace):
        """3 in the first set, 4 in the second (other names): 7 in all, and the same name held
        twice counts once"""
        sets = [_set("1"), _set("2", "2023-11-17")]
        cards = {
            "1": [_spelled("1", str(i + 1), f"A {i}", picture=False) for i in range(3)],
            "2": [_spelled("2", str(i + 1), f"B {i}", picture=False) for i in range(4)]
            + [_spelled("2", "9", "A 0", picture=False)],
        }

        lots = self.load(mock_get, sets, cards)

        self.assertEqual(sum(lot.skipped for lot in lots), 7)

    def test_a_print_that_waits_and_then_gets_a_picture_is_one_card_and_counted_twice(
        self, mock_get, unused_pace
    ):
        """It is counted when it starts to wait and as the card it ends up: a known cost, 0 in the
        real catalog"""
        sets = [_set("1"), _set("2", "2023-11-17")]
        cards = {
            "1": [_spelled("1", "1", "Foo", picture=False)],
            "2": [_spelled("2", "1", "Foo")],
        }

        lots = self.load(mock_get, sets, cards)

        self.assertEqual([card.api_id for lot in lots for card in lot], ["crd_2_1"])
        self.assertEqual(sum(lot.skipped for lot in lots), 1)

    def test_a_set_of_only_held_back_prints_still_yields_the_lot_that_carries_the_count(
        self, mock_get, unused_pace
    ):
        """No card of the set enters, and the count is not lost"""
        sets = [_set("1")]
        cards = {"1": [_spelled("1", "1", "Foo", picture=False)]}

        lots = self.load(mock_get, sets, cards)

        self.assertEqual([(len(lot), lot.skipped) for lot in lots], [(0, 1), (1, 0)])

    def test_the_skipped_of_a_set_are_in_its_first_lot_only(self, mock_get, unused_pace):
        """1,500 cards, 3 discarded: two lots, and the 3 are counted once"""
        bad = _print("1", "1", name="Bad")
        bad["image_uris"] = {"digital": {"small": "http://insecure.example/x.png"}}
        sets = [_set("1")]
        cards = {
            "1": [_spelled("1", str(i + 2), f"Name {i:04}") for i in range(1500)]
            + [bad, {**bad, "name": "Bad 2"}, {**bad, "name": "Bad 3"}]
        }

        lots = self.load(mock_get, sets, cards)

        self.assertEqual([lot.skipped for lot in lots], [3, 0])
        self.assertEqual([len(lot) for lot in lots], [1000, 500])

    def test_three_sets_of_nameless_pictures_stop_at_the_ceiling_before_the_third_request(
        self, mock_get, unused_pace
    ):
        """The service: sets of 3,000 new names with no picture. The first set counts 3,000, the
        second passes the ceiling of 5,600: the load fails there and the third set is never
        asked"""
        sets = [_set("1"), _set("2", "2023-11-17"), _set("3", "2024-05-17")]
        cards = {
            code: [
                _spelled(code, str(i + 1), f"Set {code} name {i}", picture=False)
                for i in range(3000)
            ]
            for code in ("1", "2", "3")
        }
        repo = MagicMock()
        repo.get_catalog.return_value = {}
        repo.get_catalog_sizes.return_value = {}
        repo.try_lock_catalog.return_value = True
        repo.delete_stale_cards.return_value = 0
        repo.last_card_id.return_value = 7

        def serve(url, **_):
            if url.endswith("/sets"):
                return _answer({"results": sets})

            return _answer(cards[url.rsplit("/", 2)[-2]])

        mock_get.side_effect = serve

        with self.assertRaisesRegex(ValueError, "more than 5600 cards"):
            CardCatalogService(
                repo=repo, clients={CardGame.LORCANA: LorcastClient()}
            ).sync_game(CardGame.LORCANA)

        self.assertEqual(_order_of_requests(mock_get), ["1", "2"])
        repo.mark_catalog_synced.assert_not_called()


@patch("infrastructure.clients.lorcast_client._PACE")
@patch("infrastructure.clients.lorcast_client.requests.get")
class TestLorcanaOrderDoesNotStopTheGame(TestCase):
    """Emenda 4, item 5: the order of the sets and of the cards never raises for what the source
    sends in them, apart from the sets themselves being broken"""

    load = staticmethod(TestLorcastOnePrintForEachName._load)  # pylint: disable=protected-access

    def test_a_collector_number_of_thousands_of_digits_is_not_a_number(self, mock_get, unused_pace):
        """5,000 and 4,300 digits go after the numbers, with the other texts, and the load runs:
        Python refuses to turn them into an int. Eighteen digits are still a number, nineteen not"""
        sets = [_set("1")]
        cards = {
            "1": [
                {**_spelled("1", "9" * 5000, "A"), "id": "crd_a", "image_uris": SMALL},
                {**_spelled("1", "9" * 4300, "B"), "id": "crd_b", "image_uris": SMALL},
                _spelled("1", "9" * 19, "C"),
                _spelled("1", "9" * 18, "D"),
                _spelled("1", "4a", "E"),
                _spelled("1", "5", "F"),
            ]
        }

        flat = [card for lot in self.load(mock_get, sets, cards) for card in lot]

        self.assertEqual([card.name for card in flat], ["F", "D", "E", "C", "B", "A"])

    def test_a_superscript_or_circled_digit_is_not_a_number_and_does_not_stop_the_load(
        self, mock_get, unused_pace
    ):
        """`int("\u00b2")` raises, and `str.isdigit` is true for it: the order is by `isdecimal`.
        The load ends and the cards with such a number come after the numeric ones"""
        sets = [_set("1")]
        cards = {
            "1": [
                _spelled("1", "\u00b2", "A"),
                _spelled("1", "\u2460", "B"),
                _spelled("1", "5", "C"),
            ]
        }

        flat = [card for lot in self.load(mock_get, sets, cards) for card in lot]

        self.assertEqual([card.name for card in flat], ["C", "A", "B"])

    def test_a_set_code_with_a_superscript_digit_is_not_numbered(self, mock_get, unused_pace):
        """The numbered group is what `isdecimal` says: the set `\u00b2` goes with the promos,
        after set 1, though Lorcast listed it first (with `isdigit` it would come first)"""
        sets = [_set("\u00b2"), _set("1"), _set("P1")]
        cards = {quote(code, safe=""): [] for code in ("\u00b2", "1", "P1")}

        self.load(mock_get, sets, cards)

        self.assertEqual(_order_of_requests(mock_get), ["1", quote("\u00b2", safe=""), "P1"])

    def test_a_release_date_of_any_type_only_orders(self, mock_get, unused_pace):
        """A number, a list and a text in different sets: the load runs, in the order of the
        texts the dates make"""
        sets = [
            {**_set("1"), "released_at": 5},
            {**_set("2"), "released_at": [1]},
            {**_set("3"), "released_at": "2023-01-01"},
        ]
        cards = {code: [] for code in ("1", "2", "3")}

        self.load(mock_get, sets, cards)

        self.assertEqual(_order_of_requests(mock_get), ["3", "1", "2"])

    def test_a_set_with_no_date_comes_last_in_its_group(self, mock_get, unused_pace):
        """Numbered and not numbered: the set with no `released_at` after the dated one"""
        sets = [
            {"code": "2", "name": "Two", "released_at": None},
            _set("1"),
            {"code": "P2", "name": "Promo 2"},
            _set("P1"),
        ]
        cards = {code: [] for code in ("1", "2", "P1", "P2")}

        self.load(mock_get, sets, cards)

        self.assertEqual(_order_of_requests(mock_get), ["1", "2", "P1", "P2"])

    def test_a_set_with_no_code_stops_the_load_on_purpose(self, mock_get, unused_pace):
        """A catalog without a set must not look complete"""
        with self.assertRaises(KeyError):
            self.load(mock_get, [{"name": "No code", "released_at": "2023-01-01"}], {})
