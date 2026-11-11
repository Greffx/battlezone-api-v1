"""
@module: card domain
"""

import re
from datetime import date, datetime
from typing import Any, Optional

from pydantic import BaseModel

from application.domain.enums.card_game import CardGame

# Accented letters and their plain ones, so "relampago" finds "Relâmpago" as the
# APIs do. Upper and lower case both: lower() of an accented capital depends
# on the collation of the database. The card queries fold with the same pair.
ACCENTED = "ÁÀÂÃÄÉÈÊËÍÌÎÏÓÒÔÕÖÚÙÛÜÇÑáàâãäéèêëíìîïóòôõöúùûüçñ"
PLAIN = "AAAAAEEEEIIIIOOOOOUUUUCNaaaaaeeeeiiiiooooouuuucn"
_FOLD = str.maketrans(ACCENTED, PLAIN)


_REGULATION_MARK = re.compile(r"[A-Za-z]")
# The longest `oracle_name` a card may have: what the deck request accepts back from the screen,
# and what a catalog keeps (a Magic card whose name in lower case is longer is not stored).
MAX_ORACLE_NAME_LENGTH = 200


def normalize_regulation_mark(value: Any) -> Optional[str]:
    """The regulation mark of a card as one capital letter, or None.

    A mark is a single letter (G, H, I...). TCGdex also answers "None" for a card with
    no mark, and nothing stops it from answering a symbol or a digit one day: whatever
    is not exactly one ASCII letter is no mark, and never a reason to drop the card.

    Args:
        value (Any): the mark as the API sent it
    Returns:
        Optional[str]: the letter in upper case, None for anything else
    """
    if isinstance(value, str) and _REGULATION_MARK.fullmatch(value):
        return value.upper()

    return None


def fold(text: Optional[str]) -> str:
    """A name or a term with no accents and no capitals, as the search compares them.

    Args:
        text (Optional[str]): name or term
    Returns:
        str: folded text, empty for None
    """
    return (text or "").translate(_FOLD).lower()


class Card(BaseModel):
    """A card as the deck builder search shows it, the same for every game.

    `api_id` is the id on the API of the game, which is what a decklist keeps;
    only the address of the image is stored, never the image itself.
    """

    id: Optional[int] = None
    game: CardGame
    api_id: str
    name: str
    image_url: str
    type: str
    set_name: str
    # Language of the name: "pt" where the game is printed in Portuguese and the
    # API has it, "en" otherwise.
    lang: str = "en"
    # The English name of a card stored in another language, where the API
    # gives it: the APIs match a Portuguese search by the English name too.
    name_en: Optional[str] = None
    fetched_at: Optional[datetime] = None
    # When the edition of the card came out: known for the Pokémon catalog, None for
    # what the APIs answer and for the other games.
    released_on: Optional[date] = None
    # The letter on the card that says which Standard it plays in (G, H, I...): known for
    # the Pokémon catalog; None for the cards with none, the APIs' answers and other games.
    regulation_mark: Optional[str] = None

    def oracle_key(self) -> str:
        """What makes two printings of a card, in any language, the same card: the English name
        in lower case (the one a Portuguese printing carries beside its own).

        Returns:
            str: the English name, else the name, case-folded
        """
        return (self.name_en or self.name).casefold()

    @property
    def oracle_name(self) -> Optional[str]:
        """The name a screen joins the printings of one card by: only Magic has one, where each
        printing has an id of its own; the other games keep the id across languages.

        Returns:
            Optional[str]: `oracle_key()` for a Magic card, None for any other game
        """
        return self.oracle_key() if self.game == CardGame.MAGIC else None

    def _names(self) -> tuple[str, str]:
        """Both names, folded."""
        return fold(self.name), fold(self.name_en)

    def matches(self, term: str) -> bool:
        """Whether the name or the English name contains the term, with no
        regard to case or accents: the rule of the cache, applied to what an
        API answers too.

        Args:
            term (str): folded term
        Returns:
            bool: True when either name contains it
        """
        return any(term in name for name in self._names())

    def is_named(self, name: str) -> bool:
        """Whether the name or the English name is exactly this one, with no
        regard to case or accents: how an imported line finds its card.

        Args:
            name (str): name as the line wrote it
        Returns:
            bool: True when either name is equal to it
        """
        # A card with no English name folds it to "", which no name is.
        return fold(name) in {known for known in self._names() if known}

    def rank(self, term: str) -> tuple:
        """Where the card goes in the answer: the ones whose name starts with
        the term first, then by the English name, then by id. The card query
        orders by the very same key.

        Args:
            term (str): folded term
        Returns:
            tuple: sort key
        """
        starts = any(name.startswith(term) for name in self._names() if name)

        # COALESCE(name_en, name), as the query: an empty English name still counts.
        english = self.name if self.name_en is None else self.name_en

        return (0 if starts else 1, fold(english), self.api_id)
