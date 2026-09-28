"""
@module: organizer response schemas
"""

from typing import Optional

from pydantic import EmailStr

from api.schemas.common_schemas import ApiModel


class OrganizerResponse(ApiModel):
    """Organizer profile as returned by the API, with its plan."""

    id: Optional[int] = None
    name: str
    email: EmailStr
    phone: Optional[str] = None
