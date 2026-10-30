"""
@module: social profile domain
"""
from typing import Optional

from pydantic import BaseModel

from application.domain.enums.social_provider import SocialProvider


class SocialProfile(BaseModel):
    """What an identity provider says about the person who just signed in"""

    provider: SocialProvider
    subject: str
    email: Optional[str] = None
    email_verified: bool = False
    name: Optional[str] = None
    picture: Optional[str] = None


class SocialCallbackResult(BaseModel):
    """Where the callback sends the browser: exactly one of the three is set"""

    error: Optional[str] = None
    code: Optional[str] = None
    ticket: Optional[str] = None


class SocialSignupInfo(BaseModel):
    """What the "complete your signup" screen shows: the provider profile and a username"""

    profile: SocialProfile
    suggested_username: str
