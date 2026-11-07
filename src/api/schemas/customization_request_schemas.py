"""
@module: customization request schemas
"""

import unicodedata
from typing import Annotated, Optional

from pydantic import AfterValidator, BeforeValidator, Field, StringConstraints, field_validator

from api.schemas.common_schemas import (
    ApiModel,
    hidden_characters_error,
    no_visible_letter_error,
    refuse_name_without_letter,
    refuse_offensive_name,
    refuse_offensive_text,
)
from api.schemas.decklist_request_schemas import refuse_control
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

    Args:
        value (object): the value of the field; anything that is not text is left to the type
    Returns:
        object: the same value
    Raises:
        PydanticCustomError: `offensive_name`
        PydanticCustomError: `hidden_characters`
    """
    if isinstance(value, str):
        refuse_offensive_name(value)

    return refuse_hidden(value)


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

        Args:
            value (Optional[str]): bio as it came
        Returns:
            Optional[str]: the trimmed text, None when it is blank
        Raises:
            ValueError: the trimmed text is longer than the limit, or has no visible character
        """
        if value is None:
            return None

        refuse_hidden(value)
        refuse_offensive_text(value)
        value = value.strip()

        if len(value) > MAX_BIO_LENGTH:
            raise ValueError(f"The bio must have at most {MAX_BIO_LENGTH} characters.")

        value = refuse_control(value)

        if value and count_visible(value) < MIN_BIO_VISIBLE:
            raise ValueError("The bio must have a visible character, or be empty.")

        return value or None
