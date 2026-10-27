"""
@module: test_deck_rules
"""

from unittest import TestCase

from application.domain.enums.card_game import CardGame
from application.domain.enums.decklist_section import DecklistSection
from application.domain.models.deck_rules import DECK_RULES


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
            },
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
                CardGame.ONE_PIECE: (51, None, None),
                CardGame.MAGIC: (None, None, 15),
                CardGame.LORCANA: (None, None, None),
                CardGame.RIFTBOUND: (None, None, 8),
            },
        )
