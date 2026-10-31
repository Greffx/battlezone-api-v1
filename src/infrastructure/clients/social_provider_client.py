"""
@module: social provider client
"""

import logging
from typing import Optional
from urllib.parse import urlencode

import httpx

from application.domain.enums.social_provider import SocialProvider
from application.domain.models.social_profile import SocialProfile
from utils.config import ApiConfig
from utils.exceptions.common_exceptions import ExternalServiceException

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT_SECONDS = 10
USER_AGENT = "BattleZone (https://battlezone.net.br, 1.0)"

_ENDPOINTS = {
    SocialProvider.GOOGLE: {
        "authorize": "https://accounts.google.com/o/oauth2/v2/auth",
        "token": "https://oauth2.googleapis.com/token",
        "profile": "https://openidconnect.googleapis.com/v1/userinfo",
        "scope": "openid email profile",
    },
    SocialProvider.DISCORD: {
        "authorize": "https://discord.com/oauth2/authorize",
        "token": "https://discord.com/api/oauth2/token",
        "profile": "https://discord.com/api/users/@me",
        "scope": "identify email",
    },
}


class SocialProviderClient:
    """OAuth 2.0 client of Google and Discord, the sign-in with a social account"""

    @staticmethod
    def _credentials(provider: SocialProvider) -> tuple:
        """Client id and secret of a provider, from the environment

        Args:
            provider (SocialProvider): provider
        Returns:
            tuple: (client id, client secret), either one None when not set
        """
        if provider == SocialProvider.GOOGLE:
            return ApiConfig.google_client_id(), ApiConfig.google_client_secret()

        return ApiConfig.discord_client_id(), ApiConfig.discord_client_secret()

    @staticmethod
    def enabled_providers() -> list:
        """The providers that have both the client id and the secret set

        A provider missing either variable is off: the screens only offer the
        buttons that can work.

        Returns:
            list: SocialProvider values, in the order google, discord
        """
        return [
            provider
            for provider in SocialProvider
            if all(SocialProviderClient._credentials(provider))
        ]

    @staticmethod
    def redirect_uri(provider: SocialProvider) -> str:
        """Address the provider sends the person back to, registered on its panel

        Args:
            provider (SocialProvider): provider
        Returns:
            str: absolute address of GET /auth/<provider>/callback
        """
        return f"{ApiConfig.api_public_url()}/auth/{provider.value}/callback"

    @staticmethod
    def authorization_url(provider: SocialProvider, state: str) -> str:
        """Page of the provider where the person allows the sign-in

        Args:
            provider (SocialProvider): provider
            state (str): random value that ties the return to this browser
        Returns:
            str: address to redirect the browser to
        """
        client_id, _ = SocialProviderClient._credentials(provider)
        endpoints = _ENDPOINTS[provider]
        query = urlencode(
            {
                "client_id": client_id,
                "redirect_uri": SocialProviderClient.redirect_uri(provider),
                "response_type": "code",
                "scope": endpoints["scope"],
                "state": state,
            }
        )

        return endpoints["authorize"] + "?" + query

    @staticmethod
    def fetch_profile(provider: SocialProvider, code: str) -> SocialProfile:
        """Trade the code of the callback for the profile of the person

        The profile is read straight from the provider over TLS with the token
        it just issued, so what comes back is known to come from the provider.
        Secrets, codes and tokens are never logged: only the error class is.

        Args:
            provider (SocialProvider): provider
            code (str): authorization code of the callback
        Returns:
            SocialProfile: what the provider says about the person
        Raises:
            ExternalServiceException: network failure or an answer we cannot use (503)
        """
        endpoints = _ENDPOINTS[provider]
        client_id, client_secret = SocialProviderClient._credentials(provider)
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}

        try:
            token_response = httpx.post(
                endpoints["token"],
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": SocialProviderClient.redirect_uri(provider),
                    "client_id": client_id,
                    "client_secret": client_secret,
                },
                headers=headers,
                timeout=REQUEST_TIMEOUT_SECONDS,
            )
            token_response.raise_for_status()
            access_token = token_response.json()["access_token"]

            profile_response = httpx.get(
                endpoints["profile"],
                headers={**headers, "Authorization": f"Bearer {access_token}"},
                timeout=REQUEST_TIMEOUT_SECONDS,
            )
            profile_response.raise_for_status()

            return SocialProviderClient._to_profile(provider, profile_response.json())
        except (httpx.HTTPError, ValueError, AttributeError, KeyError, TypeError) as exc:
            logger.error("%s sign-in failed: %s", provider.value, type(exc).__name__)
            raise ExternalServiceException(
                "Could not read the account from the identity provider."
            ) from exc

    @staticmethod
    def _to_profile(provider: SocialProvider, body: dict) -> SocialProfile:
        """Read the profile of the person out of the answer of the provider

        Args:
            provider (SocialProvider): provider
            body (dict): JSON of the userinfo (Google) or /users/@me (Discord)
        Returns:
            SocialProfile: the profile
        Raises:
            ValueError: the answer has no account id
        """
        if provider == SocialProvider.GOOGLE:
            subject = body.get("sub") or body.get("id")
            verified = body.get("email_verified") is True or body.get("email_verified") == "true"
            name = body.get("name")
            picture = body.get("picture")
        else:
            subject = body.get("id")
            verified = body.get("verified") is True
            name = body.get("global_name") or body.get("username")
            picture = SocialProviderClient._discord_avatar(subject, body.get("avatar"))

        if not subject:
            raise ValueError("no account id")

        return SocialProfile(
            provider=provider,
            subject=str(subject),
            email=body.get("email") or None,
            email_verified=verified,
            name=name,
            picture=picture,
        )

    @staticmethod
    def _discord_avatar(user_id: Optional[str], avatar: Optional[str]) -> Optional[str]:
        """Address of the Discord avatar, None when the person has none

        Args:
            user_id (Optional[str]): Discord id
            avatar (Optional[str]): avatar hash
        Returns:
            Optional[str]: image address
        """
        if not user_id or not avatar:
            return None

        return f"https://cdn.discordapp.com/avatars/{user_id}/{avatar}.png"
