"""
@module: user request
"""

from pydantic import Field, BaseModel, EmailStr


class UserRequest(BaseModel):
    """User request model"""

    username: str = Field(min_length=5, max_length=100)
    password: str = Field(min_length=8)
    phone: str = Field(min_length=8)
    role: str
    email: EmailStr
