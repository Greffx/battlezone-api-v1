from typing import Optional

from pydantic import BaseModel, EmailStr


class User(BaseModel):
    """User model class"""

    id: int
    name: str
    phone: str
    role: str
    password: Optional[str] = None
    email: EmailStr
    status: bool
