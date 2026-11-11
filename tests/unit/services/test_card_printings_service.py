"""
@module: test_card_printings_service
"""

import threading
from datetime import datetime
from unittest import TestCase
from unittest.mock import MagicMock, patch

import requests

from application.domain.enums.card_game import CardGame
from application.domain.models.card import Card
from application.domain.models.card_set import CardSet
from application.domain.models.decklist_import import Printing
from application.services import card_printings_service
from application.services.card_printings_service import (
    CardPrintingsService,
    joined,
    tcgdex_numbers,
)
from infrastructure.clients.tcgdex_client import TcgdexSet

NOW = datetime(2026, 10, 27, 12)
POKEMON = CardGame.POKEMON
MAGIC = CardGame.MAGIC
ONE_PIECE = CardGame.ONE_PIECE

TWM = CardSet(game=POKEMON, code="TWM", api_set_id="sv06", name="Twilight Masquerade")
FIRE = [("mee-002", "Fire Energy")]
MEE = CardSet(game=POKEMON, code="MEE", api_set_id="mee", name="Mega Evolution Energy")


def _card(api_id: str, name: str, *, lang: str = "en", game=POKEMON, image: str = None):
    """A card as a client answers it."""
    return Card(
        game=game,
        api_id=api_id,
        name=name,
        image_url=f"https://assets.tcgdex.net/{lang}/{api_id}/low.webp" if image is None else image,
        type="Pokemon",
        set_name="Twilight Masquerade",
        lang=lang,
    )


class TestHelpers(TestCase):
    """The numbers of TCGdex and the join of two languages"""

    def test_tcgdex_numbers_pad_to_three_digits_first(self):
        """95 is tried as 095 first, then as printed; 128 and TG05 are themselves"""
        self.assertEqual(tcgdex_numbers("95"), ["095", "95"])
        self.assertEqual(tcgdex_numbers("10"), ["010", "10"])
        self.assertEqual(tcgdex_numbers("4"), ["004", "4"])
        self.assertEqual(tcgdex_numbers("128"), ["128"])
        self.assertEqual(tcgdex_numbers("TG05"), ["TG05"])

    def test_joined_takes_the_portuguese_name_and_picture(self):
        """Portuguese name, English name beside it, Portuguese picture"""
        card = joined(
            _card("me01-119", "Lillie's Determination"),
            _card("me01-119", "Determinação da Lílian", lang="pt"),
        )

        self.assertEqual(
            (card.name, card.name_en, card.lang, card.image_url),
            (
                "Determinação da Lílian",
                "Lillie's Determination",
                "pt",
                "https://assets.tcgdex.net/pt/me01-119/low.webp",
            ),
        )

    def test_joined_falls_back_on_what_there_is(self):
        """No Portuguese picture keeps the English one; one language alone is
        itself; no picture at all is no card"""
        english = _card("x-1", "Dreepy")

        self.assertEqual(
            joined(english, _card("x-1", "Dreepy", lang="pt", image="")).image_url,
            english.image_url,
        )
        self.assertEqual(joined(english, None), english)
        self.assertIsNone(joined(_card("x-1", "Dreepy", image=""), None))
        self.assertIsNone(joined(None, None))


class TestPokemonPrintings(TestCase):
    """Pokémon: the code becomes the edition, the number the card"""

    def setUp(self):
        self.cards_repo = MagicMock()
        self.sets_repo = MagicMock()
        self.tcgdex = MagicMock()
        self.cards_repo.get.return_value = None
        self.cards_repo.list_by_name.return_value = []
        self.sets_repo.get.side_effect = lambda game, code: {"TWM": TWM, "MEE": MEE}.get(code)
        self.sut = CardPrintingsService(
            self.cards_repo, self.sets_repo, tcgdex=self.tcgdex, scryfall=MagicMock()
        )

        for patcher in (
            patch.dict(card_printings_service.OPENED_EDITIONS, clear=True),
            patch.object(card_printings_service, "UNUSABLE_PRINTINGS", set()),
            patch(
                "application.services.card_printings_service.datetime_utils.now",
                return_value=NOW,
            ),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _cards_by_id(self, cards: dict):
        """TCGdex answers these (id, lang) cards, and 404 for the others."""
        self.tcgdex.get_card.side_effect = lambda card_id, lang: cards.get((card_id, lang))

    def test_a_known_code_takes_the_card_of_the_padded_number(self):
        """TWM 95 is sv06-095, asked in both languages and stored, with no
        list of editions"""
        self._cards_by_id(
            {
                ("sv06-095", "en"): _card("sv06-095", "Munkidori"),
                ("sv06-095", "pt"): _card("sv06-095", "Munkidori", lang="pt"),
            }
        )

        card = self.sut.find(POKEMON, Printing(name="Munkidori", code="TWM", number="95"))

        self.assertEqual((card.api_id, card.lang), ("sv06-095", "pt"))
        self.assertCountEqual(
            [call.args for call in self.tcgdex.get_card.call_args_list],
            [("sv06-095", "en"), ("sv06-095", "pt")],
        )
        self.cards_repo.save_cards.assert_called_once_with(POKEMON, [card], fetched_at=NOW)
        self.tcgdex.list_set_ids.assert_not_called()

    def test_the_number_as_printed_when_the_padded_one_is_missing(self):
        """An old edition numbers without zeros: base1-4 after base1-004"""
        base = CardSet(game=POKEMON, code="BS", api_set_id="base1", name="Base Set")
        self.sets_repo.get.side_effect = lambda game, code: base
        self._cards_by_id({("base1-4", "en"): _card("base1-4", "Charizard")})

        card = self.sut.find(POKEMON, Printing(name="Charizard", code="BS", number="4"))

        self.assertEqual(card.api_id, "base1-4")

    def test_the_cache_comes_before_the_network(self):
        """A printing already stored calls no API"""
        stored = _card("sv06-128", "Dreepy", lang="pt")
        self.cards_repo.get.return_value = stored

        card = self.sut.find(POKEMON, Printing(name="Dreepy", code="TWM", number="128"))

        self.assertEqual(card, stored)
        self.cards_repo.get.assert_called_once_with(POKEMON, "sv06-128")
        self.tcgdex.get_card.assert_not_called()
        self.cards_repo.save_cards.assert_not_called()

    def test_english_and_portuguese_are_asked_at_once(self):
        """Both calls are out before either answers, and the database stays
        on the thread of the caller"""
        barrier = threading.Barrier(2, timeout=2)
        db_threads = []

        def card(card_id, lang):
            barrier.wait()
            return _card(card_id, "Dreepy", lang=lang)

        self.tcgdex.get_card.side_effect = card
        self.cards_repo.get.side_effect = lambda *_: db_threads.append(
            threading.current_thread()
        )
        self.cards_repo.save_cards.side_effect = lambda *_, **__: db_threads.append(
            threading.current_thread()
        )

        card = self.sut.find(POKEMON, Printing(name="Dreepy", code="TWM", number="128"))

        self.assertEqual(card.api_id, "sv06-128")
        self.assertEqual(set(db_threads), {threading.current_thread()})

    def test_a_number_of_another_card_looks_by_name_in_the_edition(self):
        """MEE 10 is Water Energy on TCGdex: Fire Energy is found by its name
        in the edition (mee-002), the first of that name"""
        self.tcgdex.get_set.return_value = TcgdexSet(
            id="mee",
            name="Mega Evolution Energy",
            code="MEE",
            cards=[
                ("mee-001", "Grass Energy"),
                ("mee-002", "Fire Energy"),
                ("mee-009", "Fire Energy"),
            ],
        )
        self._cards_by_id(
            {
                ("mee-010", "en"): _card("mee-010", "Water Energy"),
                ("mee-002", "en"): _card("mee-002", "Fire Energy"),
            }
        )

        card = self.sut.find(POKEMON, Printing(name="Fire Energy", code="MEE", number="10"))

        self.assertEqual(card.api_id, "mee-002")
        self.tcgdex.get_set.assert_called_once_with("mee")
        # The padded number held another card: the number as printed is not asked.
        self.assertEqual(
            {call.args[0] for call in self.tcgdex.get_card.call_args_list}, {"mee-010", "mee-002"}
        )

    def test_an_opened_edition_skips_the_numbers_it_has_not(self):
        """With the edition already opened, a number it has not is not asked"""
        card_printings_service.OPENED_EDITIONS["mee"] = TcgdexSet(
            id="mee", name="Mega Evolution Energy", code="MEE", cards=FIRE
        )
        self._cards_by_id({("mee-002", "en"): _card("mee-002", "Fire Energy")})

        card = self.sut.find(POKEMON, Printing(name="Fire Energy", code="MEE", number="10"))

        self.assertEqual(card.api_id, "mee-002")
        self.assertEqual(
            {call.args[0] for call in self.tcgdex.get_card.call_args_list}, {"mee-002"}
        )
        self.tcgdex.get_set.assert_not_called()

    def test_the_name_in_the_edition_is_read_from_the_cache_first(self):
        """A card of that name already stored in the edition calls nothing"""
        stored = _card("mee-002", "Energia de Fogo", lang="pt").model_copy(
            update={"name_en": "Fire Energy"}
        )
        card_printings_service.OPENED_EDITIONS["mee"] = TcgdexSet(id="mee", name="MEE", cards=[])
        self.cards_repo.list_by_name.side_effect = lambda game, term, lang: (
            [_card("base1-98", "Fire Energy", lang="pt"), stored] if lang == "pt" else []
        )

        card = self.sut.find(POKEMON, Printing(name="Fire Energy", code="MEE", number="10"))

        self.assertEqual(card, stored)
        self.tcgdex.get_card.assert_not_called()
        self.tcgdex.get_set.assert_not_called()

    def test_no_card_of_that_name_in_the_edition_is_none(self):
        """No equal name, not even in the edition: no card, nothing guessed"""
        self.tcgdex.get_set.return_value = TcgdexSet(
            id="sv06", name="TWM", cards=[("sv06-128", "Dreepy"), ("sv06-129", "Drakloak")]
        )
        self._cards_by_id({("sv06-128", "en"): _card("sv06-128", "Dreepy")})

        self.assertIsNone(
            self.sut.find(POKEMON, Printing(name="Dreep", code="TWM", number="128"))
        )

    def test_an_unknown_code_opens_the_new_editions_newest_first(self):
        """An unknown code lists the editions, opens only those not stored,
        newest first, stores the codes found and stops at the code"""
        self.sets_repo.get.side_effect = [None, MEE]
        self.sets_repo.list_api_set_ids.return_value = {"sv06"}
        self.tcgdex.list_set_ids.return_value = ["base1", "sv06", "sv07", "me01", "mee", "me05"]
        editions = {
            "me05": TcgdexSet(id="me05", name="Pitch Black", code="PBL"),
            "mee": TcgdexSet(
                id="mee",
                name="Mega Evolution Energy",
                code="MEE",
                cards=[("mee-002", "Fire Energy")],
            ),
            "me01": TcgdexSet(id="me01", name="Mega Evolution", code="MEG"),
            "sv07": TcgdexSet(id="sv07", name="Stellar Crown"),
        }
        self.tcgdex.get_set.side_effect = editions.get
        self._cards_by_id({("mee-002", "en"): _card("mee-002", "Fire Energy")})

        with patch("application.services.card_printings_service.SET_WORKERS", 2):
            card = self.sut.find(POKEMON, Printing(name="Fire Energy", code="MEE", number="002"))

        self.assertEqual(card.api_id, "mee-002")
        self.assertEqual(
            [call.args[0] for call in self.tcgdex.get_set.call_args_list], ["me05", "mee"]
        )
        [saved] = self.sets_repo.save.call_args_list
        self.assertEqual(
            [(s.code, s.api_set_id, s.updated_at) for s in saved.args[0]],
            [("PBL", "me05", NOW), ("MEE", "mee", NOW)],
        )

    def test_a_code_found_later_and_one_that_never_exists(self):
        """A code no edition has opens every new edition once and is none,
        and the editions with no code are not opened again in this process"""
        self.sets_repo.get.return_value = None
        self.sets_repo.list_api_set_ids.return_value = set()
        self.tcgdex.list_set_ids.return_value = ["a", "b", "c"]
        self.tcgdex.get_set.side_effect = lambda set_id: TcgdexSet(
            id=set_id, name=set_id, code="OLD" if set_id == "a" else None
        )

        with patch("application.services.card_printings_service.SET_WORKERS", 1):
            self.assertIsNone(self.sut.find(POKEMON, Printing(name="X", code="ZZZ", number="1")))
            opened = [call.args[0] for call in self.tcgdex.get_set.call_args_list]
            self.assertEqual(opened, ["c", "b", "a"])

            self.tcgdex.get_set.reset_mock()
            self.sut.find(POKEMON, Printing(name="X", code="ZZY", number="1"))

        self.tcgdex.get_set.assert_not_called()
        self.tcgdex.list_set_ids.assert_called_once()
        self.assertEqual(
            [call.args[0][0].code for call in self.sets_repo.save.call_args_list if call.args[0]],
            ["OLD"],
        )

    def test_a_code_of_an_older_edition_is_found_in_a_later_batch(self):
        """The first batch stores a code that is not the one asked: the search
        goes on, and the code of an older edition is found in the last batch"""
        stored = {}
        self.sets_repo.save.side_effect = lambda sets: stored.update({s.code: s for s in sets})
        self.sets_repo.get.side_effect = lambda game, code: stored.get(code)
        self.sets_repo.list_api_set_ids.return_value = set()
        self.tcgdex.list_set_ids.return_value = ["a", "b", "c"]
        codes = {"a": "OLD", "c": "NEW"}
        self.tcgdex.get_set.side_effect = lambda set_id: TcgdexSet(
            id=set_id, name=set_id, code=codes.get(set_id), cards=[(f"{set_id}-001", "X")]
        )
        self._cards_by_id({("a-001", "en"): _card("a-001", "X")})

        with patch("application.services.card_printings_service.SET_WORKERS", 1):
            card = self.sut.find(POKEMON, Printing(name="X", code="OLD", number="1"))

        self.assertEqual(card.api_id, "a-001")
        self.assertEqual(
            [call.args[0] for call in self.tcgdex.get_set.call_args_list], ["c", "b", "a"]
        )
        self.assertEqual(set(stored), {"NEW", "OLD"})

    def test_a_promo_code_of_tcg_live_becomes_the_one_of_tcgdex(self):
        """Each promo code of TCG Live is the one of TCGdex: Mew ex PR-SV 53 is
        svp-053, and so on for SM, XY and BW"""
        for live, tcgdex, set_id in (
            ("PR-SV", "SVP", "svp"),
            ("PR-SM", "SMP", "smp"),
            ("PR-XY", "XYP", "xyp"),
            ("PR-BLW", "BWP", "bwp"),
        ):
            with self.subTest(live=live):
                self.sets_repo.reset_mock()
                promos = CardSet(game=POKEMON, code=tcgdex, api_set_id=set_id, name=tcgdex)
                self.sets_repo.get.side_effect = (
                    lambda game, code, promos=promos: promos if code == promos.code else None
                )
                self._cards_by_id({(f"{set_id}-053", "en"): _card(f"{set_id}-053", "Mew ex")})

                card = self.sut.find(POKEMON, Printing(name="Mew ex", code=live, number="53"))

                self.assertEqual(card.api_id, f"{set_id}-053")
                self.sets_repo.get.assert_called_once_with(POKEMON, tcgdex)
                self.tcgdex.list_set_ids.assert_not_called()

    def test_an_edition_already_stored_is_not_opened_again(self):
        """The editions the table holds are skipped, even the newest"""
        self.sets_repo.get.side_effect = [None, MEE]
        self.sets_repo.list_api_set_ids.return_value = {"me05"}
        self.tcgdex.list_set_ids.return_value = ["sv06", "mee", "me05"]
        self.tcgdex.get_set.return_value = TcgdexSet(
            id="mee", name="Mega Evolution Energy", code="MEE", cards=FIRE
        )
        self._cards_by_id({("mee-002", "en"): _card("mee-002", "Fire Energy")})

        with patch("application.services.card_printings_service.SET_WORKERS", 1):
            self.sut.find(POKEMON, Printing(name="Fire Energy", code="MEE", number="2"))

        self.assertEqual([call.args[0] for call in self.tcgdex.get_set.call_args_list], ["mee"])

    def test_the_card_found_in_the_edition_is_checked_again(self):
        """The edition lists the name, but the card read is named otherwise:
        no card"""
        self.tcgdex.get_set.return_value = TcgdexSet(
            id="mee", name="MEE", cards=[("mee-002", "Fire Energy")]
        )
        self._cards_by_id({("mee-002", "en"): _card("mee-002", "Basic Fire Energy")})

        self.assertIsNone(
            self.sut.find(POKEMON, Printing(name="Fire Energy", code="MEE", number="10"))
        )

    def test_a_broken_body_is_none_so_the_name_path_runs(self):
        """A body of the wrong shape (ValueError, KeyError) is no printing, not a 500"""
        for error in (ValueError("not json"), KeyError("name")):
            with self.subTest(error=type(error).__name__):
                self.tcgdex.get_card.side_effect = error

                self.assertIsNone(
                    self.sut.find(POKEMON, Printing(name="Dreepy", code="TWM", number="128"))
                )

    def test_the_name_in_the_edition_is_equal_not_contained(self):
        """Looking for "Pikachu", the "Pikachu ex" listed before it does not do"""
        self.tcgdex.get_set.return_value = TcgdexSet(
            id="sv06", name="TWM", cards=[("sv06-001", "Pikachu ex"), ("sv06-002", "Pikachu")]
        )
        self._cards_by_id(
            {
                ("sv06-001", "en"): _card("sv06-001", "Pikachu ex"),
                ("sv06-002", "en"): _card("sv06-002", "Pikachu"),
            }
        )

        card = self.sut.find(POKEMON, Printing(name="Pikachu", code="TWM", number="999"))

        self.assertEqual(card.api_id, "sv06-002")

    def test_a_printing_with_no_picture_is_not_asked_again(self):
        """mee-002 has no picture in either language: none, and the next line
        or import of the process asks TCGdex nothing about it"""
        card_printings_service.OPENED_EDITIONS["mee"] = TcgdexSet(
            id="mee", name="MEE", cards=[("mee-002", "Fire Energy")]
        )
        self._cards_by_id({("mee-002", "en"): _card("mee-002", "Fire Energy", image="")})

        for _ in range(2):
            self.assertIsNone(
                self.sut.find(POKEMON, Printing(name="Fire Energy", code="MEE", number="10"))
            )

        self.assertEqual(self.tcgdex.get_card.call_count, 2)
        self.assertIn("mee-002", card_printings_service.UNUSABLE_PRINTINGS)
        self.cards_repo.save_cards.assert_not_called()

    def test_a_code_in_lower_case_is_stored_in_capitals(self):
        """TCGdex writing "mee" still finds MEE"""
        stored = {}
        self.sets_repo.save.side_effect = lambda sets: stored.update({s.code: s for s in sets})
        self.sets_repo.get.side_effect = lambda game, code: stored.get(code)
        self.sets_repo.list_api_set_ids.return_value = set()
        self.tcgdex.list_set_ids.return_value = ["mee"]
        self.tcgdex.get_set.return_value = TcgdexSet(id="mee", name="MEE", code="mee", cards=FIRE)
        self._cards_by_id({("mee-002", "en"): _card("mee-002", "Fire Energy")})

        card = self.sut.find(POKEMON, Printing(name="Fire Energy", code="MEE", number="2"))

        self.assertEqual(card.api_id, "mee-002")
        self.assertEqual(set(stored), {"MEE"})

    def test_the_cache_comes_before_the_memory_of_unusable_printings(self):
        """A printing stored since it was found unusable is answered from the cache"""
        stored = _card("sv06-128", "Dreepy")
        card_printings_service.UNUSABLE_PRINTINGS.add("sv06-128")
        self.cards_repo.get.return_value = stored

        self.assertEqual(
            self.sut.find(POKEMON, Printing(name="Dreepy", code="TWM", number="128")), stored
        )

    def test_a_good_printing_is_not_remembered_as_unusable(self):
        """Only a printing with no use goes to the memory"""
        self._cards_by_id({("sv06-128", "en"): _card("sv06-128", "Dreepy")})

        self.sut.find(POKEMON, Printing(name="Dreepy", code="TWM", number="128"))

        self.assertNotIn("sv06-128", card_printings_service.UNUSABLE_PRINTINGS)

    def test_the_memory_of_unusable_printings_has_a_ceiling(self):
        """The ceiling is 1000: the 1000th goes in beside the 999, the 1001st
        empties it before going in"""
        self._cards_by_id({})
        self.tcgdex.get_set.return_value = None
        printing = Printing(name="Dreepy", code="TWM", number="128")

        for before, after in ((999, 1000), (1000, 1)):
            with self.subTest(before=before):
                memory = card_printings_service.UNUSABLE_PRINTINGS
                memory.clear()
                memory.update(f"x-{n}" for n in range(before))

                self.sut.find(POKEMON, printing)

                self.assertEqual(len(memory), after)
                self.assertIn("sv06-128", memory)

    def test_a_failed_api_is_none_so_the_name_path_runs(self):
        """TCGdex down: no printing, no error"""
        self.tcgdex.get_card.side_effect = requests.ConnectionError("down")

        self.assertIsNone(
            self.sut.find(POKEMON, Printing(name="Dreepy", code="TWM", number="128"))
        )

    def test_other_games_have_no_printings(self):
        """Yu-Gi-Oh! and the others go by the name"""
        self.assertIsNone(
            self.sut.find(CardGame.YUGIOH, Printing(name="Kuriboh", code="LOB", number="1"))
        )
        self.sets_repo.get.assert_not_called()


class TestMagicPrintings(TestCase):
    """Magic: Scryfall by set code and number"""

    def setUp(self):
        self.cards_repo = MagicMock()
        self.sets_repo = MagicMock()
        self.scryfall = MagicMock()
        self.sut = CardPrintingsService(
            self.cards_repo, self.sets_repo, tcgdex=MagicMock(), scryfall=self.scryfall
        )
        patcher = patch(
            "application.services.card_printings_service.datetime_utils.now", return_value=NOW
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.bolt = _card(
            "en-bolt", "Lightning Bolt", game=MAGIC, image="https://cards.scryfall.io/b.jpg"
        )
        self.raio = self.bolt.model_copy(
            update={
                "api_id": "pt-bolt",
                "name": "Relâmpago",
                "name_en": "Lightning Bolt",
                "lang": "pt",
            }
        )

    def test_the_portuguese_printing_is_kept_when_there_is_one(self):
        """M10 146 in Portuguese, stored, and its code remembered"""
        self.scryfall.get_printing.side_effect = lambda code, number, lang: (
            self.raio if lang == "pt" else self.bolt
        )

        card = self.sut.find(MAGIC, Printing(name="Lightning Bolt", code="M10", number="146"))

        self.assertEqual(card.api_id, "pt-bolt")
        self.assertCountEqual(
            [call.args for call in self.scryfall.get_printing.call_args_list],
            [("M10", "146", "en"), ("M10", "146", "pt")],
        )
        self.cards_repo.save_cards.assert_called_once_with(MAGIC, [card], fetched_at=NOW)
        [saved] = self.sets_repo.save.call_args.args[0]
        self.assertEqual((saved.game, saved.code, saved.api_set_id), (MAGIC, "M10", "m10"))

    def test_the_english_printing_when_there_is_no_portuguese(self):
        """No Portuguese printing keeps the English one"""
        self.scryfall.get_printing.side_effect = lambda code, number, lang: (
            None if lang == "pt" else self.bolt
        )

        card = self.sut.find(MAGIC, Printing(name="Lightning Bolt", code="M10", number="146"))

        self.assertEqual(card.api_id, "en-bolt")
        self.scryfall.search_in_set.assert_not_called()

    def test_another_card_at_that_number_looks_by_name_in_the_set(self):
        """The number holds another card: the card of that name in the set"""
        shock = _card("en-shock", "Shock", game=MAGIC, image="https://cards.scryfall.io/s.jpg")
        self.scryfall.get_printing.side_effect = lambda code, number, lang: (
            None if lang == "pt" else shock
        )
        self.scryfall.search_in_set.return_value = [self.bolt]

        card = self.sut.find(MAGIC, Printing(name="Lightning Bolt", code="M10", number="1"))

        self.assertEqual(card.api_id, "en-bolt")
        self.scryfall.search_in_set.assert_called_once_with("M10", "Lightning Bolt")

    def test_a_body_nested_too_deep_is_a_failed_api_and_the_name_path_runs(self):
        """`.json()` of 19 MiB of `[` raises RecursionError, which is one more way the API failed:
        no printing and no error, so the line is looked up by its name"""
        self.scryfall.get_printing.side_effect = RecursionError("maximum recursion depth")

        self.assertIsNone(
            self.sut.find(MAGIC, Printing(name="Lightning Bolt", code="M10", number="146"))
        )

    def test_no_card_of_that_name_is_none_and_nothing_is_stored(self):
        """No equal name anywhere in the set: none, nothing stored"""
        self.scryfall.get_printing.return_value = None
        self.scryfall.search_in_set.return_value = [self.bolt]

        self.assertIsNone(
            self.sut.find(MAGIC, Printing(name="Lightning", code="M10", number="146"))
        )
        self.cards_repo.save_cards.assert_not_called()
        self.sets_repo.save.assert_not_called()


class TestOnePiecePrintings(TestCase):
    """One Piece: the card code is the printing"""

    def setUp(self):
        self.cards_repo = MagicMock()
        self.optcg = MagicMock()
        self.cards_repo.get.return_value = None
        self.sut = CardPrintingsService(
            self.cards_repo, MagicMock(), tcgdex=MagicMock(), scryfall=MagicMock(), optcg=self.optcg
        )
        patcher = patch(
            "application.services.card_printings_service.datetime_utils.now", return_value=NOW
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.nami = _card(
            "OP01-016", "Nami", game=ONE_PIECE, image="https://optcgapi.com/media/OP01-016.jpg"
        )
        self.code = Printing(name="", code="OP01-016", number="")

    def test_the_code_is_asked_of_the_api_and_stored(self):
        """The cache first (a miss), then optcgapi by the code; the card is stored"""
        self.optcg.get_card.return_value = self.nami

        self.assertEqual(self.sut.find(ONE_PIECE, self.code), self.nami)

        self.cards_repo.get.assert_called_once_with(ONE_PIECE, "OP01-016")
        self.optcg.get_card.assert_called_once_with("OP01-016")
        self.cards_repo.save_cards.assert_called_once_with(ONE_PIECE, [self.nami], fetched_at=NOW)

    def test_the_cache_comes_before_the_network(self):
        """A code already stored calls no API and stores nothing"""
        self.cards_repo.get.return_value = self.nami

        self.assertEqual(self.sut.find(ONE_PIECE, self.code), self.nami)

        self.optcg.get_card.assert_not_called()
        self.cards_repo.save_cards.assert_not_called()

    def test_the_name_of_the_line_is_not_asked(self):
        """The code is the whole id: Zoro OP01-016 is still OP01-016"""
        self.optcg.get_card.return_value = self.nami

        found = self.sut.find(ONE_PIECE, Printing(name="Zoro", code="OP01-016", number=""))

        self.assertEqual(found, self.nami)

    def test_a_code_no_list_has_is_none_and_nothing_is_stored(self):
        """None, so the name of the line is looked up"""
        self.optcg.get_card.return_value = None

        self.assertIsNone(self.sut.find(ONE_PIECE, self.code))
        self.cards_repo.save_cards.assert_not_called()

    def test_a_failed_api_is_none_so_the_name_path_runs(self):
        """optcgapi down: no printing, no error"""
        self.optcg.get_card.side_effect = requests.ConnectionError("down")

        self.assertIsNone(self.sut.find(ONE_PIECE, self.code))
