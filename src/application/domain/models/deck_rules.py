"""
@module: deck rules domain

What a deck of each game is made of: its sections and the size of its Main.
The one place that knows it: the service reads it to refuse a list, and
nothing else spells the games out again.
"""

from pydantic import BaseModel, ConfigDict

from application.domain.enums.card_game import CardGame
from application.domain.enums.decklist_section import DecklistSection
from application.domain.models.decklist import DecklistCard

MAIN = DecklistSection.MAIN
EXTRA = DecklistSection.EXTRA
SIDE = DecklistSection.SIDE

# Stable identifier of the refusal of a card in a section the game has not.
SECTION_NOT_IN_GAME_REASON = "section_not_in_game"


class DeckRules(BaseModel):
    """The sections a deck of one game has, and the fewest copies its Main takes.

    Only the minimum: the maximum of the Main, the limits of Extra and Side,
    copies per card and banned cards belong to the format validation.
    """

    model_config = ConfigDict(frozen=True)

    sections: tuple[DecklistSection, ...]
    main_minimum: int

    def allows(self, section: DecklistSection) -> bool:
        """Whether a deck of this game has the section.

        Args:
            section (DecklistSection): section of a card
        Returns:
            bool: True when the game uses it
        """
        return section in self.sections

    def main_size(self, cards: list[DecklistCard]) -> int:
        """How many copies the Main of a list holds: the sum of their `qty`.

        Args:
            cards (list[DecklistCard]): the list
        Returns:
            int: copies in the Main, the other sections left out
        """
        return sum(card.qty for card in cards if card.section == MAIN)


DECK_RULES: dict[CardGame, DeckRules] = {
    CardGame.YUGIOH: DeckRules(sections=(MAIN, EXTRA, SIDE), main_minimum=40),
    # shortcut: 60 holds for the constructed formats only; Commander (100) and
    # limited (40) need a format field the tournament does not have yet.
    CardGame.MAGIC: DeckRules(sections=(MAIN, SIDE), main_minimum=60),
    CardGame.RIFTBOUND: DeckRules(sections=(MAIN, SIDE), main_minimum=40),
    CardGame.POKEMON: DeckRules(sections=(MAIN,), main_minimum=60),
    CardGame.LORCANA: DeckRules(sections=(MAIN,), main_minimum=60),
    CardGame.ONE_PIECE: DeckRules(sections=(MAIN,), main_minimum=50),
}
