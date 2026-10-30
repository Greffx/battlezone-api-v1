"""
@module: social provider enums
"""
from enum import StrEnum


class SocialProvider(StrEnum):
    """The identity providers a person can sign in with"""

    GOOGLE = "google"
    DISCORD = "discord"
