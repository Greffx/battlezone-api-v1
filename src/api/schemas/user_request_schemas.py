"""
@module: user request
"""
from typing import Annotated, Optional

from pydantic import Field, BaseModel, EmailStr

from api.schemas.common_schemas import ApiModel, NO_OFFENSIVE_TERMS
from application.domain.enums.account_type import AccountType


class UserRequest(ApiModel):
    """Body of the signup, carrying what the account is being created as.

    `accountType` is the first thing the signup screen asks, and it is what
    decides whether the account is born with a player profile. It is optional
    on purpose: a client that does not send it signs up exactly as before,
    with no profile at all, and the first registration creates the player
    profile the way it always has. Defaulting it to `player` instead would
    brand every account created by an older client as a player, and a player
    account can never become an organizer — the onboarding refuses it, since
    the two profiles are mutually exclusive.
    """

    username: Annotated[str, NO_OFFENSIVE_TERMS] = Field(min_length=5, max_length=100)
    password: str = Field(min_length=8)
    phone: str = Field(min_length=8)
    email: EmailStr
    account_type: Optional[AccountType] = None

class UserLoginRequest(ApiModel):
    """User login request model"""

    email: Optional[str] = None
    username: Optional[str] = None
    password: Optional[str] = None
    captcha_token: Optional[str] = None


class ResendVerificationRequest(BaseModel):
    """Request to resend the email confirmation link"""

    email: EmailStr


class ForgotPasswordRequest(ApiModel):
    """Request for the password reset link. The captcha is off without a secret key."""

    email: EmailStr
    captcha_token: Optional[str] = None


class ResetPasswordRequest(ApiModel):
    """Request to choose a new password with the token of the reset link"""

    token: str
    password: str = Field(min_length=8)
