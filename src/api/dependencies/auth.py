"""
@module: auth dependency
"""

import logging
from typing import Optional

import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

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

    Args:
        credentials (Optional[HTTPAuthorizationCredentials]): bearer credentials
    Returns:
        User: user that owns the token
    Raises:
        UnauthorizedException: token missing, invalid, expired, or belonging
            to an account that cannot sign in
    """
    if credentials is None:
        raise UnauthorizedException("Missing bearer token.")

    try:
        payload = jwt.decode(
            credentials.credentials, ApiConfig.jwt_secret_key(), algorithms=["HS256"]
        )
    except jwt.ExpiredSignatureError as exc:
        raise UnauthorizedException("Expired token.") from exc
    except jwt.InvalidTokenError as exc:
        raise UnauthorizedException("Invalid token.") from exc

    user = UsersRepository().get_by_email(email=payload.get("sub"))

    if not user:
        raise UnauthorizedException("User not found.")

    if not user.status:
        raise UnauthorizedException("Email not verified.")

    return user
