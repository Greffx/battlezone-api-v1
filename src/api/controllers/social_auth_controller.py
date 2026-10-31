"""
@module: social_auth_controller
"""

from http import HTTPStatus
from typing import Optional

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse

from api.mappers import social_auth_mapper
from api.schemas.social_auth_request_schemas import (
    SocialExchangeRequest,
    SocialSignupInfoRequest,
    SocialSignupRequest,
)
from api.schemas.social_auth_response_schemas import (
    ProvidersResponse,
    SocialSignupInfoResponse,
    TokenResponse,
)
from application.services.social_login_service import SocialLoginService
from utils.config import ApiConfig

social_auth_controller = APIRouter(prefix="/auth", tags=["auth"])

STATE_COOKIE = "bz_oauth_state"
STATE_COOKIE_SECONDS = 600
LOCAL_HOSTS = ("localhost", "127.0.0.1")


@social_auth_controller.get("/providers", response_model=ProvidersResponse)
def get_providers() -> ProvidersResponse:
    """List the social providers that are turned on

    Returns:
        ProvidersResponse: provider names, only the ones with id and secret set
    """
    service = SocialLoginService()

    return social_auth_mapper.to_providers_response(service.providers())


@social_auth_controller.get("/{provider}/start")
def start(provider: str, request: Request) -> RedirectResponse:
    """Send the browser to the provider, keeping the state in a cookie

    Args:
        provider (str): google or discord
        request (Request): http request, where the host comes from
    Returns:
        RedirectResponse: 302 to the authorization page of the provider
    Raises:
        NotFoundException: provider unknown or turned off (404)
    """
    service = SocialLoginService()
    url, state = service.start(provider_name=provider)

    response = RedirectResponse(url, status_code=HTTPStatus.FOUND)
    response.set_cookie(
        STATE_COOKIE,
        state,
        max_age=STATE_COOKIE_SECONDS,
        path="/auth",
        httponly=True,
        secure=request.url.hostname not in LOCAL_HOSTS,
        samesite="lax",
    )

    return response


@social_auth_controller.get("/{provider}/callback")
def callback(
    provider: str,
    request: Request,
    code: Optional[str] = None,
    state: Optional[str] = None,
    error: Optional[str] = None,
) -> RedirectResponse:
    """Where the provider sends the person back; always a 302 to the web app

    Args:
        provider (str): google or discord
        request (Request): http request, where the state cookie comes from
        code (Optional[str]): authorization code
        state (Optional[str]): state the provider echoed
        error (Optional[str]): error the provider reported
    Returns:
        RedirectResponse: 302 to the login, the login-code page or the signup page
    Raises:
        NotFoundException: provider unknown (404)
    """
    service = SocialLoginService()
    result = service.handle_callback(
        provider_name=provider,
        code=code,
        state=state,
        cookie_state=request.cookies.get(STATE_COOKIE),
        error=error,
    )

    response = RedirectResponse(
        social_auth_mapper.to_front_url(result, ApiConfig.app_link()),
        status_code=HTTPStatus.FOUND,
    )
    response.delete_cookie(STATE_COOKIE, path="/auth")

    return response


@social_auth_controller.post("/social/exchange", response_model=TokenResponse)
def exchange(request: SocialExchangeRequest) -> TokenResponse:
    """Trade the one-time code for the session token

    Args:
        request (SocialExchangeRequest): the code
    Returns:
        TokenResponse: session token
    Raises:
        UserException: code unknown, expired or used (400)
    """
    service = SocialLoginService()

    return social_auth_mapper.to_token_response(service.exchange(code=request.code))


@social_auth_controller.post("/social/signup/info", response_model=SocialSignupInfoResponse)
def get_signup_info(request: SocialSignupInfoRequest) -> SocialSignupInfoResponse:
    """What the "complete your signup" screen shows

    Args:
        request (SocialSignupInfoRequest): ticket from the request body
    Returns:
        SocialSignupInfoResponse: provider profile and suggested username
    Raises:
        UserException: ticket invalid or expired (400)
    """
    service = SocialLoginService()

    return social_auth_mapper.to_signup_info_response(
        service.get_signup_info(ticket=request.ticket)
    )


@social_auth_controller.post(
    "/social/signup", response_model=TokenResponse, status_code=HTTPStatus.CREATED
)
def post_signup(request: SocialSignupRequest) -> TokenResponse:
    """Create the account of a first-time social sign-in

    Args:
        request (SocialSignupRequest): ticket, username, phone and account type
    Returns:
        TokenResponse: session token
    Raises:
        UserException: ticket invalid or expired (400)
        ConflictException: account already created (409)
    """
    service = SocialLoginService()
    token = service.complete_signup(
        ticket=request.ticket,
        username=request.username,
        phone=request.phone,
        account_type=request.account_type,
    )

    return social_auth_mapper.to_token_response(token)
