"""
@module: user domain
"""
from typing import Optional

from pydantic import BaseModel, EmailStr


class User(BaseModel):
    """User model class"""

    id: Optional[int] = None
    name: str
    phone: str
    status: bool
    email: EmailStr
    role: Optional[str] = None
    password: Optional[str] = None
