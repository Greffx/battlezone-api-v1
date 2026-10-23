"""
@module: deck rules domain

What a deck of each game is made of. The one place that knows it: the service
reads it to refuse a list, and nothing else spells the games out again.
"""

from pydantic import BaseModel, ConfigDict

from application.domain.enums.card_game import CardGame
from application.domain.enums.decklist_section import DecklistSection

MAIN = DecklistSection.MAIN
EXTRA = DecklistSection.EXTRA
SIDE = DecklistSection.SIDE


class DeckRules(BaseModel):
    """The sections a deck of one game has."""

    model_config = ConfigDict(frozen=True)

    sections: tuple[DecklistSection, ...]

    def allows(self, section: DecklistSection) -> bool:
        """Whether a deck of this game has the section.

        Args:
            section (DecklistSection): section of a card
        Returns:
            bool: True when the game uses it
        """
        return section in self.sections


DECK_RULES: dict[CardGame, DeckRules] = {
    CardGame.YUGIOH: DeckRules(sections=(MAIN, EXTRA, SIDE)),
    CardGame.MAGIC: DeckRules(sections=(MAIN, SIDE)),
    CardGame.RIFTBOUND: DeckRules(sections=(MAIN, SIDE)),
    CardGame.POKEMON: DeckRules(sections=(MAIN,)),
    CardGame.LORCANA: DeckRules(sections=(MAIN,)),
    CardGame.ONE_PIECE: DeckRules(sections=(MAIN,)),
}
