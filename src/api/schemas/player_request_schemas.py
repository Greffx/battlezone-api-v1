"""
@module: player request schemas
"""

from typing import Any, Optional

from pydantic import Field, field_validator

from api.schemas.common_schemas import ApiModel
from application.domain.enums.card_game import CardGame

# Length of a Brazilian UF. The same two letters the store address is stored
# with, which is what the ranking filter compares against.
STATE_LENGTH = 2

# Shortest text the player search accepts. One letter matches most of the
# platform, and with a cap of ten hits the answer would be ten arbitrary
# people rather than the ones being looked for. Two is enough to narrow a
# store's worth of players, and it is also where a name like "Jo" starts.
SEARCH_TERM_MIN_LENGTH = 2

# Longest text it accepts, which is the width of the name column. Anything
# past it cannot match a stored name anyway.
SEARCH_TERM_MAX_LENGTH = 100


class RankingSearchRequest(ApiModel):
    """Query string of the ranking: which slice of it to answer with.

    Both filters travel in one model because that is the only shape FastAPI
    reads a Pydantic model out of a query string in: the model has to be the
    single query parameter of the handler, the same way the public tournament
    listing does it.

    Sending neither is the normal case, and then the answer is the overall
    ranking, which is the same sum with no WHERE on it.
    """

    game: Optional[CardGame] = None
    state: Optional[str] = Field(
        default=None, min_length=STATE_LENGTH, max_length=STATE_LENGTH
    )

    @field_validator("state")
    @classmethod
    def upper_state(cls, value: Optional[str]) -> Optional[str]:
        """Keep the state as the two uppercase letters the address holds.

        A player typing "rs" means the same state as one typing "RS", and the
        comparison is done by the database on the stored spelling.

        Args:
            value (Optional[str]): state as it arrived
        Returns:
            Optional[str]: state in uppercase, or None when it was not sent
        """
        return value.upper() if value else value


class PlayerSearchRequest(ApiModel):
    """Query string of the player search: the text typed in the box.

    One model for one parameter, because that is the shape FastAPI reads a
    Pydantic model out of a query string in — the same way the ranking filter
    does it, and the place to grow a second parameter into.

    `q` is required and has a minimum length, so a short or empty search is
    refused with a 422 instead of being answered with an arbitrary slice of
    the platform. The screen knows not to call before the second keystroke.
    """

    q: str = Field(
        min_length=SEARCH_TERM_MIN_LENGTH, max_length=SEARCH_TERM_MAX_LENGTH
    )

    @field_validator("q", mode="before")
    @classmethod
    def strip_term(cls, value: Any) -> Any:
        """Drop the padding around the typed text, before it is measured.

        A name pasted from somewhere else arrives with spaces around it, and
        they would be searched for literally. Stripping before the minimum
        length is checked and not after is what stops three spaces and a
        letter from passing for a two-character search.

        Args:
            value (Any): text as it arrived, or whatever was sent instead
        Returns:
            Any: text without the surrounding blanks, untouched if not text
        """
        return value.strip() if isinstance(value, str) else value
