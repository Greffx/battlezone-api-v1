"""
@module: social profile domain
"""
from typing import Optional

from pydantic import BaseModel, EmailStr, Field, field_validator

from application.domain.enums.social_provider import SocialProvider


class SocialProfile(BaseModel):
    """What an identity provider says about the person who just signed in"""

    provider: SocialProvider
    subject: str = Field(min_length=1, max_length=255)
    email: Optional[EmailStr] = Field(default=None, max_length=255)
    email_verified: bool = False
    name: Optional[str] = None
    picture: Optional[str] = None

    @field_validator("name", mode="before")
    @classmethod
    def truncate_name(cls, name: Optional[str]) -> Optional[str]:
        """Keep the provider name within the signup screen's 100 characters.

        Args:
            name (Optional[str]): name supplied by the identity provider
        Returns:
            Optional[str]: name capped at 100 characters, or None
        """
        return name[:100] if isinstance(name, str) else name


class SocialCallbackResult(BaseModel):
    """Where the callback sends the browser: exactly one of the three is set"""

    error: Optional[str] = None
    code: Optional[str] = None
    ticket: Optional[str] = None


class SocialSignupInfo(BaseModel):
    """What the "complete your signup" screen shows: the provider profile and a username"""

    profile: SocialProfile
    suggested_username: str
