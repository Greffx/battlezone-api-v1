"""
@module: customization request schemas
"""

import re
import unicodedata
from typing import Annotated, Optional

from pydantic import AfterValidator, BeforeValidator, Field, StringConstraints, field_validator
from pydantic_core import PydanticCustomError

from api.schemas.common_schemas import (
    ApiModel,
    hidden_characters_error,
    no_visible_letter_error,
    refuse_name_without_letter,
    refuse_offensive_name,
    refuse_hidden_text,
    refuse_offensive_text,
)
from application.domain.enums.profile_motion import ProfileMotion
from application.domain.moderation.invisible_characters import FILLERS, has_hidden_character
from application.domain.models.player_customization import (
    MAX_ACCENT,
    MAX_BIO_LENGTH,
    MAX_DIM_PERCENT,
    MAX_NAME_LENGTH,
    MIN_NAME_LENGTH,
)

# A character counts as visible when it is a letter, a number, a punctuation or a symbol. The
# letters that print as blank (the Hangul and Khmer fillers) and the symbol that is all dots off
# (the braille blank) are `FILLERS`: they do not count. What counts as hidden text, and so is
# refused, is defined with them in `invisible_characters`.
VISIBLE_CATEGORIES = frozenset({"L", "N", "P", "S"})
MIN_BIO_VISIBLE = 1
# A bio is one line on the screen: a tab, a line break, a carriage return or a line or paragraph
# separator (and a run of them) is one space, and it is counted so.
BIO_LINE_BREAKS = re.compile("[\t\n\r\u2028\u2029]+")
# A text past this many times the limit is not a bio with a few line breaks: it is refused before
# anything is done to it, so that the time of the check never depends on the size sent.
MAX_BIO_RAW_FACTOR = 8


def refuse_hidden(value: object) -> object:
    """Refuse a text with a control, an invisible or a text-direction character.

    The name and the bio are printed on the profile and in the rankings, so a name made of
    nothing, or one that flips the text around it, hurts whoever reads the list.
    `refuse_control` is shared with the decklist and stays as it is; this one is for the profile.

    It runs on the text as it came, before the trim: NEL and the line separators count as
    whitespace for `strip`, which would otherwise take them off the edges and let them by.

    Args:
        value (object): the value of the field; anything that is not text is left to the type
    Returns:
        object: the same value
    Raises:
        PydanticCustomError: `hidden_characters`, the text has a character of the category Cc,
            Cf (but the joiner), Zl or Zp
    """
    if not isinstance(value, str):
        return value

    if has_hidden_character(value):
        raise hidden_characters_error()

    return value


def refuse_swearing_then_hidden(value: object) -> object:
    """Refuse a name that has a swear word, then one that has a hidden character.

    In this order so that "Maria" + a line separator + "Puta" answers with the sentence of the
    swear word, not with the one of the invisible character that hid it.

    A name past the limit is answered `string_too_long` before any of it is read, so the time of
    this check never depends on how long the name sent is. (It is answered here and not by the
    `StringConstraints` below because a validator that runs before them turns their refusal into
    a generic `too_long`, which is not the type the screen reads.)

    Args:
        value (object): the value of the field; anything that is not text is left to the type
    Returns:
        object: the name without the blanks at its ends, which the `StringConstraints` would
            otherwise count (a name of 30 and three spaces is a name of 30)
    Raises:
        PydanticCustomError: `string_too_long`, `offensive_name` or `hidden_characters`
    """
    if not isinstance(value, str):
        return value

    if len(value.strip()) > MAX_NAME_LENGTH:
        raise PydanticCustomError(
            "string_too_long",
            "O nome passa de {max_length} caracteres.",
            {"max_length": MAX_NAME_LENGTH},
        )

    refuse_offensive_name(value)

    return refuse_hidden(value).strip()


def bio_too_long() -> PydanticCustomError:
    """The refusal of a bio past the limit: the type the screen reads, with the limit."""
    return PydanticCustomError(
        "string_too_long",
        "A bio passa de {max_length} caracteres.",
        {"max_length": MAX_BIO_LENGTH},
    )


def count_visible(value: str) -> int:
    """How many characters of a text print as something.

    The combining marks, the variation selectors, the combining grapheme joiner and the joiner
    are not counted: alone they print nothing, and after a letter they are not another character.

    Args:
        value (str): the text
    Returns:
        int: the characters that are letters, numbers, punctuation or symbols, fillers apart
    """
    return sum(
        1
        for char in value
        if unicodedata.category(char)[0] in VISIBLE_CATEGORIES and char not in FILLERS
    )


def refuse_empty_name(value: str) -> str:
    """Refuse a name with fewer visible characters than the minimum.

    Args:
        value (str): name already trimmed
    Returns:
        str: the same name
    Raises:
        PydanticCustomError: `no_visible_letter`, the name has fewer than MIN_NAME_LENGTH visible
            characters
    """
    if count_visible(value) < MIN_NAME_LENGTH:
        raise no_visible_letter_error()

    return value


# Trimmed first, then measured: "  " is not a name. The swear word and the hidden character are
# looked for in the text as it came (see `refuse_hidden`).
PlayerName = Annotated[
    str,
    BeforeValidator(refuse_swearing_then_hidden),
    StringConstraints(
        strip_whitespace=True, min_length=MIN_NAME_LENGTH, max_length=MAX_NAME_LENGTH
    ),
    AfterValidator(refuse_empty_name),
    AfterValidator(refuse_name_without_letter),
]


class ShowcaseRequest(ApiModel):
    """One section of the public profile. The key is checked by the service, which
    answers with the `invalid_showcases` reason."""

    key: str
    visible: bool


class CustomizationUpdateRequest(ApiModel):
    """Partial body of the save of the profile: only the fields sent change.

    `null` in a slot, in `emblems`, in `bio` or in `favoriteDecklistId` clears it. In `name`,
    `dimPercent`, `accent`, `motion` and `showcases` there is nothing to clear, so a `null`
    is a 422: they are typed without Optional, and the default (None) only says "not sent".
    The lists are not bounded here on purpose: too many emblems and bad showcases are refused
    by the service with a `reason`.
    """

    name: PlayerName = None
    bio: Optional[str] = None
    background: Optional[int] = None
    border: Optional[int] = None
    frame: Optional[int] = None
    title: Optional[int] = None
    emblems: Optional[list[int]] = None
    dim_percent: int = Field(default=None, ge=0, le=MAX_DIM_PERCENT)
    motion: ProfileMotion = None
    accent: int = Field(default=None, ge=0, le=MAX_ACCENT)
    showcases: list[ShowcaseRequest] = Field(default=None, max_length=16)
    favorite_decklist_id: Optional[int] = None

    @field_validator("bio")
    @classmethod
    def trim_bio(cls, value: Optional[str]) -> Optional[str]:
        """Trim the bio, then hold it to its limit; a blank one becomes None.

        The size comes first, so that the time of what follows never depends on how long the text
        sent is: a text of more than eight times the limit before anything is done to it, then the
        limit itself, on the bio with its line breaks turned into spaces and without the blanks at
        its ends. After that the swear word, then the character that cannot be there (the rule of
        the long texts: a bio may have the direction marks and the joiner of a name in Hebrew or an
        emoji, and a NUL, a bidi override or a row of tags is refused).

        Args:
            value (Optional[str]): bio as it came
        Returns:
            Optional[str]: the trimmed text, None when it is blank
        Raises:
            PydanticCustomError: `string_too_long`, `offensive_name` or `hidden_characters`
            ValueError: the text has no visible character
        """
        if value is None:
            return None

        if len(value) > MAX_BIO_RAW_FACTOR * MAX_BIO_LENGTH:
            raise bio_too_long()

        value = BIO_LINE_BREAKS.sub(" ", value)

        if len(value.strip()) > MAX_BIO_LENGTH:
            raise bio_too_long()

        refuse_offensive_text(value)
        refuse_hidden_text(value)
        value = value.strip()

        if value and count_visible(value) < MIN_BIO_VISIBLE:
            raise ValueError("The bio must have a visible character, or be empty.")

        return value or None
