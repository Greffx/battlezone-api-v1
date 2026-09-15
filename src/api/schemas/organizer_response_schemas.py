"""
@module: organizer response schemas
"""

from typing import Optional

from pydantic import EmailStr

from api.schemas.common_schemas import ApiModel
from api.schemas.plan_response_schemas import PlanResponse


class OrganizerResponse(ApiModel):
    """Organizer profile as returned by the API, with its plan."""

    id: int
    name: str
    email: EmailStr
    phone: Optional[str] = None
    plan: PlanResponse
