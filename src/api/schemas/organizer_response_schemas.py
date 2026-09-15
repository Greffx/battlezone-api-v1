"""
@module: organizer response schemas
"""

from typing import Optional

from pydantic import EmailStr

from api.schemas.common_schemas import ApiModel
from application.domain.enums.plans import Plan


class OrganizerResponse(ApiModel):
    """Organizer profile as returned by the API."""

    id: int
    name: str
    email: EmailStr
    phone: Optional[str] = None
    plan: Plan
    company_limit: Optional[int] = None
