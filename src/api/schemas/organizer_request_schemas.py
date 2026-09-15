"""
@module: organizer request schemas
"""

from typing import Optional

from pydantic import EmailStr, Field

from api.schemas.common_schemas import ApiModel


class OrganizerRequest(ApiModel):
    """Body used to create the organizer profile of the logged in user.

    Every field is optional: contact data falls back to the user account and
    the plan falls back to the cheapest active one.
    """

    name: Optional[str] = Field(default=None, min_length=3, max_length=255)
    email: Optional[EmailStr] = None
    phone: Optional[str] = Field(default=None, min_length=8, max_length=20)
    plan_id: Optional[int] = Field(default=None, gt=0)


class OrganizerUpdateRequest(ApiModel):
    """Body used to update the contact data of the organizer profile."""

    name: Optional[str] = Field(default=None, min_length=3, max_length=255)
    email: Optional[EmailStr] = None
    phone: Optional[str] = Field(default=None, min_length=8, max_length=20)


class PlanRequest(ApiModel):
    """Body used to change the subscription plan of the organizer."""

    plan_id: int = Field(gt=0)
