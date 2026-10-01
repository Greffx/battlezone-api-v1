"""
@module: organizer domain
"""

from typing import Optional

from pydantic import BaseModel, EmailStr


class Organizer(BaseModel):
    """Organizer profile used to manage companies."""

    id: Optional[int] = None
    user_id: int
    name: str
    email: EmailStr
    phone: Optional[str] = None
    role: Optional[str] = None
