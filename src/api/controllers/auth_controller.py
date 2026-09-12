"""
@module: auth_controller
"""

from http import HTTPStatus

from api.controllers import auth_controller
from fastapi import APIRouter, HTTPException, Response

from api.schemas.user_request_schemas import UserRequest
from application.services.users_service import UsersService

auth_controller = APIRouter()


@auth_controller.post("/login")
def login_user(request: UserRequest) -> Response:
    """Login user

    Args:
        request (Request): request object
    Returns:
        Response: response object
    Raises:
        HTTPException: 401
    """
    service = UsersService()

    response = service.login_user(
        username=request.username,
        password=request.password,
    )

    if response:
        return Response(status_code=HTTPStatus.OK, content=response, token="Bearer " + response)

    raise HTTPException(
        status_code=HTTPStatus.UNAUTHORIZED, detail="Usuário e senha inválidos."
    )

@auth_controller.post("/logout")
def logout_user() -> Response:
    """Logout user

    Returns:
        Response: response object
    """
    # Implement logout logic here (e.g., invalidate token, clear session, etc.)
    return Response(status_code=HTTPStatus.OK, content="Usuário deslogado com sucesso.")
    