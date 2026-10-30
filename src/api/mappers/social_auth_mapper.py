"""
@module: social auth mapper

Translates the social sign-in results into response DTOs and front-end addresses.
"""
from urllib.parse import urlencode

from api.schemas.social_auth_response_schemas import (
    ProvidersResponse,
    SocialSignupInfoResponse,
    TokenResponse,
)
from application.domain.models.social_profile import SocialCallbackResult, SocialSignupInfo


def to_providers_response(providers: list) -> ProvidersResponse:
    """Map the names of the turned-on providers to the response DTO.

    Args:
        providers (list): provider names
    Returns:
        ProvidersResponse: providers as exposed by the API
    """
    return ProvidersResponse(providers=providers)


def to_signup_info_response(info: SocialSignupInfo) -> SocialSignupInfoResponse:
    """Map the signup info to the response DTO.

    Args:
        info (SocialSignupInfo): provider profile and suggested username
    Returns:
        SocialSignupInfoResponse: info as exposed by the API
    """
    return SocialSignupInfoResponse(
        provider=info.profile.provider.value,
        email=info.profile.email,
        name=info.profile.name,
        picture=info.profile.picture,
        suggested_username=info.suggested_username,
    )


def to_token_response(token: str) -> TokenResponse:
    """Wrap a session token in the body /login answers.

    Args:
        token (str): session token
    Returns:
        TokenResponse: token and its type
    """
    return TokenResponse(token=token)


def to_front_url(result: SocialCallbackResult, app_link: str) -> str:
    """Address of the web app the callback sends the browser to.

    The session token is never part of it: only a login code that is spent once,
    a signup ticket, or the key of an error the login screen can write.

    Args:
        result (SocialCallbackResult): what the callback decided
        app_link (str): base address of the web app
    Returns:
        str: absolute address
    """
    base = app_link.rstrip("/")

    if result.code:
        return base + "/entrar/social?" + urlencode({"code": result.code})

    if result.ticket:
        return base + "/completar-cadastro?" + urlencode({"ticket": result.ticket})

    return base + "/login?" + urlencode({"erroSocial": result.error})
