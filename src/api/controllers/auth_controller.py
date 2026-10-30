"""
@module: auth_controller
"""

from http import HTTPStatus

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from api.schemas.user_request_schemas import UserLoginRequest
from api.validation.client_ip import client_ip
from application.services.users_service import UsersService
from utils.exceptions.common_exceptions import UserException

auth_controller = APIRouter()


@auth_controller.post("/login")
def login(request: UserLoginRequest, http_request: Request) -> JSONResponse:
    """Login user

    Args:
        request (UserLoginRequest): login body
        http_request (Request): http request, where the client IP comes from
    Returns:
        Response: response object
    Raises:
        HTTPException: 401 if user is not authenticated
    """
    # TODO: no futuro linkar a as excs ao general handler na main, remover esses try/catch
    try:
        service = UsersService()

        token = service.user_login(
            email=request.email,
            username=request.username,
            password=request.password,
            captcha_token=request.captcha_token,
            remote_ip=client_ip(http_request),
        )

        return JSONResponse(
            status_code=HTTPStatus.OK, content={"token": token, "token_type": "bearer"}
        )
    #todo: criar exc general handler
    except UserException as exc:
        raise HTTPException(
            status_code=HTTPStatus.UNAUTHORIZED,
            detail="E-mail, usuário ou senha incorretos.",
        ) from exc
