"""
@module: decklist domain
"""

import re
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel

from application.domain.enums.decklist_section import DecklistSection


# What no name, id or address of a card holds: the C0 control characters,
# which a NUL among them breaks the database with, and the lone surrogates,
# which cannot be written as UTF-8 at all. The one rule of the border and of
# the import.
FORBIDDEN_CHARACTERS = re.compile("[\x00-\x1f\ud800-\udfff]")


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
    # What joins the printings of one card in the deck builder; only Magic has one.
    oracle_name: Optional[str] = None


class DecklistSummary(BaseModel):
    """What the "my registrations" card says about a list: how big, and when.

    `card_count` adds the copies of every section, so it is the number of cards
    the player has put in, not the number of distinct ones.
    """

    card_count: int
    updated_at: Optional[datetime] = None
    submitted_at: Optional[datetime] = None


class StampedCards(BaseModel):
    """Cards the deck builder saves, stamped with the browser clock of the change.

    What the decklist of a registration and a saved decklist share: the same
    cards and the same rule for which of two saves wins.
    """

    cards: list[DecklistCard] = []
    # Browser clock, in milliseconds, of the change the last draft carried.
    client_saved_at: Optional[int] = None

    def takes_draft(self, saved_at: Optional[int], server_now_ms: int) -> bool:
        """Whether a draft stamped `saved_at` may replace this list.

        On a slow network an older save can land after a newer one, so a draft
        older than the stored one is dropped. A device with its clock ahead
        would then block every other device for as long as it is ahead, so a
        stored stamp in the future of the server loses to a stamp that is not:
        the device ahead loses to the others, and its own saves still keep
        their order among themselves.

        Args:
            saved_at (Optional[int]): browser clock of the draft, in ms; None
                for a screen that does not send it
            server_now_ms (int): server clock, in ms
        Returns:
            bool: True when the draft is to be written
        """
        stored = self.client_saved_at

        if saved_at is None or stored is None or saved_at > stored:
            return True

        return stored > server_now_ms >= saved_at


class Decklist(StampedCards):
    """The decklist of a registration, a draft until `submitted_at` is set."""

    id: Optional[int] = None
    registration_id: int
    submitted_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    def is_submitted(self) -> bool:
        """Whether the list was ever sent, and not only saved as a draft.

        Returns:
            bool: True once the player sent it
        """
        return self.submitted_at is not None
