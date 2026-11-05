"""
@module: customization request schemas
"""

from typing import Annotated, Optional

from pydantic import AfterValidator, BeforeValidator, Field, StringConstraints, field_validator

from api.schemas.common_schemas import ApiModel
from api.schemas.decklist_request_schemas import refuse_control
from application.domain.enums.profile_motion import ProfileMotion
from application.domain.models.player_customization import (
    MAX_ACCENT,
    MAX_BIO_LENGTH,
    MAX_DIM_PERCENT,
    MAX_NAME_LENGTH,
    MIN_NAME_LENGTH,
)

# What prints as nothing or bends the text around it: the C1 controls, the line and paragraph
# separators, the zero-width characters, the bidi overrides and isolates, and the BOM. The zero
# width joiner (U+200D) is not here: the compound emojis are built with it.
INVISIBLE_RANGES = (
    (0x7F, 0x9F),  # DEL and the C1 controls
    (0x200B, 0x200C),  # zero width space and non-joiner
    (0x200E, 0x200F),  # left-to-right and right-to-left marks
    (0x2028, 0x202E),  # line and paragraph separators, bidi embeddings and overrides
    (0x2060, 0x2060),  # word joiner
    (0x2066, 0x2069),  # bidi isolates
    (0xFEFF, 0xFEFF),  # byte order mark
)
ZERO_WIDTH_JOINER = chr(0x200D)


def refuse_hidden(value: object) -> object:
    """Refuse a text with an invisible or text-direction character.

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
        ValueError: the text has one of those characters
    """
    if not isinstance(value, str):
        return value

    if any(low <= ord(char) <= high for char in value for low, high in INVISIBLE_RANGES):
        raise ValueError("The text has an invisible or text-direction character.")

    return value


def refuse_empty_name(value: str) -> str:
    """Refuse a name that, without the joiners, has fewer characters than the minimum.

    Args:
        value (str): name already trimmed
    Returns:
        str: the same name
    Raises:
        ValueError: the name is too short once the zero width joiners are not counted
    """
    if len(value.replace(ZERO_WIDTH_JOINER, "")) < MIN_NAME_LENGTH:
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
            ValueError: the trimmed text is longer than the limit
        """
        if value is None:
            return None

        refuse_hidden(value)
        value = value.strip()

        if len(value) > MAX_BIO_LENGTH:
            raise ValueError(f"The bio must have at most {MAX_BIO_LENGTH} characters.")

        return refuse_control(value) or None
