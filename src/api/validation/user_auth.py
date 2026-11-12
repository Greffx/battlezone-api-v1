"""
@module: auth dependency
"""

import logging
from typing import Optional

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from application.domain.models.user import User
from application.services.security_service import SecurityService
from infrastructure.repositories.users_repository import UsersRepository
from utils.exceptions.common_exceptions import InvalidEmailException, UnauthorizedException

logger = logging.getLogger(__name__)

bearer_scheme = HTTPBearer(auto_error=False)

SESSION_EXPIRED_MESSAGE = "Sua sessão venceu. Entre de novo."


def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
) -> User:
    """Resolve the logged-in user from the Authorization header.

    Args:
        credentials (Optional[HTTPAuthorizationCredentials]): bearer token credentials
    Returns:
        User: user that owns the token
    Raises:
        UnauthorizedException: token missing, invalid, expired, or belonging
            to an account that cannot sign in
    """
    if credentials is None:
        raise UnauthorizedException("Missing bearer token.")

    security = SecurityService()

    # decode_token raises the 400 used by email confirmation; here it must be a 401
    try:
        decoded_token = security.decode_token(token=credentials.credentials)
    except InvalidEmailException as exc:
        # The screens show this text as it comes; the link text of decode_token would
        # tell a logged-in person that a "link" expired.
        raise UnauthorizedException(SESSION_EXPIRED_MESSAGE) from exc

    user = UsersRepository().get_by_email(email=decoded_token.get("sub"))

    if not user:
        raise UnauthorizedException("User not found.")

    # The email can belong to another account than the one the token was issued for
    # (a deleted account frees it). Tokens without `uid` are not sessions.
    if decoded_token.get("uid") != user.id:
        raise UnauthorizedException(SESSION_EXPIRED_MESSAGE)

    if not user.status:
        raise UnauthorizedException("Email not verified.")

    return user
