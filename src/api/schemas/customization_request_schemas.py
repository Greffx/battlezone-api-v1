"""
@module: customization request schemas
"""

from typing import Annotated, Optional

from pydantic import AfterValidator, Field, StringConstraints, field_validator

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

# Trimmed first, then measured: "  " is not a name.
PlayerName = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=MIN_NAME_LENGTH, max_length=MAX_NAME_LENGTH
    ),
    AfterValidator(refuse_control),
]


class ShowcaseRequest(ApiModel):
    """One section of the public profile. The key is checked by the service, which
    answers with the `invalid_showcases` reason."""

    key: str
    visible: bool


class CustomizationUpdateRequest(ApiModel):
    """Partial body of the save of the profile: only the fields sent change.

    `null` in a slot unequips it. The lists are not bounded here on purpose: too many
    emblems and bad showcases are refused by the service with a `reason`.
    """

    name: Optional[PlayerName] = None
    bio: Optional[str] = None
    background: Optional[int] = None
    border: Optional[int] = None
    frame: Optional[int] = None
    title: Optional[int] = None
    emblems: Optional[list[int]] = None
    dim_percent: Optional[int] = Field(default=None, ge=0, le=MAX_DIM_PERCENT)
    motion: Optional[ProfileMotion] = None
    accent: Optional[int] = Field(default=None, ge=0, le=MAX_ACCENT)
    showcases: Optional[list[ShowcaseRequest]] = Field(default=None, max_length=16)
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

        value = value.strip()

        if len(value) > MAX_BIO_LENGTH:
            raise ValueError(f"The bio must have at most {MAX_BIO_LENGTH} characters.")

        return refuse_control(value) or None
