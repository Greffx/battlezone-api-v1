"""
@module: organizer request
"""

from typing import Optional

from pydantic import EmailStr, Field

from api.schemas.common_schemas import ApiModel
from application.domain.enums.planos import Plano


class OrganizerRequest(ApiModel):
    """Body used to create the organizer profile of the logged in user.

    Every field is optional: what is left out falls back to the data already
    on the user account.
    """

    name: Optional[str] = Field(default=None, min_length=3, max_length=255)
    email: Optional[EmailStr] = None
    phone: Optional[str] = Field(default=None, min_length=8, max_length=20)
    plan: Plano = Plano.NORMAL


class OrganizerUpdateRequest(ApiModel):
    """Body used to update the contact data of the organizer profile."""

    name: Optional[str] = Field(default=None, min_length=3, max_length=255)
    email: Optional[EmailStr] = None
    phone: Optional[str] = Field(default=None, min_length=8, max_length=20)


class PlanRequest(ApiModel):
    """Body used to change the subscription plan of the organizer."""

    plan: Plano


class OrganizerResponse(ApiModel):
    """Organizer profile as returned by the API."""

    id: int
    name: str
    email: EmailStr
    phone: Optional[str] = None
    plan: Plano
    company_limit: Optional[int] = None
