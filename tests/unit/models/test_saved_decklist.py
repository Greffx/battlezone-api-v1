"""
@module: test_saved_decklist
"""

from datetime import datetime
from unittest import TestCase

from application.domain.enums.card_game import CardGame
from application.domain.enums.decklist_section import DecklistSection
from application.domain.models.decklist import DecklistCard
from application.domain.models.saved_decklist import SavedDecklist

MAIN = DecklistSection.MAIN
EXTRA = DecklistSection.EXTRA
SIDE = DecklistSection.SIDE


def _card(api_id: str, section: DecklistSection = MAIN, qty: int = 1) -> DecklistCard:
    """A card of a list."""
    return DecklistCard(
        api_id=api_id,
        name=api_id,
        image_url=f"https://cards.scryfall.io/{api_id}.jpg",
        section=section,
        qty=qty,
    )


def _decklist(cards: list[DecklistCard], **overrides) -> SavedDecklist:
    """A saved decklist of these cards."""
    data = {"id": 7, "player_id": 40, "game": CardGame.MAGIC, "name": "Burn", "cards": cards}
    data.update(overrides)
    return SavedDecklist(**data)


class TestSavedDecklist(TestCase):
    """Test class for the saved decklist domain"""

    def test_count_adds_the_copies_of_one_section(self):
        """Each section sums its qty, and an empty one is zero"""
        decklist = _decklist(
            [_card("a", qty=4), _card("b", SIDE, qty=2), _card("c", qty=3), _card("d", SIDE)]
        )

        self.assertEqual(decklist.count(MAIN), 7)
        self.assertEqual(decklist.count(SIDE), 3)
        self.assertEqual(decklist.count(EXTRA), 0)
        self.assertEqual(_decklist([]).count(MAIN), 0)

    def test_cover_is_the_first_three_main_cards_in_order(self):
        """Up to three cards, only of the Main, in the order of the list"""
        cards = [
            _card("s", SIDE),
            _card("1"),
            _card("x", EXTRA),
            _card("2"),
            _card("3"),
            _card("4"),
        ]

        self.assertEqual([c.api_id for c in _decklist(cards).cover()], ["1", "2", "3"])
        self.assertEqual([c.api_id for c in _decklist(cards[:2]).cover()], ["1"])
        self.assertEqual(_decklist([_card("s", SIDE)]).cover(), [])

    def test_summarize_takes_the_cover_it_is_given(self):
        """The summary carries the counts and the addresses of the cover handed in"""
        updated_at = datetime(2099, 1, 1)
        decklist = _decklist(
            [_card("1", qty=4), _card("x", EXTRA, qty=2), _card("s", SIDE)],
            updated_at=updated_at,
        )

        summary = decklist.summarize([_card("1").model_copy(update={"image_url": "/local"})])

        self.assertEqual(
            summary.model_dump(),
            {
                "id": 7,
                "name": "Burn",
                "game": CardGame.MAGIC,
                "main_count": 4,
                "extra_count": 2,
                "side_count": 1,
                "cover": ["/local"],
                "updated_at": updated_at,
            },
        )

    def test_takes_draft_is_the_rule_of_the_registration_list(self):
        """savedAt: newer or missing wins, older or equal loses, and a stored
        stamp ahead of the server loses to one that is not"""
        stored = _decklist([], client_saved_at=1000)

        self.assertTrue(stored.takes_draft(None, 5000))
        self.assertTrue(stored.takes_draft(1001, 5000))
        self.assertFalse(stored.takes_draft(1000, 5000))
        self.assertFalse(stored.takes_draft(999, 5000))
        self.assertTrue(_decklist([]).takes_draft(1, 5000))
        self.assertTrue(stored.takes_draft(500, 900))
