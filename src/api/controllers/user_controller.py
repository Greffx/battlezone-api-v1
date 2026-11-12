"""
@module: user_controller
"""
from http import HTTPStatus

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response, Depends

from api.schemas.user_request_schemas import (
    ForgotPasswordRequest,
    ResendVerificationRequest,
    ResetPasswordRequest,
    UserRequest,
)
from api.validation.client_ip import client_ip
from api.validation.user_auth import get_current_user
from application.domain.models.user import User
from application.services.users_service import UsersService

user_controller = APIRouter(prefix="/users", tags=["users"])


@user_controller.post("")
def post_user(request: UserRequest) -> Response:
    """Post new user

    Args:
        request (Request): request object
    Returns:
        Response: response object
    """
    service = UsersService()

    service.create_user(
        username=request.username,
        password=request.password,
        phone=request.phone,
        email=request.email,
        account_type=request.account_type,
    )

    return Response(status_code=HTTPStatus.CREATED)


@user_controller.get("/verify")
def verify_user_email(token: str) -> Response:
    """Verify email by jwt token

    Args:
        token (str): jwt token
    Returns:
        Response: response object
    Raises:
        HTTPException: 401
    """
    service = UsersService()

    response = service.verify_user_email(token)

    if response:
        return Response(status_code=HTTPStatus.OK)

    #todo: alterar
    raise HTTPException(
        status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Internal Server Error"
    )


@user_controller.delete("/me", status_code=HTTPStatus.NO_CONTENT)
def logical_delete_user(user: User = Depends(get_current_user)) -> Response:
    """Delete the logged-in user's account, anonymizing the personal data

    The account is marked deleted and its name, email, phone, player contact
    and social logins are wiped. It cannot be undone; the same email can sign
    up again as a new account.

    Args:
        user (User): logged-in user (from the bearer token)
    Returns:
        Response: empty 204 response
    """
    service = UsersService()
    service.delete_user(user=user)

    return Response(status_code=HTTPStatus.NO_CONTENT)


@user_controller.post("/resend-verification", status_code=HTTPStatus.NO_CONTENT)
def resend_verification(request: ResendVerificationRequest) -> Response:
    """Resend the email confirmation link

    Answers 204 in every case, including unknown or already confirmed emails,
    so the endpoint never reveals who has an account.

    Args:
        request (ResendVerificationRequest): recipient email
    Returns:
        Response: empty 204 response
    """
    service = UsersService()
    service.resend_verification_email(email=request.email)

    return Response(status_code=HTTPStatus.NO_CONTENT)


@user_controller.post("/forgot-password", status_code=HTTPStatus.NO_CONTENT)
def forgot_password(
    request: ForgotPasswordRequest,
    http_request: Request,
    background_tasks: BackgroundTasks,
) -> Response:
    """Send the password reset link

    The captcha is checked first. After that the answer is 204 in every case,
    and the lookup and the sending happen after the response, so neither the
    answer nor its time tells whether the account exists.

    Args:
        request (ForgotPasswordRequest): email and captcha token
        http_request (Request): http request, where the client IP comes from
        background_tasks (BackgroundTasks): runs the sending after the response
    Returns:
        Response: empty 204 response
    """
    service = UsersService()
    service.verify_captcha(
        captcha_token=request.captcha_token, remote_ip=client_ip(http_request)
    )
    background_tasks.add_task(service.send_password_reset_email, email=request.email)

    return Response(status_code=HTTPStatus.NO_CONTENT)


@user_controller.post("/reset-password", status_code=HTTPStatus.NO_CONTENT)
def reset_password(request: ResetPasswordRequest) -> Response:
    """Set a new password with the token of the reset link

    Args:
        request (ResetPasswordRequest): token of the link and the new password
    Returns:
        Response: empty 204 response
    """
    service = UsersService()
    service.reset_password(token=request.token, password=request.password)

    return Response(status_code=HTTPStatus.NO_CONTENT)
