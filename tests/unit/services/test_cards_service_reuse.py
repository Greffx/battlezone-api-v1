"""
@module: test_cards_service_reuse

BP-61: the term remembered without accents, a longer term answered from a
shorter one searched in full, and the Pokémon catalog answering alone.
"""

from datetime import date, timedelta
from unittest import TestCase
from unittest.mock import MagicMock, call, patch

from application.domain.enums.card_game import CardGame
from application.services.cards_service import (
    ACCENT_BLIND,
    CONTAINS_SEARCH,
    CardsService,
    is_plain_term,
    search_key,
)
from infrastructure.clients.card_results import CardList
from utils import datetime_utils

from tests.unit.services import test_cards_service as samples

# pylint: disable=protected-access
NOW = samples.NOW
SERVICE = "application.services.cards_service"


def _game_card(game: CardGame, api_id: str, name: str, lang: str = "en"):
    """A card of any game."""
    return samples._card(api_id, name, lang).model_copy(update={"game": game})


def _client(*answers):
    """A client answering each call with the next list; `complete` on a CardList."""
    client = MagicMock()
    client.search.side_effect = list(answers)

    return client


@patch(f"{SERVICE}.datetime_utils.now", return_value=NOW)
class TestSearchKey(TestCase):
    """The term as it is remembered"""

    def test_the_games_whose_api_ignores_accents_fold_the_term(self, unused_now):
        """The five checked on the real APIs (Digimon on 05/11/2026); the others keep the accents"""
        self.assertEqual(
            {game for game in CardGame if search_key(game, "relâmpago") == "relampago"},
            ACCENT_BLIND,
        )
        self.assertEqual(
            ACCENT_BLIND,
            {
                CardGame.MAGIC,
                CardGame.YUGIOH,
                CardGame.LORCANA,
                CardGame.ONE_PIECE,
                CardGame.DIGIMON,
            },
        )
        self.assertEqual(search_key(CardGame.RIFTBOUND, "jínx"), "jínx")
        self.assertEqual(search_key(CardGame.POKEMON, "pokémon"), "pokémon")

    def test_the_games_that_match_by_contains_are_the_ones_but_riftbound(self, unused_now):
        """Riftcodex is approximate and cut at 10"""
        self.assertEqual(CONTAINS_SEARCH, set(CardGame) - {CardGame.RIFTBOUND})


@patch(f"{SERVICE}.datetime_utils.now", return_value=NOW)
class TestAccentlessTerm(TestCase):
    """item 2: relâmpago and relampago are one search"""

    def setUp(self):
        self.store = samples._MemoryCards()

    def test_the_accented_term_then_the_plain_one_calls_the_api_once(self, unused_now):
        """The term goes to the API as the player typed it; the row and the second
        search use the term without accents"""
        client = _client(CardList([_game_card(CardGame.LORCANA, "1", "Relâmpago")], complete=True))
        sut = CardsService(repo=self.store, clients={CardGame.LORCANA: client})

        first = sut.search(CardGame.LORCANA, "  Relâmpago ")
        second = sut.search(CardGame.LORCANA, "relampago")

        self.assertEqual(second, first)
        client.search.assert_called_once_with("relâmpago")
        self.assertEqual(list(self.store.searched), [(CardGame.LORCANA, "relampago", "en")])

    def test_the_plain_term_then_the_accented_one_calls_the_api_once(self, unused_now):
        """And the other way round: the API got what was typed first"""
        client = _client(CardList([_game_card(CardGame.MAGIC, "1", "Relâmpago")]), CardList())
        sut = CardsService(repo=self.store, clients={CardGame.MAGIC: client})

        first = sut.search(CardGame.MAGIC, "relampago")
        second = sut.search(CardGame.MAGIC, "RELÂMPAGO")

        self.assertEqual(second, first)
        self.assertEqual(
            sorted(c.args[0] for c in client.search.call_args_list), ["relampago", "relampago"]
        )
        self.assertEqual(client.search.call_count, 2)  # pt and en, one search each
        self.assertEqual(
            sorted(self.store.searched),
            [(CardGame.MAGIC, "relampago", "en"), (CardGame.MAGIC, "relampago", "pt")],
        )

    def test_a_game_that_does_not_ignore_accents_keeps_them_in_the_term(self, unused_now):
        """Riftbound: jínx and jinx are two searches, each asked and each kept"""
        client = _client(CardList(), CardList())
        sut = CardsService(repo=self.store, clients={CardGame.RIFTBOUND: client})

        sut.search(CardGame.RIFTBOUND, "jínx")
        sut.search(CardGame.RIFTBOUND, "jinx")

        self.assertEqual(client.search.call_args_list, [call("jínx"), call("jinx")])
        self.assertEqual(
            sorted(term for (_, term, _) in self.store.searched), ["jinx", "jínx"]
        )

    def test_pokemon_before_the_catalog_keeps_them_too(self, unused_now):
        """TCGdex takes pokémon and pokemon for different names"""
        client = _client(CardList(), CardList(), CardList(), CardList())
        sut = CardsService(repo=self.store, clients={CardGame.POKEMON: client})

        sut.search(CardGame.POKEMON, "pokémon")
        sut.search(CardGame.POKEMON, "pokemon")

        self.assertEqual(client.search.call_count, 4)


@patch(f"{SERVICE}.datetime_utils.now", return_value=NOW)
class TestLongerTermFromAShorterOne(TestCase):
    """item 3: drag then dragap"""

    def setUp(self):
        self.store = samples._MemoryCards()

    def _service(self, game, answer):
        """A service for one game whose API answers once, in English only."""
        client = _client(answer)
        self.store.get_catalog = MagicMock(return_value={})

        return CardsService(repo=self.store, clients={game: client}), client

    def _dragons(self, game=CardGame.LORCANA, **kwargs):
        """Two cards that hold 'dragap'... and one that holds only 'drag'."""
        return CardList(
            [
                _game_card(game, "1", "Dragaporte"),
                _game_card(game, "2", "Dragapo Branco"),
                _game_card(game, "3", "Dragon Fire"),
            ],
            **kwargs,
        )

    def test_after_a_complete_search_the_longer_term_does_not_call_the_api(self, unused_now):
        """dragap is answered from what drag stored, with the rule of the search, and
        writes no row of its own"""
        sut, client = self._service(CardGame.LORCANA, self._dragons(complete=True))
        sut.search(CardGame.LORCANA, "drag")
        client.search.reset_mock()

        result = sut.search(CardGame.LORCANA, "dragap")

        self.assertEqual([card.api_id for card in result], ["2", "1"])
        client.search.assert_not_called()
        self.assertEqual(list(self.store.searched), [(CardGame.LORCANA, "drag", "en")])

    def test_after_an_incomplete_search_the_api_is_called(self, unused_now):
        """drag was cut: dragap may have cards drag never brought"""
        client = _client(self._dragons(), CardList([_game_card(CardGame.LORCANA, "9", "Dragapo")]))
        self.store.get_catalog = MagicMock(return_value={})
        sut = CardsService(repo=self.store, clients={CardGame.LORCANA: client})
        sut.search(CardGame.LORCANA, "drag")

        result = sut.search(CardGame.LORCANA, "dragap")

        self.assertEqual(client.search.call_args_list, [call("drag"), call("dragap")])
        self.assertIn("9", [card.api_id for card in result])
        self.assertIn((CardGame.LORCANA, "dragap", "en"), self.store.searched)

    def test_a_game_with_the_reuse_off_calls_the_api(self, unused_now):
        """Riftbound is never reused, whatever was said complete"""
        client = _client(
            self._dragons(CardGame.RIFTBOUND, complete=True), CardList(), CardList()
        )
        self.store.get_catalog = MagicMock(return_value={})
        sut = CardsService(repo=self.store, clients={CardGame.RIFTBOUND: client})
        sut.search(CardGame.RIFTBOUND, "drag")

        sut.search(CardGame.RIFTBOUND, "dragap")

        self.assertEqual(client.search.call_args_list, [call("drag"), call("dragap")])

    def test_a_term_that_does_not_hold_the_shorter_one_calls_the_api(self, unused_now):
        """'drag' is not inside 'dgarap', nor 'dro'"""
        client = _client(
            self._dragons(complete=True), CardList(), CardList()
        )
        self.store.get_catalog = MagicMock(return_value={})
        sut = CardsService(repo=self.store, clients={CardGame.LORCANA: client})
        sut.search(CardGame.LORCANA, "drag")

        sut.search(CardGame.LORCANA, "dgarap")
        sut.search(CardGame.LORCANA, "dro")

        self.assertEqual(client.search.call_count, 3)

    def test_a_shorter_search_older_than_30_days_does_not_count(self, unused_now):
        """The shorter term is itself a stale answer"""
        sut, client = self._service(CardGame.LORCANA, self._dragons(complete=True))
        sut.search(CardGame.LORCANA, "drag")
        self.store.searched[(CardGame.LORCANA, "drag", "en")] = NOW - timedelta(days=30)
        client.search.side_effect = [CardList()]

        sut.search(CardGame.LORCANA, "dragap")

        self.assertEqual(client.search.call_count, 2)

    def test_the_reuse_is_by_language(self, unused_now):
        """A complete Portuguese search of drag does not stand for the English one"""
        client = MagicMock()
        client.search.side_effect = lambda term, lang="en": CardList(
            [_game_card(CardGame.YUGIOH, "1", "Dragaporte", "pt")] if lang == "pt" else [],
            complete=lang == "pt",
        )
        self.store.get_catalog = MagicMock(return_value={})
        sut = CardsService(repo=self.store, clients={CardGame.YUGIOH: client})
        sut.search(CardGame.YUGIOH, "drag")
        client.search.reset_mock()

        result = sut.search(CardGame.YUGIOH, "dragap")

        # Portuguese from the database; English, never complete here, asked.
        self.assertEqual(client.search.call_args_list, [call("dragap")])
        self.assertEqual([card.api_id for card in result], ["1"])

    def test_the_reuse_also_happens_with_the_accent_folded_key(self, unused_now):
        """dragão complete, then dragão x: the keys are compared without accents"""
        sut, client = self._service(
            CardGame.LORCANA,
            CardList([_game_card(CardGame.LORCANA, "1", "Dragão Azul")], complete=True),
        )
        sut.search(CardGame.LORCANA, "dragão")
        client.search.reset_mock()

        result = sut.search(CardGame.LORCANA, "DRAGAO a")

        client.search.assert_not_called()
        self.assertEqual([card.api_id for card in result], ["1"])

    def test_the_flag_the_client_gave_is_stored(self, unused_now):
        """True from a CardList, False from a plain list"""
        repo = MagicMock()
        repo.get_searched_at.return_value = None
        repo.get_catalog.return_value = {}
        repo.has_complete_search_contained.return_value = False
        client = _client(CardList([], complete=True), [])
        sut = CardsService(repo=repo, clients={CardGame.LORCANA: client})

        sut.search(CardGame.LORCANA, "elsa")
        sut.search(CardGame.LORCANA, "olaf")

        self.assertEqual(
            [c.kwargs["complete"] for c in repo.save_search.call_args_list], [True, False]
        )

    def test_only_a_plain_term_is_stored_as_complete(self, unused_now):
        """Lorcana: 'mouse -' is read by Lorcast as a negation and finds nothing, so
        it is never 'every card that holds it'; 'mouse' is. Any game, any character
        but letters, digits, space and apostrophe"""
        repo = MagicMock()
        repo.get_searched_at.return_value = None
        repo.get_catalog.return_value = {}
        repo.has_complete_search_contained.return_value = False
        client = MagicMock()
        client.search.return_value = CardList([], complete=True)
        sut = CardsService(repo=repo, clients={CardGame.LORCANA: client})

        for term, expected in (
            ("mouse", True),
            ("mouse -", False),
            ("- brave", False),
            ("mickey mouse - brave", False),
            ("dragão", True),
            ("o'brien", True),
            ("lim-dul", False),
            ("a:b", False),
            ("a_b", False),
            ("(x)", False),
        ):
            with self.subTest(term=term):
                repo.save_search.reset_mock()

                sut.search(CardGame.LORCANA, term)

                self.assertEqual(repo.save_search.call_args.kwargs["complete"], expected)

    def test_is_plain_term(self, unused_now):
        """Letters of any language, digits, spaces and apostrophes"""
        self.assertTrue(is_plain_term("pokémon center 2'"))
        for term in ("a-b", "a_b", "a.b", "a%", "a\b", '"a"', "a+b"):
            with self.subTest(term=term):
                self.assertFalse(is_plain_term(term))

    def test_the_repository_is_asked_with_a_30_day_window_and_the_key(self, unused_now):
        """For each language that has no fresh answer of its own"""
        repo = MagicMock()
        repo.get_searched_at.return_value = None
        repo.get_catalog.return_value = {}
        repo.has_complete_search_contained.return_value = True
        repo.list_by_name.return_value = []
        sut = CardsService(repo=repo, clients={CardGame.YUGIOH: MagicMock()})

        sut.search(CardGame.YUGIOH, "Dragão")

        self.assertEqual(
            repo.has_complete_search_contained.call_args_list,
            [
                call(CardGame.YUGIOH, "dragao", "pt", since=NOW - timedelta(days=30)),
                call(CardGame.YUGIOH, "dragao", "en", since=NOW - timedelta(days=30)),
            ],
        )

    def test_a_fresh_term_does_not_ask_for_a_shorter_one(self, unused_now):
        """It already answers from the database"""
        repo = MagicMock()
        repo.get_searched_at.return_value = NOW - timedelta(days=1)
        repo.get_catalog.return_value = {}
        repo.list_by_name.return_value = []
        sut = CardsService(repo=repo, clients={CardGame.LORCANA: MagicMock()})

        sut.search(CardGame.LORCANA, "elsa")

        repo.has_complete_search_contained.assert_not_called()


@patch(f"{SERVICE}.datetime_utils.now", return_value=NOW)
class TestPokemonFromTheCatalog(TestCase):
    """item 1: the search of Pokémon is local once the catalog is complete"""

    def setUp(self):
        self.repo = MagicMock()
        self.client = MagicMock()
        self.sut = CardsService(repo=self.repo, clients={CardGame.POKEMON: self.client})
        self.repo.get_catalog.return_value = {"pt": NOW - timedelta(days=3), "en": NOW}
        self.pikachu_pt = _game_card(CardGame.POKEMON, "base1-58", "Pikachu", "pt")
        self.raichu_en = _game_card(CardGame.POKEMON, "base1-14", "Raichu", "en")
        self.pikachu_en = _game_card(CardGame.POKEMON, "base1-58", "Pikachu", "en")

    def test_the_search_is_answered_by_the_database_alone(self, unused_now):
        """No API, no card_search read or written; the same rule as ever: pt first
        for the same card, those that start with the term first, cut at 60"""
        self.repo.list_by_name.side_effect = lambda game, term, lang, limit, one_per_name: {
            "pt": [self.pikachu_pt],
            "en": [self.raichu_en, self.pikachu_en],
        }[lang]

        result = self.sut.search(CardGame.POKEMON, "  Pika ")

        self.assertEqual(result, [self.pikachu_pt])
        self.assertEqual(
            self.repo.list_by_name.call_args_list,
            [
                call(CardGame.POKEMON, "pika", "pt", limit=60, one_per_name=False),
                call(CardGame.POKEMON, "pika", "en", limit=60, one_per_name=False),
            ],
        )
        self.client.search.assert_not_called()
        self.repo.get_searched_at.assert_not_called()
        self.repo.save_search.assert_not_called()
        self.repo.has_complete_search_contained.assert_not_called()

    def test_the_answer_is_cut_at_60_after_the_ranking(self, unused_now):
        """70 matches in English only: 60 come back"""
        cards = [_game_card(CardGame.POKEMON, f"x-{i:02}", f"Pikachu {i:02}") for i in range(70)]
        self.repo.list_by_name.side_effect = (
            lambda game, term, lang, limit, one_per_name: [] if lang == "pt" else cards[:limit]
        )

        result = self.sut.search(CardGame.POKEMON, "pikachu")

        self.assertEqual(result, cards[:60])

    def test_a_catalog_in_one_language_only_is_not_a_catalog(self, unused_now):
        """Portuguese missing: the search goes to the API as before"""
        self.repo.get_catalog.return_value = {"en": NOW}
        self.repo.get_searched_at.return_value = None
        self.repo.has_complete_search_contained.return_value = False
        self.client.search.return_value = CardList()

        self.sut.search(CardGame.POKEMON, "pikachu")

        self.assertEqual(self.client.search.call_count, 2)
        self.assertEqual(self.repo.save_search.call_count, 2)

    def test_no_catalog_is_the_search_of_always(self, unused_now):
        """Nothing synchronized yet: the API, the term remembered"""
        self.repo.get_catalog.return_value = {}
        self.repo.get_searched_at.return_value = None
        self.repo.has_complete_search_contained.return_value = False
        self.client.search.return_value = CardList([self.pikachu_en], complete=True)

        result = self.sut.search(CardGame.POKEMON, "pikachu")

        self.assertEqual(result, [self.pikachu_en])
        self.assertEqual(self.client.search.call_count, 2)
        self.assertEqual(self.repo.save_search.call_count, 2)

    def test_a_catalog_older_than_30_days_still_answers_with_a_warning(self, unused_now):
        """It is the last truth there is; the log says the job is not running"""
        self.repo.get_catalog.return_value = {
            "pt": NOW - timedelta(days=31),
            "en": NOW - timedelta(days=1),
        }
        self.repo.list_by_name.return_value = []

        with self.assertLogs(SERVICE, "WARNING") as logs:
            self.sut.search(CardGame.POKEMON, "pikachu")

        self.assertIn("last synchronized", logs.output[0])
        self.client.search.assert_not_called()

    def test_a_catalog_of_30_days_exactly_does_not_warn(self, unused_now):
        """The warning starts past 30 days"""
        self.repo.get_catalog.return_value = {"pt": NOW - timedelta(days=30), "en": NOW}
        self.repo.list_by_name.return_value = []

        with self.assertNoLogs(SERVICE, "WARNING"):
            self.sut.search(CardGame.POKEMON, "pikachu")

    def test_a_catalog_in_portuguese_only_is_not_a_catalog(self, unused_now):
        """English missing, as well as Portuguese missing"""
        self.repo.get_catalog.return_value = {"pt": NOW}
        self.repo.get_searched_at.return_value = None
        self.repo.has_complete_search_contained.return_value = False
        self.client.search.return_value = CardList()

        self.sut.search(CardGame.POKEMON, "pikachu")

        self.assertEqual(self.client.search.call_count, 2)
        self.repo.get_catalog.assert_called_with(CardGame.POKEMON)

    def test_a_game_with_no_catalog_yet_goes_to_the_api(self, unused_now):
        """The catalog table says nothing for Magic: the API, the term remembered"""
        repo = MagicMock()
        repo.get_catalog.return_value = {}
        repo.get_searched_at.return_value = None
        repo.has_complete_search_contained.return_value = False
        client = MagicMock()
        client.search.return_value = CardList()
        sut = CardsService(repo=repo, clients={CardGame.MAGIC: client})

        sut.search(CardGame.MAGIC, "lightning")

        self.assertEqual(client.search.call_count, 2)
        repo.get_catalog.assert_called_once_with(CardGame.MAGIC)

    def test_every_game_reads_the_catalog_before_anything_else(self, unused_now):
        """BP-74: the catalog is not only Pokémon's"""
        for game in CardGame:
            with self.subTest(game=game):
                repo = MagicMock()
                repo.get_catalog.return_value = {}
                repo.get_searched_at.return_value = NOW
                repo.list_by_name.return_value = []
                sut = CardsService(repo=repo, clients={game: MagicMock()})

                sut.search(game, "elsa")

                repo.get_catalog.assert_called_once_with(game)

    def test_the_import_of_pokemon_does_not_call_the_api_for_names(self, unused_now):
        """import_list goes through search(), so a name is found in the database"""
        self.repo.list_by_name.side_effect = lambda game, term, lang, limit, one_per_name: {
            "pt": [self.pikachu_pt],
            "en": [],
        }[lang]
        self.repo.list_named.side_effect = lambda game, name, lang: {
            "pt": [self.pikachu_pt],
            "en": [],
        }[lang]

        result = self.sut.import_list(CardGame.POKEMON, "4 Pikachu")

        self.assertEqual([(card.api_id, card.qty) for card in result.cards], [("base1-58", 4)])
        self.client.search.assert_not_called()


class TestImportOfAnAmbiguousName(TestCase):
    """An import takes, among the prints of a name: one with a picture, then the newest
    edition (an undated one last), then the first of the search"""

    def _imported(self, *prints, name="Pikachu") -> str:
        """The api_id the import of one line takes, the search answering these prints."""
        sut = CardsService(repo=MagicMock(), clients={})

        with patch.object(sut, "search", return_value=list(prints)):
            result = sut.import_list(CardGame.POKEMON, f"1 {name}")

        self.assertEqual(result.not_found, [])

        return result.cards[0].api_id

    @staticmethod
    def _print(
        api_id: str, *, picture: bool = True, day=None, mark=None, name: str = "Pikachu"
    ):
        """A print of a name, with or without picture, with a day and a mark or none."""
        card = _game_card(CardGame.POKEMON, api_id, name)

        return card.model_copy(
            update={
                "image_url": card.image_url if picture else "",
                "released_on": day,
                "regulation_mark": mark,
            }
        )

    def test_the_newest_regulation_mark_wins_over_the_newest_day(self):
        """H of 2023 against G of 2026: the mark is what plays in the Standard in force"""
        self.assertEqual(
            self._imported(
                self._print("g-new", mark="G", day=date(2026, 9, 16)),
                self._print("h-old", mark="H", day=date(2023, 1, 1)),
            ),
            "h-old",
        )

    def test_a_card_with_no_mark_comes_after_any_mark(self):
        """The 30th Celebration has none: even the oldest mark is before it"""
        for order in ((0, 1), (1, 0)):
            prints = [
                self._print("none", day=date(2026, 9, 16)),
                self._print("mark-d", mark="D", day=date(2010, 1, 1)),
            ]

            with self.subTest(order=order):
                self.assertEqual(self._imported(*(prints[i] for i in order)), "mark-d")

    def test_the_marks_go_by_the_order_of_the_letters(self):
        """G, H, I and J: the J, whichever stands first; a lower case letter counts the same"""
        marks = ("H", "J", "G", "i")
        prints = [self._print(f"p-{mark}", mark=mark) for mark in marks]

        for shift in range(len(prints)):
            with self.subTest(shift=shift):
                self.assertEqual(self._imported(*(prints[shift:] + prints[:shift])), "p-J")

    def test_the_same_mark_goes_by_the_newest_day_then_by_the_search(self):
        """Within a mark, the day of the edition; then the first of the search"""
        self.assertEqual(
            self._imported(
                self._print("old", mark="H", day=date(2023, 1, 1)),
                self._print("new", mark="H", day=date(2024, 1, 1)),
            ),
            "new",
        )
        self.assertEqual(
            self._imported(
                self._print("first", mark="H", day=date(2024, 1, 1)),
                self._print("second", mark="H", day=date(2024, 1, 1)),
            ),
            "first",
        )

    def test_the_newest_mark_wins_even_with_no_picture(self):
        """J with no picture against G with one: the J (the screen shows its name)"""
        for order in ((0, 1), (1, 0)):
            prints = [
                self._print("blank-j", picture=False, mark="J"),
                self._print("picture-g", mark="G"),
            ]

            with self.subTest(order=order):
                self.assertEqual(self._imported(*(prints[i] for i in order)), "blank-j")

    def test_with_the_same_mark_the_one_with_a_picture_wins_over_a_newer_one_without(self):
        """H of 2023 with a picture against H of 2025 without"""
        self.assertEqual(
            self._imported(
                self._print("blank-new", picture=False, mark="H", day=date(2025, 1, 1)),
                self._print("picture-old", mark="H", day=date(2023, 1, 1)),
            ),
            "picture-old",
        )

    def test_with_the_same_mark_and_picture_the_newest_edition_wins(self):
        """And with the same mark, the same year and different months, the newest month"""
        self.assertEqual(
            self._imported(
                self._print("old", mark="H", day=date(2023, 1, 1)),
                self._print("new", mark="H", day=date(2024, 6, 1)),
            ),
            "new",
        )
        for order in ((0, 1), (1, 0)):
            prints = [
                self._print("jan", mark="H", day=date(2024, 1, 5)),
                self._print("nov", mark="H", day=date(2024, 11, 8)),
            ]

            with self.subTest(order=order):
                self.assertEqual(self._imported(*(prints[i] for i in order)), "nov")

    def test_a_mark_that_is_not_a_letter_is_no_mark_and_raises_nothing(self):
        """"None", a sharp s, a digit, a symbol: all as a card with none, behind any letter"""
        for junk in ("None", "ß", "12", "★", "ABCDEFG", ""):
            with self.subTest(mark=junk):
                self.assertEqual(
                    self._imported(
                        self._print("junk", mark=junk, day=date(2026, 1, 1)),
                        self._print("letter-d", mark="D", day=date(2010, 1, 1)),
                    ),
                    "letter-d",
                )
                self.assertEqual(
                    self._imported(
                        self._print("junk", mark=junk), self._print("none-later")
                    ),
                    "junk",
                )

    def test_a_lower_case_mark_counts_as_its_capital(self):
        """TCGdex has a `j`: it is the J, and beats the I"""
        self.assertEqual(
            self._imported(self._print("i", mark="I"), self._print("j", mark="j")), "j"
        )

    def test_the_print_with_a_picture_wins_over_the_one_without(self):
        """[no picture, picture]: the second, however the days fall"""
        self.assertEqual(
            self._imported(
                self._print("a", picture=False, day=date(2024, 1, 1)),
                self._print("b", day=date(1999, 1, 9)),
            ),
            "b",
        )

    def test_among_the_ones_with_a_picture_the_newest_wins(self):
        """1999, 2014 and 2024: the 2024 one, wherever it stands"""
        for order in ((0, 1, 2), (2, 1, 0), (1, 2, 0)):
            prints = [
                self._print("old", day=date(1999, 1, 9)),
                self._print("mid", day=date(2014, 5, 23)),
                self._print("new", day=date(2024, 11, 8)),
            ]

            with self.subTest(order=order):
                self.assertEqual(self._imported(*(prints[i] for i in order)), "new")

    def test_a_print_with_no_day_goes_last(self):
        """Dated before undated, even the oldest dated one"""
        self.assertEqual(
            self._imported(
                self._print("none"), self._print("old", day=date(1999, 1, 9)),
            ),
            "old",
        )

    def test_with_no_picture_at_all_the_newest_wins(self):
        """None has one: the newest edition, undated last"""
        self.assertEqual(
            self._imported(
                self._print("none", picture=False),
                self._print("old", picture=False, day=date(2014, 5, 23)),
                self._print("new", picture=False, day=date(2024, 11, 8)),
            ),
            "new",
        )

    def test_a_tie_keeps_the_order_of_the_search(self):
        """The same day, or no day at all, with a picture or none: the first"""
        for picture in (True, False):
            with self.subTest(picture=picture):
                self.assertEqual(
                    self._imported(
                        self._print("first", picture=picture, day=date(2020, 1, 1)),
                        self._print("second", picture=picture, day=date(2020, 1, 1)),
                    ),
                    "first",
                )
                self.assertEqual(
                    self._imported(
                        self._print("first", picture=picture),
                        self._print("second", picture=picture),
                    ),
                    "first",
                )

    def test_only_the_cards_named_exactly_are_weighed(self):
        """A newer card of another name never takes the place of the one named"""
        self.assertEqual(
            self._imported(
                self._print("other", day=date(2025, 1, 1), name="Pikachu V"),
                self._print("exact", day=date(2000, 1, 1)),
            ),
            "exact",
        )

    def test_a_name_with_no_card_is_not_found(self):
        """Nothing named exactly: the line goes to notFound"""
        sut = CardsService(repo=MagicMock(), clients={})

        with patch.object(sut, "search", return_value=[self._print("v", name="Pikachu V")]):
            result = sut.import_list(CardGame.POKEMON, "1 Pikachu")

        self.assertEqual([line.name for line in result.not_found], ["Pikachu"])


class TestImportOfANameReadsEveryPrint(TestCase):
    """With the catalog complete, the import chooses among every print of the name that the
    database has, however few the search showed: the search cuts at 60 (Pikachu), shows one line a
    name in some games (Lorcana) and orders by id, so the newest print can be past the cut or hidden
    behind a line"""

    @staticmethod
    def _card(api_id: str, mark=None, name: str = "Pikachu"):
        """A print of the name with a picture."""
        return _game_card(CardGame.POKEMON, api_id, name).model_copy(
            update={"regulation_mark": mark}
        )

    def _imported(self, searched: list, stored: dict, catalog=True) -> str:
        """The id taken, the search answering `searched` and the database `stored` by language.
        `catalog` is True for both languages synced, False for none, or the card_catalog rows
        themselves."""
        repo = MagicMock()
        repo.get_catalog.return_value = (
            catalog
            if isinstance(catalog, dict)
            else {"pt": datetime_utils.now(), "en": datetime_utils.now()} if catalog else {}
        )
        repo.list_named.side_effect = lambda game, name, lang: stored.get(lang, [])
        sut = CardsService(repo=repo, clients={})

        with patch.object(sut, "search", return_value=searched):
            result = sut.import_list(CardGame.POKEMON, "1 Pikachu")

        self.repo = repo

        return result.cards[0].api_id

    def test_a_full_search_is_read_again_and_the_newest_mark_wins(self):
        """60 old prints in the search; the print with the newest mark is past the cut"""
        searched = [self._card(f"a-{i:02}", "E") for i in range(60)]
        # A print of another name, newer than all, is not the card named.
        everything = [*searched, self._card("z-new", "J"), self._card("v-new", "K", "Pikachu V")]

        taken = self._imported(searched, {"en": everything})

        self.assertEqual(taken, "z-new")
        self.assertEqual(
            [c.args[1:] for c in self.repo.list_named.call_args_list],
            [("Pikachu", "pt"), ("Pikachu", "en")],
        )

    def test_a_search_that_is_not_full_is_read_again_too(self):
        """5 cards in the search is no proof that they are every print: a game that shows one line
        a name (Lorcana) shows 5 for 20 prints. Whenever the catalog is complete the prints are
        read; the condition of 60 results is gone"""
        searched = [self._card(f"a-{i:02}", "E") for i in range(5)]

        taken = self._imported(searched, {"en": [*searched, self._card("z-new", "J")]})

        self.assertEqual(taken, "z-new")
        self.repo.list_named.assert_called()

    def test_the_search_does_not_run_where_the_catalog_has_every_language_of_the_game(self):
        """Pokémon with both languages in the catalog: the prints come from the database and the
        search would be a query thrown away"""
        for game, line in ((CardGame.POKEMON, "1 Pikachu"), (CardGame.LORCANA, "1 Elsa"),
                           (CardGame.YUGIOH, "1 Dark Hole")):
            with self.subTest(game=game):
                repo = MagicMock()
                repo.get_catalog.return_value = {
                    "pt": datetime_utils.now(),
                    "en": datetime_utils.now(),
                }
                repo.list_named.return_value = []
                sut = CardsService(repo=repo, clients={})

                with patch.object(sut, "search", return_value=[]) as search:
                    sut.import_list(game, line)

                search.assert_not_called()
                repo.list_named.assert_called()

    def _magic_import(self, stored: dict):
        """An import of 'Forest' in Magic with the English catalog complete. `stored` is what the
        database holds by language, and by (language, True) what it holds once the search has run.
        Returns the calls in order, the search, the repository and the result."""
        order = MagicMock()
        repo = MagicMock()
        repo.get_catalog.return_value = {"en": datetime_utils.now()}
        sut = CardsService(repo=repo, clients={})
        searched = []

        def search(*unused_args):
            searched.append(True)

            return []

        # The Portuguese print appears in the database only after the search stored it.
        repo.list_named.side_effect = lambda game, name, lang: stored.get(
            (lang, bool(searched)), stored.get(lang, [])
        )
        order.attach_mock(repo.list_named, "list_named")

        with patch.object(sut, "search", side_effect=search) as mock_search:
            order.attach_mock(mock_search, "search")
            result = sut.import_list(CardGame.MAGIC, "1 Forest")

        return order, mock_search, repo, result

    def test_magic_reads_the_database_first_and_does_not_ask_the_api_for_a_name_it_has(self):
        """The English name is in the catalog: the prints come from the database, both languages,
        and the search (which would ask the Portuguese API) never runs"""
        order, search, repo, result = self._magic_import({"en": [self._card("f1", name="Forest")]})

        self.assertEqual([name for name, *_ in order.mock_calls], ["list_named", "list_named"])
        search.assert_not_called()
        self.assertEqual([c.args[2] for c in repo.list_named.call_args_list], ["pt", "en"])
        self.assertEqual([c.api_id for c in result.cards], ["f1"])

    def test_magic_asks_the_api_when_the_database_does_not_have_the_name_and_reads_again(self):
        """The Portuguese of Magic is not in the catalog: with nothing found the search stores
        what the API says of the name, and only then the database is read again, both languages;
        what that reading finds is the card"""
        stored_by_search = self._card("pt-1", name="Floresta").model_copy(
            update={"lang": "pt", "name_en": "Forest"}
        )
        order, search, repo, result = self._magic_import({("pt", True): [stored_by_search]})

        self.assertEqual(
            [name for name, *_ in order.mock_calls],
            ["list_named", "list_named", "search", "list_named", "list_named"],
        )
        search.assert_called_once_with(CardGame.MAGIC, "Forest")
        self.assertEqual(
            [c.args[2] for c in repo.list_named.call_args_list], ["pt", "en", "pt", "en"]
        )
        self.assertEqual([c.api_id for c in result.cards], ["pt-1"])

    def test_magic_with_nothing_anywhere_asks_the_api_once_and_does_not_find_the_name(self):
        """Neither the database nor the API has it"""
        _, search, _, result = self._magic_import({})

        search.assert_called_once_with(CardGame.MAGIC, "Forest")
        self.assertEqual([line.name for line in result.not_found], ["Forest"])

    def test_without_the_catalog_only_the_search_runs(self):
        """The prints are those the search shows: nothing is read from the database"""
        repo = MagicMock()
        repo.get_catalog.return_value = {}
        sut = CardsService(repo=repo, clients={})

        with patch.object(sut, "search", return_value=[]) as search:
            sut.import_list(CardGame.POKEMON, "1 Pikachu")

        search.assert_called_once_with(CardGame.POKEMON, "Pikachu")
        repo.list_named.assert_not_called()

    def test_the_portuguese_row_is_the_one_kept_for_a_card_in_both_languages(self):
        """Pt first, like the search: the same card in both languages is the Portuguese one"""
        searched = [self._card(f"a-{i:02}", "E") for i in range(60)]
        portuguese = self._card("z-new", "J").model_copy(
            update={"lang": "pt", "name": "Pikachu BR", "name_en": "Pikachu"}
        )

        sut_repo = MagicMock()
        sut_repo.get_catalog.return_value = {"pt": datetime_utils.now(), "en": datetime_utils.now()}
        sut_repo.list_named.side_effect = lambda game, name, lang: (
            [portuguese] if lang == "pt" else [self._card("z-new", "J")]
        )
        sut = CardsService(repo=sut_repo, clients={})

        with patch.object(sut, "search", return_value=searched):
            result = sut.import_list(CardGame.POKEMON, "1 Pikachu")

        self.assertEqual(
            (result.cards[0].api_id, result.cards[0].name), ("z-new", "Pikachu BR")
        )

    def test_the_reading_is_by_exact_name_and_not_by_the_search_of_the_term(self):
        """`list_named` and never `list_by_name` (which would read every row that contains the term
        and, with `one_per_name`, would hide the prints)"""
        searched = [self._card("a-00", "E")]

        self._imported(searched, {"en": [self._card("z", "J")]})

        self.repo.list_by_name.assert_not_called()

    def test_a_pokemon_without_the_catalog_makes_no_extra_query(self):
        """No card_catalog: only the catalog is read, never the cards"""
        searched = [self._card(f"a-{i:02}", "E") for i in range(60)]

        taken = self._imported(searched, {"en": [self._card("z", "J")]}, catalog=False)

        self.assertEqual(taken, "a-00")
        self.repo.list_named.assert_not_called()
        self.repo.get_catalog.assert_called_once()

    def test_a_catalog_with_only_one_language_is_not_complete_so_nothing_is_read_again(self):
        """Pokémon is searched in Portuguese and English: an English row alone is no catalog"""
        searched = [self._card(f"a-{i:02}", "E") for i in range(60)]

        taken = self._imported(
            searched, {"en": [self._card("z", "J")]}, catalog={"en": datetime_utils.now()}
        )

        self.assertEqual(taken, "a-00")
        self.repo.list_named.assert_not_called()

    def test_a_game_with_no_catalog_is_not_read_again(self):
        """No card_catalog row for Magic: it keeps what the search answered"""
        repo = MagicMock()
        repo.get_catalog.return_value = {}
        sut = CardsService(repo=repo, clients={})
        searched = [
            _game_card(CardGame.MAGIC, f"m-{i:02}", "Forest") for i in range(60)
        ]

        with patch.object(sut, "search", return_value=searched):
            sut.import_list(CardGame.MAGIC, "1 Forest")

        repo.list_named.assert_not_called()


@patch(f"{SERVICE}.datetime_utils.now", return_value=NOW)
class TestPagesOfTheSearch(TestCase):
    """"Show more": the pages 0, 60 and 120 are slices of one list"""

    @staticmethod
    def _cards(game: CardGame, count: int, lang: str = "en", prefix: str = "x") -> list:
        """`count` cards whose names rank in the order of the number."""
        return [
            _game_card(game, f"{prefix}-{i:03}", f"Pika {i:03}", lang) for i in range(count)
        ]

    def test_the_catalog_pages_together_are_the_whole_list_with_no_card_twice(self, unused_now):
        """Portuguese 100 and English 100 (40 of them twins of the Portuguese): 160 cards;
        each page asks each language for offset + 60 and the slice is cut after the join"""
        portuguese = [
            card.model_copy(update={"name": f"Pika PT {i:03}", "name_en": card.name})
            for i, card in enumerate(self._cards(CardGame.POKEMON, 100, "pt", "p"))
        ]
        twins = [
            card.model_copy(update={"api_id": portuguese[i].api_id})
            for i, card in enumerate(self._cards(CardGame.POKEMON, 40))
        ]
        english = [*twins, *self._cards(CardGame.POKEMON, 100, "en", "e")[40:]]
        repo = MagicMock()
        repo.get_catalog.return_value = {"pt": NOW, "en": NOW}
        everything = {"pt": portuguese, "en": english}
        repo.list_by_name.side_effect = lambda game, term, lang, limit=None, one_per_name=False: (
            sorted(everything[lang], key=lambda card: card.rank("pika"))[:limit]
        )
        sut = CardsService(repo=repo, clients={})

        pages = [
            sut.search(CardGame.POKEMON, "pika", offset=offset) for offset in (0, 60, 120, 180)
        ]

        self.assertEqual([len(page) for page in pages], [60, 60, 40, 0])
        ids = [card.api_id for page in pages for card in page]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(ids), 160)
        self.assertEqual(
            [call.kwargs["limit"] for call in repo.list_by_name.call_args_list[:2]], [60, 60]
        )
        self.assertEqual(
            [call.kwargs["limit"] for call in repo.list_by_name.call_args_list[2:4]], [120, 120]
        )
        # The page 0 is what the search of always answered.
        self.assertEqual(pages[0], sut.search(CardGame.POKEMON, "pika"))
        # A card in both languages is the Portuguese one, wherever its page is.
        twin_ids = {card.api_id for card in twins}
        self.assertEqual(
            {card.lang for page in pages for card in page if card.api_id in twin_ids}, {"pt"}
        )

    def test_the_pages_of_a_game_by_api_ask_the_api_once(self, unused_now):
        """Lorcana: the page 0 calls Lorcast and stores 150 cards; the pages 60 and 120
        answer from the database, so together they are the 150, once each"""
        store = samples._MemoryCards()  # pylint: disable=protected-access
        client = _client(CardList(self._cards(CardGame.LORCANA, 150), complete=True))
        sut = CardsService(repo=store, clients={CardGame.LORCANA: client})

        pages = [sut.search(CardGame.LORCANA, "pika", offset=offset) for offset in (0, 60, 120)]

        self.assertEqual(client.search.call_count, 1)
        self.assertEqual([len(page) for page in pages], [60, 60, 30])
        ids = [card.api_id for page in pages for card in page]
        self.assertEqual(len(set(ids)), 150)
        self.assertEqual(ids, sorted(ids))

    def test_a_next_page_never_calls_the_api_even_for_a_term_never_searched(self, unused_now):
        """Nothing stored: an empty page, not a call to the API"""
        client = _client()
        sut = CardsService(repo=samples._MemoryCards(), clients={CardGame.LORCANA: client})  # pylint: disable=protected-access

        self.assertEqual(sut.search(CardGame.LORCANA, "pika", offset=60), [])
        client.search.assert_not_called()

    def test_a_page_past_the_end_is_empty_and_not_an_outage(self, unused_now):
        """The failure of an API only counts when nothing was found at the first page"""
        store = samples._MemoryCards()  # pylint: disable=protected-access
        client = _client(CardList(self._cards(CardGame.LORCANA, 10), complete=True))
        sut = CardsService(repo=store, clients={CardGame.LORCANA: client})
        sut.search(CardGame.LORCANA, "pika")

        self.assertEqual(sut.search(CardGame.LORCANA, "pika", offset=60), [])
