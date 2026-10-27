"""
@module: saved decklist domain
"""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel

from application.domain.enums.card_game import CardGame
from application.domain.enums.decklist_section import DecklistSection
from application.domain.models.decklist import DecklistCard, StampedCards

# How many cards of the Main the list of decklists shows fanned out.
COVER_SIZE = 3


class SavedDecklistSummary(BaseModel):
    """What the list of decklists shows of one: its size per section and its cover."""

    id: int
    name: str
    game: CardGame
    main_count: int
    extra_count: int
    side_count: int
    # Picture addresses of the first cards of the Main, in the order of the list.
    cover: list[str]
    updated_at: datetime


class SavedDecklist(StampedCards):
    """A decklist a player keeps for a game, outside any tournament.

    The Main may be under the minimum of the game: only sending the list of a
    registration requires it.
    """

    id: Optional[int] = None
    player_id: int
    game: CardGame
    name: str
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    def count(self, section: DecklistSection) -> int:
        """How many copies a section holds: the sum of their `qty`.

        Args:
            section (DecklistSection): section to count
        Returns:
            int: copies in that section
        """
        return sum(card.qty for card in self.cards if card.section == section)

    def cover(self) -> list[DecklistCard]:
        """The first cards of the Main, the ones the list shows.

        Returns:
            list[DecklistCard]: up to COVER_SIZE cards, in the order of the list
        """
        return [card for card in self.cards if card.section == DecklistSection.MAIN][
            :COVER_SIZE
        ]

    def summarize(self, cover: list[DecklistCard]) -> SavedDecklistSummary:
        """The summary of this list, with the cover already as it is answered.

        Args:
            cover (list[DecklistCard]): the cover cards, with the picture
                addresses the screen is to load
        Returns:
            SavedDecklistSummary: counts per section and the cover addresses
        """
        return SavedDecklistSummary(
            id=self.id,
            name=self.name,
            game=self.game,
            main_count=self.count(DecklistSection.MAIN),
            extra_count=self.count(DecklistSection.EXTRA),
            side_count=self.count(DecklistSection.SIDE),
            cover=[card.image_url for card in cover],
            updated_at=self.updated_at,
        )
