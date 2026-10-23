"""
@module: decklist domain
"""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel

from application.domain.enums.decklist_section import DecklistSection


class DecklistCard(BaseModel):
    """One card of a decklist and how many copies of it.

    Stored inside the `cards` JSONB of the decklist with the camelCase keys the
    screen sends, which is why the aliases are on the domain model: the row
    read back validates straight into it.
    """

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    api_id: str
    name: str
    image_url: str
    section: DecklistSection
    qty: int


class DecklistSummary(BaseModel):
    """What the "my registrations" card says about a list: how big, and when.

    `card_count` adds the copies of every section, so it is the number of cards
    the player has put in, not the number of distinct ones.
    """

    card_count: int
    updated_at: Optional[datetime] = None
    submitted_at: Optional[datetime] = None


class Decklist(BaseModel):
    """The decklist of a registration, a draft until `submitted_at` is set."""

    id: Optional[int] = None
    registration_id: int
    cards: list[DecklistCard] = []
    submitted_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    # Browser clock, in milliseconds, of the change the last draft carried.
    client_saved_at: Optional[int] = None

    def is_submitted(self) -> bool:
        """Whether the list was ever sent, and not only saved as a draft.

        Returns:
            bool: True once the player sent it
        """
        return self.submitted_at is not None
