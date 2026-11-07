"""
@module: organizer request schemas
"""

from typing import Annotated, Optional

from pydantic import EmailStr, Field

from api.schemas.common_schemas import ApiModel, PUBLIC_NAME


class OrganizerRequest(ApiModel):
    """Body used to create the organizer profile of the logged-in user.

    Every field is optional: contact data falls back to the user account and
    the plan falls back to the cheapest active one.
    """

    name: Optional[Annotated[str, Field(min_length=3, max_length=255), PUBLIC_NAME]] = None
    email: Optional[EmailStr] = None
    phone: Optional[str] = Field(default=None, min_length=8, max_length=20)

class OrganizerUpdateRequest(ApiModel):
    """Body used to update the contact data of the organizer profile."""

    name: Optional[Annotated[str, Field(min_length=3, max_length=255), PUBLIC_NAME]] = None
    email: Optional[EmailStr] = None
    phone: Optional[str] = Field(default=None, min_length=8, max_length=20)
