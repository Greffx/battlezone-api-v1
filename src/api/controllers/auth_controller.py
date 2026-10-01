"""
@module: auth_controller
"""

from http import HTTPStatus

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse

from api.schemas.user_request_schemas import UserLoginRequest
from application.services.users_service import UsersService
from utils.exceptions.common_exceptions import UserException

auth_controller = APIRouter()


@auth_controller.post("/login")
def login(request: UserLoginRequest) -> JSONResponse:
    """Login user

    Args:
        request (Request): request object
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
        )

        return JSONResponse(
            status_code=HTTPStatus.OK, content={"token": token, "token_type": "bearer"}
        )
    #todo: criar exc general handler
    except UserException as exc:
        raise HTTPException(
            status_code=HTTPStatus.UNAUTHORIZED,
            detail="Invalid email/username or password",
        ) from exc
