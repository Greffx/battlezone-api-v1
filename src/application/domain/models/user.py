"""
@module: user domain
"""
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, EmailStr


class User(BaseModel):
    """User model class"""

    id: Optional[int] = None
    name: str # same as username, got it?
    phone: str
    status: bool
    email: EmailStr
    password: Optional[str] = None
    deleted_at: Optional[datetime] = None
