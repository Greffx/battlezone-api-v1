"""
@module: test_deck_rules
"""

from unittest import TestCase

from application.domain.enums.card_game import CardGame
from application.domain.enums.decklist_section import DecklistSection
from application.domain.enums.card_format import CardFormat
from application.domain.models.deck_rules import CARD_FORMATS, DECK_RULES, default_card_format


class TestDeckRules(TestCase):
    """The map game -> deck rules"""

    def test_every_game_has_rules(self):
        """No game of the enum is left out, or a tournament of it could not take a list"""
        self.assertEqual(set(DECK_RULES), set(CardGame))

    def test_sections_per_game(self):
        """The sections of item 25, and nothing else"""
        self.assertEqual(
            {game: set(rules.sections) for game, rules in DECK_RULES.items()},
            {
                CardGame.YUGIOH: {"main", "extra", "side"},
                CardGame.MAGIC: {"main", "side"},
                CardGame.RIFTBOUND: {"main", "side"},
                CardGame.POKEMON: {"main"},
                CardGame.LORCANA: {"main"},
                CardGame.ONE_PIECE: {"main"},
                CardGame.DIGIMON: {"main", "extra"},
            },
        )

    def test_only_the_digimon_main_is_exact(self):
        """Digimon takes exactly 50 in the Main; the others only have a floor"""
        self.assertEqual(
            {game for game, rules in DECK_RULES.items() if rules.main_exact}, {CardGame.DIGIMON}
        )

    def test_allows(self):
        """allows answers by the sections of the game"""
        self.assertTrue(DECK_RULES[CardGame.MAGIC].allows(DecklistSection.SIDE))
        self.assertFalse(DECK_RULES[CardGame.MAGIC].allows(DecklistSection.EXTRA))

    def test_main_minimum_per_game(self):
        """The minimums of item 26, in copies of the Main"""
        self.assertEqual(
            {game: rules.main_minimum for game, rules in DECK_RULES.items()},
            {
                CardGame.POKEMON: 60,
                CardGame.YUGIOH: 40,
                CardGame.MAGIC: 60,
                CardGame.LORCANA: 60,
                CardGame.ONE_PIECE: 50,
                CardGame.RIFTBOUND: 40,
                CardGame.DIGIMON: 50,
            },
        )

    def test_maximum_per_game_and_section(self):
        """The ceilings of the emenda 10, per section; None is no ceiling"""
        sections = (DecklistSection.MAIN, DecklistSection.EXTRA, DecklistSection.SIDE)

        self.assertEqual(
            {
                game: tuple(rules.maximum(section) for section in sections)
                for game, rules in DECK_RULES.items()
            },
            {
                CardGame.POKEMON: (60, None, None),
                CardGame.YUGIOH: (60, 15, 15),
                CardGame.ONE_PIECE: (50, None, None),
                CardGame.MAGIC: (None, None, 15),
                CardGame.LORCANA: (None, None, None),
                CardGame.RIFTBOUND: (None, None, 8),
                CardGame.DIGIMON: (50, 5, None),
            },
        )


class TestCardFormats(TestCase):
    """The map game -> card formats"""

    def test_every_game_has_formats_and_every_format_one_game(self):
        """No game is left out, and a format is in the list of exactly one game"""
        self.assertEqual(set(CARD_FORMATS), set(CardGame))

        listed = [card_format for formats in CARD_FORMATS.values() for card_format in formats]

        self.assertEqual(sorted(listed), sorted(CardFormat))

    def test_the_formats_of_each_game_in_order(self):
        """The contract table; the first of each game is the default"""
        self.assertEqual(
            {
                game: [card_format.value for card_format in formats]
                for game, formats in CARD_FORMATS.items()
            },
            {
                CardGame.POKEMON: ["pokemon_standard", "pokemon_expanded"],
                CardGame.MAGIC: [
                    "magic_standard",
                    "magic_pioneer",
                    "magic_modern",
                    "magic_legacy",
                    "magic_commander",
                ],
                CardGame.YUGIOH: ["yugioh_advanced"],
                CardGame.LORCANA: ["lorcana_core"],
                CardGame.ONE_PIECE: ["one_piece_standard"],
                CardGame.RIFTBOUND: ["riftbound_standard"],
                CardGame.DIGIMON: ["digimon_standard"],
            },
        )

    def test_the_default_is_the_first_format_of_the_game(self):
        """default_card_format answers the head of the list"""
        self.assertEqual(
            {game: default_card_format(game).value for game in CardGame},
            {
                CardGame.POKEMON: "pokemon_standard",
                CardGame.MAGIC: "magic_standard",
                CardGame.YUGIOH: "yugioh_advanced",
                CardGame.LORCANA: "lorcana_core",
                CardGame.ONE_PIECE: "one_piece_standard",
                CardGame.RIFTBOUND: "riftbound_standard",
                CardGame.DIGIMON: "digimon_standard",
            },
        )

    def test_a_format_is_prefixed_by_its_game(self):
        """The prefix is the game, so the column cannot hold a format for another game"""
        for game, formats in CARD_FORMATS.items():
            for card_format in formats:
                with self.subTest(format=card_format.value):
                    self.assertTrue(card_format.value.startswith(game.value + "_"))
                    self.assertLessEqual(len(card_format.value), 30)
