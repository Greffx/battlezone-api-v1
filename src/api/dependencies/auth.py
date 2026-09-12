"""
@module: auth dependency
"""

import logging
from typing import Optional

import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from application.domain.enums.token_types import TokenType
from application.domain.models.user import User
from infrastructure.repositories.users_repository import UsersRepository
from utils.config import ApiConfig
from utils.exceptions.common_exceptions import UnauthorizedException

logger = logging.getLogger(__name__)

bearer_scheme = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
) -> User:
    """Resolve the logged in user from the Authorization header.

    Only access tokens are accepted here. An email verification token carries
    a different purpose and must not work as a credential.

    Args:
        credentials (Optional[HTTPAuthorizationCredentials]): bearer credentials
    Returns:
        User: user that owns the token
    Raises:
        UnauthorizedException: token missing, invalid, expired, of the wrong
            type, or belonging to an account that cannot sign in
    """
    if credentials is None:
        raise UnauthorizedException("Token de acesso não informado.")

    try:
        payload = jwt.decode(
            credentials.credentials, ApiConfig.jwt_secret_key(), algorithms=["HS256"]
        )
    except jwt.ExpiredSignatureError as exc:
        raise UnauthorizedException("Token expirado.") from exc
    except jwt.InvalidTokenError as exc:
        raise UnauthorizedException("Token inválido.") from exc

    if payload.get("type") != TokenType.ACCESS:
        logger.warning("Token with wrong purpose used as credential.")
        raise UnauthorizedException("Este token não é válido para acessar a API.")

    user = UsersRepository().get_by_email(email=payload.get("sub"))

    if not user:
        raise UnauthorizedException("Usuário não encontrado.")

    if not user.status:
        raise UnauthorizedException("Email não confirmado.")

    return user
