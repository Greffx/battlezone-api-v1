"""
@module: test_cards_import_oracle

BP-74, Emenda 5, item B1: the same Magic card is one line of the deck whatever the language of the
printing that was found, and carries `oracle_name` so the screen can join it as well.
"""

from unittest import TestCase
from unittest.mock import MagicMock, patch

from application.domain.enums.card_game import CardGame
from application.domain.enums.decklist_section import DecklistSection
from application.domain.models.card import Card, fold
from application.services.cards_service import CardsService
from utils import datetime_utils
from utils.exceptions.common_exceptions import UnprocessableException

TAVERN = "Tavern Swindler"


def _card(game: CardGame, api_id: str, name: str, *, name_en: str = None, lang: str = "en") -> Card:
    """A card as the database holds it."""
    return Card(
        game=game,
        api_id=api_id,
        name=name,
        name_en=name_en,
        lang=lang,
        image_url=f"https://example.com/{api_id}.jpg",
        type="Creature",
        set_name="Set",
    )


class TestImportJoinsTheLanguagesOfAMagicCard(TestCase):
    """CardsService.import_list with both languages of the game in the catalog"""

    def _import(self, game: CardGame, text: str, stored: dict) -> list:
        """The deck of an import, the database holding `stored` by language."""
        repo = MagicMock()
        repo.get_catalog.return_value = {"pt": datetime_utils.now(), "en": datetime_utils.now()}
        # A row is found by the name it is stored under, as the first search of a line finds it
        # before the other language is in the database.
        repo.list_named.side_effect = lambda game_, name, lang: [
            card for card in stored.get(lang, []) if fold(card.name) == fold(name)
        ]
        sut = CardsService(repo=repo, clients={})

        return sut.import_list(game, text).cards

    def test_a_line_in_english_and_one_in_portuguese_are_one_line_of_the_deck(self):
        """`3 Tavern Swindler` and `1 Vigarista da Taverna`, with the `en` and the `pt` in the
        database, are 1 line of 4, with the id, name and picture of the first"""
        english = _card(CardGame.MAGIC, "en-1", TAVERN)
        portuguese = _card(
            CardGame.MAGIC, "pt-1", "Vigarista da Taverna", name_en=TAVERN, lang="pt"
        )

        cards = self._import(
            CardGame.MAGIC,
            f"3 {TAVERN}\n1 Vigarista da Taverna",
            {"en": [english], "pt": [portuguese]},
        )

        self.assertEqual(len(cards), 1)
        self.assertEqual(
            (
                cards[0].api_id,
                cards[0].name,
                cards[0].image_url,
                cards[0].qty,
                cards[0].oracle_name,
            ),
            ("en-1", TAVERN, "https://example.com/en-1.jpg", 4, "tavern swindler"),
        )

    def test_the_other_section_is_another_line(self):
        """The key is the card and the section"""
        english = _card(CardGame.MAGIC, "en-1", TAVERN)

        cards = self._import(
            CardGame.MAGIC, f"3 {TAVERN}\nSideboard\n1 {TAVERN}", {"en": [english]}
        )

        self.assertEqual(
            [(card.section, card.qty) for card in cards],
            [(DecklistSection.MAIN, 3), (DecklistSection.SIDE, 1)],
        )

    def test_two_cards_of_other_names_stay_two_lines(self):
        """`oracle_name` is the card, not the game"""
        cards = self._import(
            CardGame.MAGIC,
            f"1 {TAVERN}\n1 Shock",
            {"en": [_card(CardGame.MAGIC, "en-1", TAVERN), _card(CardGame.MAGIC, "en-2", "Shock")]},
        )

        self.assertEqual([card.oracle_name for card in cards], ["tavern swindler", "shock"])

    def test_copies_past_99_of_the_joined_line_name_the_line(self):
        """The ceiling of the line follows the join"""
        english = _card(CardGame.MAGIC, "en-1", TAVERN)
        portuguese = _card(
            CardGame.MAGIC, "pt-1", "Vigarista da Taverna", name_en=TAVERN, lang="pt"
        )

        with self.assertRaises(UnprocessableException):
            self._import(
                CardGame.MAGIC,
                f"98 {TAVERN}\n2 Vigarista da Taverna",
                {"en": [english], "pt": [portuguese]},
            )

    def test_the_other_games_have_no_oracle_name_and_the_import_takes_one_printing(self):
        """Pokémon, Yu-Gi-Oh!, Lorcana, Digimon, One Piece and Riftbound: a name that two
        printings answer to is one line, of the first printing, and the line carries `None`"""
        for game in (
            CardGame.POKEMON,
            CardGame.YUGIOH,
            CardGame.LORCANA,
            CardGame.DIGIMON,
            CardGame.ONE_PIECE,
            CardGame.RIFTBOUND,
        ):
            with self.subTest(game=game):
                stored = {
                    "en": [_card(game, "a-1", "Elsa"), _card(game, "a-2", "Elsa")],
                    "pt": [],
                }

                cards = self._import(game, "2 Elsa", stored)

                self.assertEqual([card.oracle_name for card in cards], [None])
                self.assertEqual([card.api_id for card in cards], ["a-1"])


class TestTheOtherGamesKeepTwoPrintingsApart(TestCase):
    """B8 of Emenda 6: the key of a line is `same_card`, which is the `api_id` outside Magic"""

    def test_two_lines_of_one_name_that_find_two_printings_are_two_lines(self):
        """`1 Pikachu SVI 63` and `1 Pikachu SVI 64`: two ids with the same name, 2 lines of 1,
        each with no `oracleName`; a key by the name would join them into one line of 2"""
        printings = MagicMock()
        printings.find.side_effect = lambda game, printing: _card(
            game, f"sv1-{printing.number}", "Pikachu"
        )
        repo = MagicMock()
        repo.get_catalog.return_value = {"en": datetime_utils.now()}
        sut = CardsService(repo=repo, clients={}, printings=printings)

        cards = sut.import_list(CardGame.POKEMON, "1 Pikachu SVI 63\n1 Pikachu SVI 64").cards

        self.assertEqual(
            [(card.api_id, card.name, card.qty, card.oracle_name) for card in cards],
            [("sv1-63", "Pikachu", 1, None), ("sv1-64", "Pikachu", 1, None)],
        )


class TestTheSearchOfAnImportIsNotFilteredWhenTheDatabaseAnswers(TestCase):
    """B10: with a catalog, the result of the search is not read, so it is not filtered"""

    def test_with_a_catalog_the_cards_of_the_search_are_not_asked_if_they_are_named(self):
        """Magic: the English catalog is complete and the Portuguese one is not, so the name the
        database does not have runs the search; the cards it answers are never asked
        `is_named`, since the database is read again"""
        repo = MagicMock()
        repo.get_catalog.return_value = {"en": datetime_utils.now()}
        repo.list_named.return_value = []
        sut = CardsService(repo=repo, clients={})
        answered = MagicMock()
        answered.is_named.side_effect = AssertionError("the search result is not filtered")

        with patch.object(sut, "search", return_value=[answered]) as search:
            result = sut.import_list(CardGame.MAGIC, "1 Vigarista da Taverna")

        search.assert_called_once_with(CardGame.MAGIC, "Vigarista da Taverna")
        answered.is_named.assert_not_called()
        self.assertEqual([line.name for line in result.not_found], ["Vigarista da Taverna"])

    def test_without_a_catalog_the_search_is_filtered_by_the_name(self):
        """No database to read: the cards of the search named exactly this are the answer"""
        repo = MagicMock()
        repo.get_catalog.return_value = {}
        sut = CardsService(repo=repo, clients={})
        named = _card(CardGame.MAGIC, "en-1", TAVERN)
        other = _card(CardGame.MAGIC, "en-2", "Shock")

        with patch.object(sut, "search", return_value=[other, named]):
            result = sut.import_list(CardGame.MAGIC, f"1 {TAVERN}")

        self.assertEqual([card.api_id for card in result.cards], ["en-1"])
