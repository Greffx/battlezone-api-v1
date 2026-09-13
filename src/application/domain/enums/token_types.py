"""
@module: token types enums
"""

from enum import StrEnum


class TokenType(StrEnum):
    """Purpose of a JWT issued by the API.

    Keeping the purposes apart prevents an email confirmation link from
    working as an access credential, and vice versa.
    """

    ACCESS = "access"
    EMAIL_VERIFICATION = "email_verification"
