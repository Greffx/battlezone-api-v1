"""
@module: deck rules domain

What a deck of each game is made of: its sections, the size of its Main and
the most copies each section takes, and the formats of cards a tournament of
the game can be played in.
The one place that knows it: the service reads it to refuse a list, and
nothing else spells the games out again.
"""

from typing import Optional

from pydantic import BaseModel, ConfigDict

from application.domain.enums.card_format import CardFormat
from application.domain.enums.card_game import CardGame
from application.domain.enums.decklist_section import DecklistSection
from application.domain.models.decklist import DecklistCard

MAIN = DecklistSection.MAIN
EXTRA = DecklistSection.EXTRA
SIDE = DecklistSection.SIDE

# Stable identifier of the refusal of a card in a section the game has not.
SECTION_NOT_IN_GAME_REASON = "section_not_in_game"


class DeckRules(BaseModel):
    """The sections a deck of one game has, the fewest copies its Main takes
    and the most copies each section takes.

    A section missing from `maximums` has no ceiling. Copies per card and
    banned cards belong to the format validation.
    """

    model_config = ConfigDict(frozen=True)

    sections: tuple[DecklistSection, ...]
    main_minimum: int
    maximums: dict[DecklistSection, int] = {}
    # True when the Main takes exactly `main_minimum` cards, no more (Digimon).
    main_exact: bool = False
    # Sections whose maximum is also a ceiling on send (Digimon's Digi-Egg Deck); for the
    # others it only holds for the import.
    send_capped: tuple[DecklistSection, ...] = ()

    def allows(self, section: DecklistSection) -> bool:
        """Whether a deck of this game has the section.

        Args:
            section (DecklistSection): section of a card
        Returns:
            bool: True when the game uses it
        """
        return section in self.sections

    def maximum(self, section: DecklistSection) -> Optional[int]:
        """The most copies a section of this game takes.

        Args:
            section (DecklistSection): section of a card
        Returns:
            Optional[int]: the ceiling, None when the section has none
        """
        return self.maximums.get(section)

    def section_size(self, cards: list[DecklistCard], section: DecklistSection) -> int:
        """How many copies a section of a list holds: the sum of their `qty`.

        Args:
            cards (list[DecklistCard]): the list
            section (DecklistSection): section to count
        Returns:
            int: copies in the section
        """
        return sum(card.qty for card in cards if card.section == section)

    def main_size(self, cards: list[DecklistCard]) -> int:
        """How many copies the Main of a list holds: the sum of their `qty`.

        Args:
            cards (list[DecklistCard]): the list
        Returns:
            int: copies in the Main, the other sections left out
        """
        return sum(card.qty for card in cards if card.section == MAIN)


DECK_RULES: dict[CardGame, DeckRules] = {
    CardGame.YUGIOH: DeckRules(
        sections=(MAIN, EXTRA, SIDE),
        main_minimum=40,
        maximums={MAIN: 60, EXTRA: 15, SIDE: 15},
    ),
    # shortcut: 60 holds for the constructed formats only; Commander (100) and
    # limited (40) need the size to follow the card format of the tournament.
    CardGame.MAGIC: DeckRules(sections=(MAIN, SIDE), main_minimum=60, maximums={SIDE: 15}),
    CardGame.RIFTBOUND: DeckRules(sections=(MAIN, SIDE), main_minimum=40, maximums={SIDE: 8}),
    CardGame.POKEMON: DeckRules(sections=(MAIN,), main_minimum=60, maximums={MAIN: 60}),
    CardGame.LORCANA: DeckRules(sections=(MAIN,), main_minimum=60),
    # The 50 of the Main does not count the Leader, which the import sets apart.
    # shortcut: sending a list counts the Leader inside the Main (minimum 50), so a
    # Leader + 49 passes the send; split the Leader off the Main when the send learns it.
    CardGame.ONE_PIECE: DeckRules(sections=(MAIN,), main_minimum=50, maximums={MAIN: 50}),
    # The Digi-Egg Deck is the EXTRA section: 0 to 5 cards, and only Digi-Eggs.
    CardGame.DIGIMON: DeckRules(
        sections=(MAIN, EXTRA),
        main_minimum=50,
        maximums={MAIN: 50, EXTRA: 5},
        main_exact=True,
        send_capped=(EXTRA,),
    ),
}

# The formats of cards of each game, the default one first.
CARD_FORMATS: dict[CardGame, tuple[CardFormat, ...]] = {
    CardGame.POKEMON: (CardFormat.POKEMON_STANDARD, CardFormat.POKEMON_EXPANDED),
    CardGame.MAGIC: (
        CardFormat.MAGIC_STANDARD,
        CardFormat.MAGIC_PIONEER,
        CardFormat.MAGIC_MODERN,
        CardFormat.MAGIC_LEGACY,
        CardFormat.MAGIC_COMMANDER,
    ),
    CardGame.YUGIOH: (CardFormat.YUGIOH_ADVANCED,),
    CardGame.LORCANA: (CardFormat.LORCANA_CORE,),
    CardGame.ONE_PIECE: (CardFormat.ONE_PIECE_STANDARD,),
    CardGame.RIFTBOUND: (CardFormat.RIFTBOUND_STANDARD,),
    CardGame.DIGIMON: (CardFormat.DIGIMON_STANDARD,),
}


def default_card_format(game: CardGame) -> CardFormat:
    """The format a tournament of a game is played in unless it says otherwise.

    Args:
        game (CardGame): game of the tournament
    Returns:
        CardFormat: the first format of the game
    """
    return CARD_FORMATS[game][0]
