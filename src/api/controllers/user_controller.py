"""
@module: user_controller
"""
from email.utils import unquote
from http import HTTPStatus

from fastapi import APIRouter, HTTPException, Response

from api.schemas.user_request_schemas import ResendVerificationRequest, UserRequest
from application.services.users_service import UsersService

user_controller = APIRouter()


@user_controller.post("/users")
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
    )

    return Response(status_code=HTTPStatus.CREATED)


@user_controller.get("/users/verify")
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
        status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Erro interno do servidor"
    )


@user_controller.delete("/users/{email}/deactivate")
def delete_user(email: str) -> Response:
    """Logical delete user

    Args:
        email (str): user email
    Returns:
        bool: true or false
    """
    service = UsersService()

    service.delete_user(email=unquote(email))

    return Response(status_code=HTTPStatus.NO_CONTENT)


@user_controller.post("/users/resend-verification", status_code=HTTPStatus.NO_CONTENT)
def resend_verification(request: ResendVerificationRequest) -> Response:
    """Reenvia o link de confirmacao de email

    Responde 204 em qualquer caso, inclusive para email sem cadastro ou ja
    confirmado, para nao revelar quem tem conta na plataforma.

    Args:
        request (ResendVerificationRequest): email do destinatario
    Returns:
        Response: resposta vazia 204
    """
    service = UsersService()
    service.resend_verification_email(email=request.email)

    return Response(status_code=HTTPStatus.NO_CONTENT)
