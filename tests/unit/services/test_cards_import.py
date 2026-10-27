"""
@module: test_cards_import

CardsService.import_list: a pasted list turned into the cards of a deck.
The search itself is tested in test_cards_service; here it is replaced, and
what is checked is which card of its answer each line takes.
"""

from unittest import TestCase
from unittest.mock import MagicMock, patch

from application.domain.enums.card_game import CardGame
from application.domain.enums.decklist_section import DecklistSection
from application.domain.models.card import Card
from application.services.cards_service import (
    MAX_IMPORT_BYTES,
    MAX_IMPORT_ENTRIES,
    CardsService,
)
from utils.exceptions.common_exceptions import BadGatewayException, UnprocessableException

MAIN = DecklistSection.MAIN
EXTRA = DecklistSection.EXTRA
SIDE = DecklistSection.SIDE


def _card(api_id: str, name: str, name_en: str = None, game=CardGame.YUGIOH) -> Card:
    """A card as the search answers it."""
    return Card(
        game=game,
        api_id=api_id,
        name=name,
        name_en=name_en,
        image_url=f"https://images.ygoprodeck.com/{api_id}.jpg",
        type="Monster",
        set_name="LOB",
    )


DARK_MAGICIAN = _card("46986414", "Mago Negro", "Dark Magician")
DARK_MAGICIAN_GIRL = _card("38033121", "Garota Maga Negra", "Dark Magician Girl")
KURIBOH = _card("40640057", "Kuriboh")
BLUE_EYES = _card("89631139", "Dragão Branco de Olhos Azuis", "Blue-Eyes White Dragon")


class TestCardsImport(TestCase):
    """Test class for CardsService.import_list"""

    def setUp(self):
        self.sut = CardsService(repo=MagicMock(), clients={})
        patcher = patch.object(CardsService, "search")
        self.search = patcher.start()
        self.addCleanup(patcher.stop)
        self.search.return_value = [DARK_MAGICIAN_GIRL, DARK_MAGICIAN, KURIBOH, BLUE_EYES]

    def _import(self, text: str, game: CardGame = CardGame.YUGIOH) -> tuple[list, list]:
        """The cards as (apiId, section, qty) and the lines not found as (line, name)."""
        result = self.sut.import_list(game, text)

        return (
            [(card.api_id, card.section, card.qty) for card in result.cards],
            [(line.line, line.name) for line in result.not_found],
        )

    def test_a_name_takes_the_card_of_that_exact_name(self):
        """Equal name in Portuguese or in English, any case or accent; the card
        is answered with the name, picture and section of the deck"""
        result = self.sut.import_list(
            CardGame.YUGIOH, "3 dark magician\n1 DRAGAO BRANCO DE OLHOS AZUIS"
        )

        self.assertEqual(
            [card.model_dump() for card in result.cards],
            [
                {
                    "api_id": "46986414",
                    "name": "Mago Negro",
                    "image_url": "https://images.ygoprodeck.com/46986414.jpg",
                    "section": MAIN,
                    "qty": 3,
                },
                {
                    "api_id": "89631139",
                    "name": "Dragão Branco de Olhos Azuis",
                    "image_url": "https://images.ygoprodeck.com/89631139.jpg",
                    "section": MAIN,
                    "qty": 1,
                },
            ],
        )
        self.assertEqual(result.not_found, [])

    def test_no_equal_name_is_not_found_and_nothing_is_guessed(self):
        """A name only contained in others, or not there at all, goes to
        notFound with its line; the look-alike is not taken"""
        self.search.side_effect = lambda game, term: (
            [DARK_MAGICIAN_GIRL, DARK_MAGICIAN] if "dark" in term.lower() else []
        )

        cards, not_found = self._import("# deck\n2 Dark Magi\n1 Kuriboh\n3 Dark Magician")

        self.assertEqual(cards, [("46986414", MAIN, 3)])
        self.assertEqual(not_found, [(2, "Dark Magi"), (3, "Kuriboh")])

    def test_the_first_equal_card_in_the_order_of_the_search_wins(self):
        """Two printings of the same name: the one the search put first"""
        reprint = _card("99999999", "Kuriboh")
        self.search.return_value = [DARK_MAGICIAN, reprint, KURIBOH]

        cards, _ = self._import("Kuriboh")

        self.assertEqual(cards, [("99999999", MAIN, 1)])

    def test_each_distinct_name_is_searched_once_in_order(self):
        """Repeated names, in any case, cost one search; long names are cut to
        the 60 characters the cache term holds"""
        long_name = "A" * 70
        self.search.return_value = []

        self._import(f"Kuriboh\nkuriboh\nSide\nKURIBOH\n{long_name}\nMago Negro")

        self.assertEqual(
            [call.args for call in self.search.call_args_list],
            [
                (CardGame.YUGIOH, "Kuriboh"),
                (CardGame.YUGIOH, "A" * 60),
                (CardGame.YUGIOH, "Mago Negro"),
            ],
        )

    def test_the_same_card_in_one_section_adds_up(self):
        """Same card twice in a section is one card; in another section it is
        another card; a Portuguese and an English name of one card add up too"""
        cards, _ = self._import(
            "2 Kuriboh\n1 Mago Negro\nSide\n1 Kuriboh\nMain\n1 kuriboh\n1 Dark Magician"
        )

        self.assertEqual(
            cards,
            [("40640057", MAIN, 3), ("46986414", MAIN, 2), ("40640057", SIDE, 1)],
        )

    def test_copies_added_past_99_name_the_line(self):
        """Adding up to 99 is fine, past it is a 422 that names the line"""
        cards, _ = self._import("98 Kuriboh\n1 Kuriboh")
        self.assertEqual(cards, [("40640057", MAIN, 99)])

        with self.assertRaises(UnprocessableException) as ctx:
            self.sut.import_list(CardGame.YUGIOH, "98 Kuriboh\n# x\n2 Kuriboh")

        self.assertEqual(ctx.exception.reason, "import_bad_quantity")
        self.assertEqual(ctx.exception.details, {"line": 3})

    def test_a_count_out_of_range_is_a_422_with_the_line(self):
        """0 or 100 copies on a line: 422 naming it, before any search"""
        for text, line in (("1 Kuriboh\n0 Mago Negro", 2), ("100 Kuriboh", 1)):
            with self.subTest(text=text):
                with self.assertRaises(UnprocessableException) as ctx:
                    self.sut.import_list(CardGame.YUGIOH, text)

                self.assertEqual(ctx.exception.status_code, 422)
                self.assertEqual(ctx.exception.reason, "import_bad_quantity")
                self.assertEqual(ctx.exception.details, {"line": line})

        self.search.assert_not_called()

    def test_a_section_the_game_has_not_is_a_422_that_names_it(self):
        """Pokémon has only a Main: Side and Extra lines are refused before any
        search; Yu-Gi-Oh! takes all three"""
        with self.assertRaises(UnprocessableException) as ctx:
            self.sut.import_list(CardGame.POKEMON, "4 Pikachu\nSide\n1 Mew\nExtra\n1 Eevee")

        self.assertEqual(ctx.exception.reason, "section_not_in_game")
        self.assertEqual(ctx.exception.details, {"line": 3, "sections": ["extra", "side"]})
        self.search.assert_not_called()

        cards, _ = self._import("Kuriboh\nExtra\nKuriboh\nSide\nKuriboh")
        self.assertEqual([section for _, section, _ in cards], [MAIN, EXTRA, SIDE])

    def test_a_bad_json_is_a_422(self):
        """A JSON that is not a list of cards is refused as a bad format"""
        with self.assertRaises(UnprocessableException) as ctx:
            self.sut.import_list(CardGame.YUGIOH, '{"cemiterio": ["Kuriboh"]}')

        self.assertEqual(ctx.exception.reason, "import_bad_format")
        self.assertIsNone(ctx.exception.details)

    def test_json_imports_like_the_lines(self):
        """The JSON shapes go through the same lookup"""
        cards, not_found = self._import(
            '{"main": ["Kuriboh", "Kuriboh", {"name": "Nada", "qty": 2}], '
            '"extra": [{"name": "Mago Negro", "qty": 3}]}'
        )

        self.assertEqual(cards, [("40640057", MAIN, 2), ("46986414", EXTRA, 3)])
        self.assertEqual(not_found, [(3, "Nada")])

    def test_more_than_200_distinct_entries_is_a_422(self):
        """200 distinct names are looked up; 201 are refused before any search"""
        self.search.return_value = []
        names = [f"Card {n}" for n in range(MAX_IMPORT_ENTRIES)]

        _, not_found = self._import("\n".join(names + ["card 0"]))
        self.assertEqual(len(not_found), MAX_IMPORT_ENTRIES + 1)
        self.assertEqual(self.search.call_count, MAX_IMPORT_ENTRIES)

        self.search.reset_mock()
        with self.assertRaises(UnprocessableException) as ctx:
            self.sut.import_list(CardGame.YUGIOH, "\n".join(names + ["Card 200"]))

        self.assertEqual(ctx.exception.reason, "import_too_many_cards")
        self.assertEqual(ctx.exception.details, {"limit": 200})
        self.search.assert_not_called()

    def test_a_text_past_20_kb_is_a_422_before_reading_it(self):
        """20 KB of UTF-8 is read; one byte more (an accent is two) is refused"""
        self.search.return_value = []
        self.assertEqual(self._import("#" * MAX_IMPORT_BYTES), ([], []))

        with self.assertRaises(UnprocessableException) as ctx:
            self.sut.import_list(CardGame.YUGIOH, "#" * (MAX_IMPORT_BYTES - 1) + "é")

        self.assertEqual(ctx.exception.reason, "import_text_too_long")
        self.assertEqual(ctx.exception.details, {"limit": 20 * 1024})
        self.search.assert_not_called()

    def test_a_bad_json_item_names_its_position(self):
        """An item with no name is a bad format with the position as the line"""
        with self.assertRaises(UnprocessableException) as ctx:
            self.sut.import_list(CardGame.YUGIOH, '["Kuriboh", {"qty": 2}]')

        self.assertEqual(ctx.exception.reason, "import_bad_format")
        self.assertEqual(ctx.exception.details, {"line": 2})

    def test_the_api_down_is_not_a_card_not_found(self):
        """The 502 of the search reaches the caller; no line is called not found"""
        self.search.side_effect = BadGatewayException("down", reason="card_api_unavailable")

        with self.assertRaises(BadGatewayException):
            self.sut.import_list(CardGame.YUGIOH, "Kuriboh")

    def test_nothing_to_import(self):
        """Only comments: nothing searched, nothing found, nothing missing"""
        self.assertEqual(self._import("# vazio\n\n"), ([], []))
        self.search.assert_not_called()
