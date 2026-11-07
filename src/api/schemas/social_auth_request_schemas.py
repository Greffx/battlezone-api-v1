"""
@module: social auth request schemas
"""
from typing import Annotated

from pydantic import Field

from api.schemas.common_schemas import ApiModel, NO_OFFENSIVE_TERMS
from application.domain.enums.account_type import AccountType


class SocialExchangeRequest(ApiModel):
    """Body that trades the one-time code of the callback for a session token"""

    code: str


class SocialSignupInfoRequest(ApiModel):
    """Body used to read signup details without putting the ticket in a URL"""

    ticket: str


class SocialSignupRequest(ApiModel):
    """Body that completes the signup of a first-time social sign-in

    Same rules as the e-mail signup, except that the account type is required
    (there is no older client to stay compatible with) and the phone has the
    20 characters the column holds.
    """

    ticket: str
    username: Annotated[str, NO_OFFENSIVE_TERMS] = Field(min_length=5, max_length=100)
    phone: str = Field(min_length=8, max_length=20)
    account_type: AccountType
