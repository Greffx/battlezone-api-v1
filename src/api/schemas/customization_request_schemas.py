"""
@module: customization request schemas
"""

import unicodedata
from typing import Annotated, Optional

from pydantic import AfterValidator, BeforeValidator, Field, StringConstraints, field_validator

from api.schemas.common_schemas import ApiModel, refuse_offensive_name
from api.schemas.decklist_request_schemas import refuse_control
from application.domain.enums.profile_motion import ProfileMotion
from application.domain.moderation.invisible_characters import FILLER_CODE_POINTS
from application.domain.models.player_customization import (
    MAX_ACCENT,
    MAX_BIO_LENGTH,
    MAX_DIM_PERCENT,
    MAX_NAME_LENGTH,
    MIN_NAME_LENGTH,
)

# What prints as nothing or bends the text around it is found by the Unicode category, not by a
# list of ranges: Cc (controls, the C1 ones too), Cf (zero width, soft hyphen, bidi, BOM, the
# tags), Zl and Zp (line and paragraph separators). The zero width joiner is a Cf as well, but
# the compound emojis are built with it, so it is the one exception.
HIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp"})
ZERO_WIDTH_JOINER = chr(0x200D)
# A character counts as visible when it is a letter, a number, a punctuation or a symbol. These
# are letters that print as blank (the Hangul and Khmer fillers) or a symbol that is all dots
# off (the braille blank), so they do not count.
VISIBLE_CATEGORIES = frozenset({"L", "N", "P", "S"})
FILLERS = frozenset(chr(code) for code in FILLER_CODE_POINTS)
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
        ValueError: the text has a character of the category Cc, Cf (but the joiner), Zl or Zp
    """
    if not isinstance(value, str):
        return value

    for char in value:
        if char != ZERO_WIDTH_JOINER and unicodedata.category(char) in HIDDEN_CATEGORIES:
            raise ValueError("The text has an invisible or text-direction character.")

    return value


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
        ValueError: the name has fewer than MIN_NAME_LENGTH visible characters
    """
    if count_visible(value) < MIN_NAME_LENGTH:
        raise ValueError(f"The name must have at least {MIN_NAME_LENGTH} visible characters.")

    return value


# Trimmed first, then measured: "  " is not a name.
PlayerName = Annotated[
    str,
    BeforeValidator(refuse_hidden),
    StringConstraints(
        strip_whitespace=True, min_length=MIN_NAME_LENGTH, max_length=MAX_NAME_LENGTH
    ),
    AfterValidator(refuse_control),
    AfterValidator(refuse_empty_name),
    AfterValidator(refuse_offensive_name),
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
        value = value.strip()

        if len(value) > MAX_BIO_LENGTH:
            raise ValueError(f"The bio must have at most {MAX_BIO_LENGTH} characters.")

        value = refuse_control(value)

        if value and count_visible(value) < MIN_BIO_VISIBLE:
            raise ValueError("The bio must have a visible character, or be empty.")

        return value or None
