"""
@module: card legality domain

What the card APIs say about the cards of a deck, and the rule that turns it
into the cards a card format refuses. The one place that knows what "legal"
means in each game: the clients only carry the facts, the service only asks
for them.
"""

from collections import Counter
from typing import Optional

from pydantic import BaseModel

from application.domain.enums.card_format import CardFormat
from application.domain.enums.decklist_section import DecklistSection
from application.domain.models.card import Card, fold
from application.domain.models.decklist import DecklistCard

# Stable identifiers of why a card is refused, as the screen reads them.
REGULATION_MARK_REASON = "regulation_mark"
BANNED_REASON = "banned"
NOT_LEGAL_REASON = "not_legal"
OVER_COPY_LIMIT_REASON = "over_copy_limit"
# The API has no card of that id: nothing to judge it by, and a made-up id
# must not be a way around the check.
UNKNOWN_CARD_REASON = "unknown_card"
# The Digimon sections: a Digi-Egg lives in the Digi-Egg Deck (the EXTRA section) and
# nothing else does.
DIGI_EGG_IN_MAIN_REASON = "digi_egg_in_main"
NOT_DIGI_EGG_IN_EXTRA_REASON = "not_digi_egg_in_extra"

POKEMON_CATEGORY = "Pokemon"
# How TCGdex tells a basic energy from a special one.
BASIC_ENERGY = "Normal"

# Magic statuses on Scryfall, and the Yu-Gi-Oh! ones on YGOPRODeck, by the
# most copies of the card the deck takes.
RESTRICTED = "restricted"
YUGIOH_COPIES = {"Limited": 1, "Semi-Limited": 2}
YUGIOH_FORBIDDEN = "Forbidden"

# digimoncard.io's type of a Digi-Egg, and the most copies of one card number
# the Digimon decks take together.
DIGI_EGG_TYPE = "Digi-Egg"
DIGIMON_COPIES = 4


def format_key(card_format: CardFormat) -> str:
    """The name the API of the game gives a format: `standard` for `magic_standard`.

    Args:
        card_format (CardFormat): format of the tournament
    Returns:
        str: the value without the game that prefixes it
    """
    return card_format.value.split("_", 1)[1]


class OutOfFormatCard(BaseModel):
    """A card of the deck the format refuses, and why."""

    api_id: str
    name: str
    reason: str
    # The regulation mark of the printing, for `regulation_mark`; none on an
    # old card, which has no mark at all.
    mark: Optional[str] = None
    # The most copies the format takes, for `over_copy_limit`.
    allowed: Optional[int] = None

    def as_details(self) -> dict:
        """The card as the 409 carries it: camelCase, with only what it has.

        Returns:
            dict: `apiId`, `name`, `reason` and, when they apply, `mark` and `allowed`
        """
        details = {"apiId": self.api_id, "name": self.name, "reason": self.reason}

        if self.mark is not None:
            details["mark"] = self.mark

        if self.allowed is not None:
            details["allowed"] = self.allowed

        return details


class PokemonPrinting(BaseModel):
    """What TCGdex says of one printing: its type, its mark, and the formats it is legal in."""

    api_id: str
    name: str
    category: str
    mark: Optional[str] = None
    energy_type: Optional[str] = None
    legal: dict[str, bool] = {}

    def is_legal(self, key: str) -> bool:
        """Whether the printing itself is legal in a format; a basic energy always is.

        Args:
            key (str): name of the format on TCGdex (`standard`, `expanded`)
        Returns:
            bool: True when it is legal
        """
        return self.energy_type == BASIC_ENERGY or self.legal.get(key, False)

    def counts_by_name(self, key: str) -> bool:
        """Whether a reprint of the same name can make the card legal: a Trainer
        or an Energy is the card, whatever its printing; a Pokémon is the printing.

        Args:
            key (str): name of the format on TCGdex
        Returns:
            bool: True for a card that is not legal itself and is not a Pokémon
        """
        return self.category != POKEMON_CATEGORY and not self.is_legal(key)


class MagicCard(BaseModel):
    """What Scryfall says of one printing: its English name and its status in each format."""

    api_id: str
    name: str
    legalities: dict[str, str] = {}


class YugiohCard(BaseModel):
    """What YGOPRODeck says of one card: its English name and its place on the TCG banlist."""

    api_id: str
    name: str
    ban_tcg: Optional[str] = None


def _unknown(card: DecklistCard) -> OutOfFormatCard:
    """The refusal of a card the API has no record of."""
    return OutOfFormatCard(api_id=card.api_id, name=card.name, reason=UNKNOWN_CARD_REASON)


def pokemon_names_to_reprint(
    cards: list[DecklistCard], printings: dict[str, PokemonPrinting], card_format: CardFormat
) -> list[str]:
    """The English names whose other printings could make a card legal.

    Args:
        cards (list[DecklistCard]): the deck
        printings (dict[str, PokemonPrinting]): what TCGdex said, by card id
        card_format (CardFormat): format of the tournament
    Returns:
        list[str]: the names, once each, of the Trainers and Energies not legal as printed
    """
    key = format_key(card_format)
    names = {
        printings[card.api_id].name
        for card in cards
        if card.api_id in printings and printings[card.api_id].counts_by_name(key)
    }

    return sorted(names)


def pokemon_out_of_format(
    cards: list[DecklistCard],
    printings: dict[str, PokemonPrinting],
    legal_names: set[str],
    card_format: CardFormat,
) -> list[OutOfFormatCard]:
    """The Pokémon cards the format refuses.

    A Pokémon is legal by its printing. A Trainer or an Energy is legal when
    any printing of the same English name is, because the rotation only
    retires printings and the card goes on being played.

    Args:
        cards (list[DecklistCard]): the deck
        printings (dict[str, PokemonPrinting]): what TCGdex said, by card id
        legal_names (set[str]): folded English names with a printing legal in the format
        card_format (CardFormat): format of the tournament
    Returns:
        list[OutOfFormatCard]: one per card id, in the order of the deck
    """
    key = format_key(card_format)
    refused: dict[str, OutOfFormatCard] = {}

    for card in cards:
        printing = printings.get(card.api_id)

        if card.api_id in refused:
            continue

        if printing is None:
            refused[card.api_id] = _unknown(card)
            continue

        if printing.is_legal(key) or (
            printing.counts_by_name(key) and fold(printing.name) in legal_names
        ):
            continue

        refused[card.api_id] = OutOfFormatCard(
            api_id=card.api_id, name=card.name, reason=REGULATION_MARK_REASON, mark=printing.mark
        )

    return list(refused.values())


def magic_out_of_format(
    cards: list[DecklistCard], found: dict[str, MagicCard], card_format: CardFormat
) -> list[OutOfFormatCard]:
    """The Magic cards the format refuses.

    `restricted` is legal for one copy, counted by English name over the whole
    list, so two printings of a card are the same card.

    Args:
        cards (list[DecklistCard]): the deck
        found (dict[str, MagicCard]): what Scryfall said, by card id
        card_format (CardFormat): format of the tournament
    Returns:
        list[OutOfFormatCard]: one per card id, in the order of the deck
    """
    key = format_key(card_format)
    refused: dict[str, OutOfFormatCard] = {}
    restricted: Counter = Counter()
    first_restricted: dict[str, DecklistCard] = {}

    for card in cards:
        magic = found.get(card.api_id)

        if magic is None:
            refused.setdefault(card.api_id, _unknown(card))
            continue

        status = magic.legalities.get(key, NOT_LEGAL_REASON)

        if status == RESTRICTED:
            restricted[magic.name] += card.qty
            first_restricted.setdefault(magic.name, card)
        elif status != "legal":
            reason = BANNED_REASON if status == BANNED_REASON else NOT_LEGAL_REASON
            refused.setdefault(
                card.api_id, OutOfFormatCard(api_id=card.api_id, name=card.name, reason=reason)
            )

    for name, copies in restricted.items():
        if copies > 1:
            card = first_restricted[name]
            refused.setdefault(
                card.api_id,
                OutOfFormatCard(
                    api_id=card.api_id, name=card.name, reason=OVER_COPY_LIMIT_REASON, allowed=1
                ),
            )

    return list(refused.values())


def yugioh_out_of_format(
    cards: list[DecklistCard], found: dict[str, YugiohCard]
) -> list[OutOfFormatCard]:
    """The Yu-Gi-Oh! cards the TCG banlist refuses.

    Forbidden is out; Limited takes one copy and Semi-Limited two, counted by
    card over Main, Extra and Side together.

    Args:
        cards (list[DecklistCard]): the deck
        found (dict[str, YugiohCard]): what YGOPRODeck said, by card id
    Returns:
        list[OutOfFormatCard]: one per card id, in the order of the deck
    """
    refused: dict[str, OutOfFormatCard] = {}
    copies: Counter = Counter()
    limited: dict[str, tuple[DecklistCard, int]] = {}

    for card in cards:
        yugioh = found.get(card.api_id)

        if yugioh is None:
            refused.setdefault(card.api_id, _unknown(card))
        elif yugioh.ban_tcg == YUGIOH_FORBIDDEN:
            refused.setdefault(
                card.api_id,
                OutOfFormatCard(api_id=card.api_id, name=card.name, reason=BANNED_REASON),
            )
        elif yugioh.ban_tcg in YUGIOH_COPIES:
            copies[yugioh.api_id] += card.qty
            limited.setdefault(yugioh.api_id, (card, YUGIOH_COPIES[yugioh.ban_tcg]))

    for api_id, count in copies.items():
        card, allowed = limited[api_id]

        if count > allowed:
            refused.setdefault(
                card.api_id,
                OutOfFormatCard(
                    api_id=card.api_id,
                    name=card.name,
                    reason=OVER_COPY_LIMIT_REASON,
                    allowed=allowed,
                ),
            )

    return list(refused.values())


def digimon_out_of_format(
    cards: list[DecklistCard], found: dict[str, Card]
) -> list[OutOfFormatCard]:
    """The Digimon cards the deck rules refuse.

    A Digi-Egg sits in the Digi-Egg Deck (EXTRA) and no other card does; a card
    number takes 4 copies at most, over the Main and the Digi-Egg Deck together.

    Args:
        cards (list[DecklistCard]): the deck
        found (dict[str, Card]): what digimoncard.io said, by card number
    Returns:
        list[OutOfFormatCard]: one per card number, in the order of the deck
    """
    refused: dict[str, OutOfFormatCard] = {}
    copies: Counter = Counter()

    for card in cards:
        known = found.get(card.api_id)

        if known is None:
            refused.setdefault(card.api_id, _unknown(card))
            continue

        is_egg = known.type == DIGI_EGG_TYPE
        in_extra = card.section == DecklistSection.EXTRA
        copies[card.api_id] += card.qty

        if is_egg != in_extra:
            reason = NOT_DIGI_EGG_IN_EXTRA_REASON if in_extra else DIGI_EGG_IN_MAIN_REASON
            refused.setdefault(
                card.api_id, OutOfFormatCard(api_id=card.api_id, name=card.name, reason=reason)
            )

    for card in cards:
        if copies[card.api_id] > DIGIMON_COPIES and card.api_id in found:
            refused.setdefault(
                card.api_id,
                OutOfFormatCard(
                    api_id=card.api_id,
                    name=card.name,
                    reason=OVER_COPY_LIMIT_REASON,
                    allowed=DIGIMON_COPIES,
                ),
            )

    return list(refused.values())
