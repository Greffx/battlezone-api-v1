"""
@module: user_controller
"""
from http import HTTPStatus

from fastapi import APIRouter, HTTPException, Response, Depends

from api.schemas.user_request_schemas import ResendVerificationRequest, UserRequest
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
    """Logical delete of the logged-in user's account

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
