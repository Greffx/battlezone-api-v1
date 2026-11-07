"""
@module: test_cards_service_catalogs

BP-74: the search of every game answers from the catalog in the database once it is complete
in every language the game has one in, and a language outside the catalog (Magic in
Portuguese) still goes to the API, joined with the catalog's.
"""

from datetime import timedelta
from unittest import TestCase
from unittest.mock import MagicMock, call, patch

import requests

from application.domain.enums.card_game import CardGame
from application.domain.models.card import fold
from application.services.card_catalog_service import CATALOG_LANGUAGES
from application.services.cards_service import (
    CATALOG_GAMES,
    LANGUAGES,
    SEARCH_LIMIT,
    CardsService,
)
from infrastructure.clients.card_results import CardList
from utils.exceptions.common_exceptions import BadGatewayException

from tests.unit.services import test_cards_service as samples

NOW = samples.NOW
SERVICE = "application.services.cards_service"


def _card(game: CardGame, api_id: str, name: str, lang: str = "en", **fields):
    """A card of any game."""
    return samples._card(api_id, name, lang).model_copy(  # pylint: disable=protected-access
        update={"game": game, **fields}
    )


class _Memory(samples._MemoryCards):  # pylint: disable=protected-access
    """The card cache in memory with a `card_catalog` table, and a record of the limits asked."""

    def __init__(self, catalog=None):
        super().__init__()
        self.catalog = catalog or {}
        self.limits = []

    def get_catalog(self, game):
        """The languages of the game that were synchronized, and when."""
        return self.catalog.get(game, {})

    def list_by_name(self, game, term, lang, *, limit=None):
        """The match of the language, remembering the limit it was asked."""
        self.limits.append((lang, limit))
        found = super().list_by_name(game, term, lang)

        # The query orders by the rank of the card before it cuts.
        return sorted(found, key=lambda card: card.rank(fold(term)))[:limit]

    def put(self, *cards):
        """Store cards the way a catalog or a search does."""
        for card in cards:
            self.cards[(card.game, card.api_id, card.lang)] = card


def _full_catalog(game: CardGame, age: timedelta = timedelta(days=1)) -> dict:
    """The card_catalog rows of a game complete in every language of its catalog."""
    return {game: {lang: NOW - age for lang in CATALOG_LANGUAGES[game]}}


@patch(f"{SERVICE}.datetime_utils.now", return_value=NOW)
class TestEveryGameFromTheCatalog(TestCase):
    """item 4: with the catalog complete the search is local, in the seven games"""

    def test_all_the_games_have_a_catalog(self, unused_now):
        """CATALOG_GAMES is the enum"""
        self.assertEqual(CATALOG_GAMES, set(CardGame))

    def test_each_game_is_answered_by_the_database_alone(self, unused_now):
        """No API, no card_search read or written, no search by a shorter term: the cards
        of the catalog, the ones starting with the term first, in the languages of the game"""
        for game in CardGame:
            with self.subTest(game=game):
                memory = _Memory(_full_catalog(game))
                memory.put(
                    _card(game, "2", "Big Elsa"),
                    _card(game, "1", "Elsa"),
                    _card(game, "3", "Anna"),
                )
                client = MagicMock()
                # Magic in Portuguese is outside the catalog: its term was searched lately.
                memory.get_searched_at = MagicMock(return_value=NOW)
                memory.save_search = MagicMock()
                sut = CardsService(repo=memory, clients={game: client})

                found = sut.search(game, "  ELSA ")

                self.assertEqual([card.api_id for card in found], ["1", "2"])
                client.search.assert_not_called()
                memory.save_search.assert_not_called()

                if game == CardGame.MAGIC:
                    memory.get_searched_at.assert_called_once_with(game, "elsa", "pt")
                else:
                    memory.get_searched_at.assert_not_called()

    def test_the_languages_asked_of_the_database_are_cut_at_the_page(self, unused_now):
        """The first offset + 60 of each catalog language are all a page can reach"""
        for game in CardGame:
            for offset in (0, 60):
                with self.subTest(game=game, offset=offset):
                    memory = _Memory(_full_catalog(game))
                    memory.get_searched_at = MagicMock(return_value=NOW)
                    sut = CardsService(repo=memory, clients={game: MagicMock()})

                    sut.search(game, "elsa", offset)

                    langs = LANGUAGES.get(game, ("en",))
                    self.assertEqual(
                        memory.limits,
                        [
                            (lang, offset + SEARCH_LIMIT if lang in CATALOG_LANGUAGES[game] else None)
                            for lang in langs
                        ],
                    )

    def test_a_catalog_missing_a_language_is_no_catalog(self, unused_now):
        """Yu-Gi-Oh! with English only: the API answers, as before BP-74"""
        memory = _Memory({CardGame.YUGIOH: {"en": NOW}})
        client = MagicMock()
        client.search.return_value = CardList()
        sut = CardsService(repo=memory, clients={CardGame.YUGIOH: client})

        sut.search(CardGame.YUGIOH, "mago")

        self.assertEqual(client.search.call_count, 2)
        self.assertEqual(sorted(term for (_, term, _) in memory.searched), ["mago", "mago"])

    def test_no_catalog_is_the_search_of_always_in_each_game(self, unused_now):
        """Before the first load every game asks its API for a new term"""
        for game in CardGame:
            with self.subTest(game=game):
                memory = _Memory()
                client = MagicMock()
                client.search.return_value = CardList()
                sut = CardsService(repo=memory, clients={game: client})

                sut.search(game, "elsa")

                self.assertEqual(client.search.call_count, len(LANGUAGES.get(game, ("en",))))

    def test_a_catalog_of_40_days_still_answers_and_warns(self, unused_now):
        """The job is not running, and the last truth is better than none"""
        for game in CardGame:
            with self.subTest(game=game):
                memory = _Memory(_full_catalog(game, timedelta(days=40)))
                memory.get_searched_at = MagicMock(return_value=NOW)
                sut = CardsService(repo=memory, clients={game: MagicMock()})

                with self.assertLogs(SERVICE, "WARNING") as logs:
                    sut.search(game, "elsa")

                self.assertIn(f"The {game} catalog was last synchronized", logs.output[0])

    def test_the_catalog_a_game_does_not_have_does_not_help_another(self, unused_now):
        """Magic complete says nothing of Lorcana"""
        memory = _Memory(_full_catalog(CardGame.MAGIC))
        client = MagicMock()
        client.search.return_value = CardList()
        sut = CardsService(repo=memory, clients={CardGame.LORCANA: client})

        sut.search(CardGame.LORCANA, "elsa")

        client.search.assert_called_once_with("elsa")

    def test_the_answer_is_cut_at_60_and_the_next_page_goes_on_where_it_stopped(self, unused_now):
        """Mostrar mais over the catalog: pages 0, 60 and 120 are the list, with no card
        twice"""
        game = CardGame.ONE_PIECE
        memory = _Memory(_full_catalog(game))
        memory.put(*(_card(game, f"OP{i:03}", f"Luffy {i:03}") for i in range(130)))
        sut = CardsService(repo=memory, clients={game: MagicMock()})

        pages = [sut.search(game, "luffy", offset) for offset in (0, 60, 120)]

        self.assertEqual([len(page) for page in pages], [60, 60, 10])
        self.assertEqual(
            [card.api_id for page in pages for card in page],
            [f"OP{i:03}" for i in range(130)],
        )

    def test_the_import_of_any_game_does_not_call_the_api_for_names(self, unused_now):
        """import_list goes through search(), so a name is found in the database"""
        for game in CardGame:
            if game == CardGame.ONE_PIECE:
                continue

            with self.subTest(game=game):
                memory = _Memory(_full_catalog(game))
                memory.get_searched_at = MagicMock(return_value=NOW)
                memory.put(_card(game, "9", "Elsa", "pt" if game in LANGUAGES else "en"))
                client = MagicMock()
                sut = CardsService(repo=memory, clients={game: client})

                result = sut.import_list(game, "3 Elsa")

                self.assertEqual([(c.api_id, c.qty) for c in result.cards], [("9", 3)])
                client.search.assert_not_called()

    def test_a_name_with_more_than_60_prints_is_read_again_without_the_cut(self, unused_now):
        """The import of a game with a catalog sees every print of a name, not the 60 of
        the search"""
        game = CardGame.LORCANA
        memory = _Memory(_full_catalog(game))
        memory.put(*(_card(game, f"{i:03}", "Elsa") for i in range(70)))
        memory.put(_card(game, "999", "Elsa", image_url=""))
        sut = CardsService(repo=memory, clients={game: MagicMock()})

        sut.import_list(game, "1 Elsa")

        # The search asked for 60 and the second reading asked for none.
        self.assertIn(("en", 60), memory.limits)
        self.assertIn(("en", None), memory.limits)


@patch(f"{SERVICE}.datetime_utils.now", return_value=NOW)
class TestMagicInPortuguese(TestCase):
    """item 3: the catalog of Magic is English; Portuguese stays with the API and its cache"""

    def setUp(self):
        self.memory = _Memory(_full_catalog(CardGame.MAGIC))
        self.client = MagicMock()
        self.sut = CardsService(repo=self.memory, clients={CardGame.MAGIC: self.client})
        self.bolt_en = _card(CardGame.MAGIC, "oracle-bolt", "Lightning Bolt")
        self.bolt_pt = _card(
            CardGame.MAGIC, "print-bolt", "Raio Relâmpago", "pt", name_en="Lightning Bolt"
        )
        self.memory.put(self.bolt_en, _card(CardGame.MAGIC, "oracle-helix", "Lightning Helix"))

    def test_portuguese_goes_to_the_api_and_english_stays_local(self, unused_now):
        """One call, in Portuguese, remembered as its own term; the English comes from the
        catalog with no call"""
        self.client.search.return_value = CardList([self.bolt_pt], complete=True)

        found = self.sut.search(CardGame.MAGIC, "lightning")

        self.client.search.assert_called_once_with("lightning", lang="pt")
        self.assertEqual(list(self.memory.searched), [(CardGame.MAGIC, "lightning", "pt")])
        # The Portuguese card is the one kept for the card in both, by the English name.
        self.assertEqual(
            [card.api_id for card in found], ["print-bolt", "oracle-helix"]
        )
        self.assertEqual(found[0].name, "Raio Relâmpago")

    def test_the_portuguese_term_is_cached_for_30_days(self, unused_now):
        """The second search of the term calls nothing"""
        self.client.search.return_value = CardList([self.bolt_pt], complete=True)
        self.sut.search(CardGame.MAGIC, "lightning")
        self.client.search.reset_mock()

        again = self.sut.search(CardGame.MAGIC, "Lightning")

        self.client.search.assert_not_called()
        self.assertEqual([card.api_id for card in again], ["print-bolt", "oracle-helix"])

    def test_a_longer_portuguese_term_is_held_by_the_shorter_one_searched_in_full(
        self, unused_now
    ):
        """The reuse of BP-61 still works for the language that is not in the catalog"""
        self.client.search.return_value = CardList([self.bolt_pt], complete=True)
        self.sut.search(CardGame.MAGIC, "light")
        self.client.search.reset_mock()

        self.sut.search(CardGame.MAGIC, "lightning")

        self.client.search.assert_not_called()

    def test_the_next_page_never_calls_the_api(self, unused_now):
        """Offset above 0: the first page stored what it answered"""
        self.sut.search(CardGame.MAGIC, "lightning", 60)

        self.client.search.assert_not_called()

    def test_the_portuguese_list_is_not_cut_before_the_join(self, unused_now):
        """Only the English list of the catalog is cut at the page: Magic joins by English
        name, and a Portuguese printing is many rows of one card"""
        self.client.search.return_value = CardList([self.bolt_pt], complete=True)
        self.sut.search(CardGame.MAGIC, "lightning")
        self.memory.limits.clear()

        self.sut.search(CardGame.MAGIC, "lightning")

        self.assertEqual(self.memory.limits, [("pt", None), ("en", 60)])

    def test_the_api_down_in_portuguese_still_answers_what_the_catalog_has(self, unused_now):
        """English found something: that is the answer"""
        self.client.search.side_effect = requests.ConnectionError("down")

        with self.assertLogs(SERVICE, "ERROR"):
            found = self.sut.search(CardGame.MAGIC, "lightning")

        self.assertEqual([card.api_id for card in found], ["oracle-bolt", "oracle-helix"])

    def test_the_api_down_and_nothing_found_in_english_is_a_502_and_not_no_card(
        self, unused_now
    ):
        """The card may be in the language that failed"""
        self.client.search.side_effect = requests.ConnectionError("down")

        with self.assertLogs(SERVICE, "ERROR"), self.assertRaises(BadGatewayException):
            self.sut.search(CardGame.MAGIC, "nothing like it")

    def test_the_import_finds_a_card_by_its_portuguese_name_in_the_cache_and_by_the_english_one(
        self, unused_now
    ):
        """'Lightning Bolt' is found in the catalog; the Portuguese API is asked once"""
        self.client.search.return_value = CardList([self.bolt_pt], complete=True)

        result = self.sut.import_list(CardGame.MAGIC, "4 Lightning Bolt")

        self.assertEqual([(c.name, c.qty) for c in result.cards], [("Raio Relâmpago", 4)])
        self.assertEqual(self.client.search.call_args_list, [call("lightning bolt", lang="pt")])
