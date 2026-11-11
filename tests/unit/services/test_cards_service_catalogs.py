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
    LANGUAGES,
    ONE_PER_NAME,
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
        self.one_per_name = []

    def get_catalog(self, game):
        """The languages of the game that were synchronized, and when."""
        return self.catalog.get(game, {})

    def list_by_name(self, game, term, lang, *, limit=None, one_per_name=False):
        """The match of the language, remembering the limit it was asked, and with one card for
        each name before the cut when asked (the one with a picture, then the lowest id)."""
        self.limits.append((lang, limit))
        self.one_per_name.append((lang, one_per_name))
        found = super().list_by_name(game, term, lang, one_per_name=one_per_name)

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

    def test_one_line_a_name_is_for_magic_and_lorcana_only(self, unused_now):
        """The table of the games whose search shows one card for each name"""
        self.assertEqual(ONE_PER_NAME, {CardGame.MAGIC, CardGame.LORCANA})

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
                            (
                                lang,
                                offset + SEARCH_LIMIT if lang in CATALOG_LANGUAGES[game] else None,
                            )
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

    def test_the_search_shows_one_line_a_name_and_the_import_still_sees_every_print(
        self, unused_now
    ):
        """Lorcana: "Elsa - Snow Queen" is four prints (three with a picture, one without, in
        other sets). The search shows the name once, as the API did; the import reads the four and
        takes the one it always took: the oldest id among those with a picture"""
        game = CardGame.LORCANA
        memory = _Memory(_full_catalog(game))
        prints = [
            _card(game, "crd_c", "Elsa - Snow Queen", set_name="Second"),
            _card(game, "crd_a", "Elsa - Snow Queen", image_url=""),
            _card(game, "crd_b", "Elsa - Snow Queen", set_name="First"),
            _card(game, "crd_d", "Elsa - Snow Queen", set_name="Third"),
        ]
        memory.put(*prints, _card(game, "crd_x", "Elsa - Concerned Sister"))
        sut = CardsService(repo=memory, clients={game: MagicMock()})

        found = sut.search(game, "elsa")
        imported = sut.import_list(game, "2 Elsa - Snow Queen")

        names = [card.name for card in found]
        self.assertEqual(sorted(names), ["Elsa - Concerned Sister", "Elsa - Snow Queen"])
        self.assertEqual(len(names), len(set(names)))
        # The line kept is the one with a picture and the lowest id.
        self.assertEqual(
            [card.api_id for card in found if card.name == "Elsa - Snow Queen"], ["crd_b"]
        )
        self.assertEqual([(card.api_id, card.qty) for card in imported.cards], [("crd_b", 2)])
        self.assertTrue(all(one for lang, one in memory.one_per_name if lang == "en"))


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

    def test_the_first_search_of_a_term_answers_what_the_second_one_will(self, unused_now):
        """The API answered one Portuguese card, the database already held another one of the
        term (stored by a search of a shorter or other term): the first answer is the list of the
        database, and the same cards in the same order as the next call"""
        other = _card(
            CardGame.MAGIC, "print-helix", "Hélice Relâmpago", "pt", name_en="Lightning Helix"
        )
        self.memory.put(other)
        self.client.search.return_value = CardList([self.bolt_pt], complete=True)

        cold = self.sut.search(CardGame.MAGIC, "lightning")
        warm = self.sut.search(CardGame.MAGIC, "lightning")

        self.assertEqual(
            [card.api_id for card in cold], ["print-bolt", "print-helix"]
        )
        self.assertEqual(cold, warm)
        self.client.search.assert_called_once()

    def test_the_list_read_after_the_search_is_not_cut(self, unused_now):
        """61 Portuguese rows of the term in the database: the reread gives all 61 (the cut is
        made after the join, by the page), so the page 60 has the cards past the first 60"""
        self.memory.put(
            *(
                _card(
                    CardGame.MAGIC, f"pt{i:03}", f"Raio {i:03}", "pt", name_en=f"Lightning {i:03}"
                )
                for i in range(61)
            )
        )
        self.client.search.return_value = CardList([self.bolt_pt], complete=True)

        first = self.sut.search(CardGame.MAGIC, "lightning")
        second = self.sut.search(CardGame.MAGIC, "lightning", 60)

        self.assertEqual(self.memory.limits[0], ("pt", None))
        # 61 + the bolt (Portuguese, hiding the English one) + the helix (English) = 63 cards.
        self.assertEqual((len(first), len(second)), (60, 3))

    def test_the_list_read_after_the_search_keeps_one_line_a_name(self, unused_now):
        """The reread is the list the search shows: Magic keeps one card for each name in it"""
        self.client.search.return_value = CardList([self.bolt_pt], complete=True)

        self.sut.search(CardGame.MAGIC, "lightning")

        self.assertEqual(self.memory.one_per_name, [("pt", True), ("en", True)])

    def test_the_cold_pages_do_not_repeat_a_card_of_the_page_before(self, unused_now):
        """A page 0 of 60 made of the raw answer plus the catalog repeats cards of the database
        in the page 60: both pages come from the same list"""
        self.memory.put(
            *(_card(CardGame.MAGIC, f"e{i:03}", f"Lightning {i:03}") for i in range(61))
        )
        self.memory.put(
            _card(CardGame.MAGIC, "pt-5", "Raio 5", "pt", name_en="Lightning 005")
        )
        self.client.search.return_value = CardList(
            [self.bolt_pt, _card(CardGame.MAGIC, "pt-x", "Raio X", "pt", name_en="Lightning 000")],
            complete=True,
        )

        first = self.sut.search(CardGame.MAGIC, "lightning")
        second = self.sut.search(CardGame.MAGIC, "lightning", 60)
        warm = self.sut.search(CardGame.MAGIC, "lightning")

        self.assertEqual(first, warm)
        self.assertEqual(len(first), 60)
        self.assertEqual({card.api_id for card in first} & {card.api_id for card in second}, set())

    def test_a_game_with_no_catalog_answers_the_raw_api_list_as_ever(self, unused_now):
        """Without the catalog the first page is straight from the API: no extra read"""
        memory = _Memory()
        client = MagicMock()
        client.search.return_value = CardList([self.bolt_pt], complete=True)

        found = CardsService(repo=memory, clients={CardGame.MAGIC: client}).search(
            CardGame.MAGIC, "lightning"
        )

        self.assertEqual([card.api_id for card in found], ["print-bolt"])
        self.assertEqual(memory.limits, [])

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

    def test_the_import_of_an_english_name_of_the_catalog_never_asks_the_api(self, unused_now):
        """'Lightning Bolt' is in the English catalog: the database answers it with the English
        print, and the Portuguese API (1.6 s a name) is not asked"""
        result = self.sut.import_list(CardGame.MAGIC, "4 Lightning Bolt")

        self.assertEqual([(c.name, c.qty) for c in result.cards], [("Lightning Bolt", 4)])
        self.client.search.assert_not_called()

    def test_the_import_of_an_english_name_takes_the_portuguese_print_a_search_stored(
        self, unused_now
    ):
        """Once somebody searched the name the database holds the Portuguese print, which comes
        first as everywhere; still no call"""
        self.memory.put(self.bolt_pt)

        result = self.sut.import_list(CardGame.MAGIC, "4 Lightning Bolt")

        self.assertEqual([(c.name, c.qty) for c in result.cards], [("Raio Relâmpago", 4)])
        self.client.search.assert_not_called()

    def test_the_import_of_a_portuguese_name_asks_the_api_once_and_reads_what_it_stored(
        self, unused_now
    ):
        """The name is not in the catalog: the search asks the API, stores the Portuguese print,
        and the database is read again, which is where the card comes from"""
        self.client.search.return_value = CardList([self.bolt_pt], complete=True)

        result = self.sut.import_list(CardGame.MAGIC, "4 Raio Relâmpago")

        self.assertEqual([(c.name, c.qty) for c in result.cards], [("Raio Relâmpago", 4)])
        self.assertEqual(self.client.search.call_args_list, [call("raio relâmpago", lang="pt")])

    def test_the_import_of_a_name_nobody_has_asks_the_api_once_and_does_not_find_it(
        self, unused_now
    ):
        """No card in the catalog or in the API: one call, and the line is not found"""
        self.client.search.return_value = CardList([], complete=True)

        result = self.sut.import_list(CardGame.MAGIC, "4 Nothing Like It")

        self.assertEqual(result.cards, [])
        self.assertEqual([line.name for line in result.not_found], ["Nothing Like It"])
        self.client.search.assert_called_once_with("nothing like it", lang="pt")


@patch(f"{SERVICE}.datetime_utils.now", return_value=NOW)
class TestOnePerNameInEveryReadOfTheSearch(TestCase):
    """Item 1: Magic and Lorcana show one line a name, in the three places the search reads the
    database (the catalog, the next page of a game by API, and the old answer when the API fails);
    the other five games do not, and the import never does"""

    def _repo(self, catalog: dict) -> MagicMock:
        """A repository whose reads answer nothing and whose terms were searched lately."""
        repo = MagicMock()
        repo.get_catalog.side_effect = lambda game: catalog.get(game, {})
        repo.get_searched_at.return_value = NOW
        repo.list_by_name.return_value = []
        repo.list_named.return_value = []

        return repo

    def _one_per_name(self, repo) -> list:
        """The `one_per_name` of each read of the cards by name."""
        return [c.kwargs["one_per_name"] for c in repo.list_by_name.call_args_list]

    def test_the_read_of_the_catalog(self, unused_now):
        """The seven games, with the catalog complete"""
        for game in CardGame:
            with self.subTest(game=game):
                repo = self._repo(_full_catalog(game))
                CardsService(repo=repo, clients={game: MagicMock()}).search(game, "elsa")

                self.assertTrue(repo.list_by_name.called)
                self.assertEqual(
                    set(self._one_per_name(repo)), {game in (CardGame.MAGIC, CardGame.LORCANA)}
                )

    def test_the_read_of_the_next_page_of_a_game_with_no_catalog(self, unused_now):
        """offset > 0 and no catalog: the first page stored what the API answered"""
        for game in CardGame:
            with self.subTest(game=game):
                repo = self._repo({})
                CardsService(repo=repo, clients={game: MagicMock()}).search(game, "elsa", 60)

                self.assertEqual(
                    set(self._one_per_name(repo)), {game in (CardGame.MAGIC, CardGame.LORCANA)}
                )

    def test_the_old_answer_read_when_the_api_fails(self, unused_now):
        """The term was searched 40 days ago; the API is down: the stored answer is read"""
        for game in CardGame:
            with self.subTest(game=game):
                repo = self._repo({})
                repo.get_searched_at.return_value = NOW - timedelta(days=40)
                repo.has_complete_search_contained.return_value = False
                client = MagicMock()
                client.search.side_effect = requests.ConnectionError("down")

                with self.assertLogs(SERVICE, "ERROR"):
                    CardsService(repo=repo, clients={game: client}).search(game, "elsa")

                self.assertEqual(
                    set(self._one_per_name(repo)), {game in (CardGame.MAGIC, CardGame.LORCANA)}
                )

    def test_the_import_never_asks_for_one_per_name(self, unused_now):
        """It chooses among every print: its reads are `list_named`, and the search before it
        is the only read by name"""
        for game in (CardGame.MAGIC, CardGame.LORCANA):
            with self.subTest(game=game):
                repo = self._repo(_full_catalog(game))
                CardsService(repo=repo, clients={game: MagicMock()}).import_list(game, "1 Elsa")

                repo.list_named.assert_called()
                self.assertEqual(
                    {c.kwargs.get("one_per_name") for c in repo.list_named.call_args_list}, {None}
                )

    def test_magic_keeps_the_limit_of_the_page_on_the_catalog_language(self, unused_now):
        """one_per_name does not replace the cut at offset + 60 of the English list"""
        repo = self._repo(_full_catalog(CardGame.MAGIC))

        CardsService(repo=repo, clients={CardGame.MAGIC: MagicMock()}).search(
            CardGame.MAGIC, "elsa", 120
        )

        by_lang = {c.args[2]: c.kwargs["limit"] for c in repo.list_by_name.call_args_list}
        self.assertEqual(by_lang, {"en": 180, "pt": None})
