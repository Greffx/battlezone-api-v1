"""
@module: user request
"""
from typing import Optional

from pydantic import Field, BaseModel, EmailStr


class UserRequest(BaseModel):
    """User request model"""

    username: str = Field(min_length=5, max_length=100)
    password: str = Field(min_length=8)
    phone: str = Field(min_length=8)
    email: EmailStr

class UserLoginRequest(BaseModel):
    """User login request model"""

    email: Optional[str] = None
    username: Optional[str] = None
    password: Optional[str] = None


class ResendVerificationRequest(BaseModel):
    """Pedido de reenvio do link de confirmacao de email"""

    email: EmailStr
