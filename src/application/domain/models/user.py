"""
@module: user domain
"""

from typing import Optional

from pydantic import BaseModel, EmailStr


class User(BaseModel):
    """User model class"""

    id: Optional[int] = None
    name: str # same as username, got it?
    phone: str
    status: bool
    email: EmailStr
    role: Optional[str] = None
    password: Optional[str] = None

    @classmethod
    def from_dict(cls, data: dict):
        """From a dictionary representation of the model class"""
        return cls(
            id=data.get("id"),
            name=data.get("name") or data.get("nome"),
            phone=data.get("phone") or data.get("telefone"),
            status=data.get("status"),
            email=data.get("email"),
            role=data.get("role"),
            password=data.get("password") or data.get("senha"),
        )
