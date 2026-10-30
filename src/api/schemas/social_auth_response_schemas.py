"""
@module: social auth response schemas
"""
from typing import Optional

from pydantic import BaseModel

from api.schemas.common_schemas import ApiModel


class ProvidersResponse(BaseModel):
    """The social providers that are turned on"""

    providers: list[str]


class SocialSignupInfoResponse(ApiModel):
    """What the "complete your signup" screen shows"""

    provider: str
    email: str
    name: Optional[str] = None
    picture: Optional[str] = None
    suggested_username: str


class TokenResponse(BaseModel):
    """Session token, the same body /login answers"""

    token: str
    token_type: str = "bearer"
