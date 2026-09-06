"""
@module: user service class
"""

import logging
from typing import Optional

import jwt

from application.domain.models.user import User
from application.services.security_service import SecurityService
from infrastructure.clients.resend_client import ResendClient
from infrastructure.repositories.users_repository import UsersRepository
from utils.config import ApiConfig
from utils.exceptions.common_exceptions import InvalidEmailException, ProcessingError

logger = logging.getLogger(__name__)


class UsersService:
    """User service class"""

    def __init__(
        self,
        repo: Optional[UsersRepository] = None,
        security_service: Optional[SecurityService] = None,
        resend_client: Optional[ResendClient] = None,
    ):
        self._repo = repo or UsersRepository()
        self._security_service = security_service or SecurityService()
        self._resend_client = resend_client or ResendClient()

    def create_user(self, username: str, phone: str, password: str, email: str):
        """Create new user based on event request

        Args:
            username (str): Username to create new user
            phone (str): Phone number
            password (str): Password
            email (str): Email address
        Raises:
            ProcessingError: This email is already in use
        """
        user_check = self.get_user_by_email(email=email)

        if user_check:
            raise ProcessingError("This email is already in use.")

        hashed_password = self._security_service.hash_password(password)

        logger.info("Creating new user.")
        user = User(
            name=username,
            phone=phone,
            password=hashed_password,
            email=email,
            status=False,
        )

        self._repo.create(user=user)
        logger.info("New user created successfully.")
        self._resend_client.send_verification_email(email=email)
        logger.info("Email verification sent successful.")

    def get_user_by_email(self, email: str) -> Optional[User]:
        """Get user by email

        Args:
            email (str): Email address
        Returns:
            Optional[User]: User
        """
        logger.info("Getting user by email.")
        return self._repo.get_by_email(email=email)

    def verify_user_email(self, token: str) -> bool:
        """Verify user email by token

        Args:
            token (str): Token
        Returns:
            bool: True if verified, else False
        Raises:
            ProcessingError: This email is already in use
            ExpiredTokenError: This token is expired
            InvalidEmailException: This email is invalid
        """
        try:
            token = jwt.decode(token, ApiConfig.jwt_secret_key(), algorithms=["HS256"])

            user = self.get_user_by_email(token.get("sub"))
            if not user:
                raise ProcessingError("User not found.")

            self._repo.activate_user(user)
            logger.info("Email verification successful.")

            return True
        except jwt.ExpiredSignatureError:
            raise InvalidEmailException("Expired token.")
        except jwt.InvalidTokenError:
            raise InvalidEmailException("Invalid token.")


    def update(self, user: User) -> User: ...

    def delete(self, id: str) -> None: ...

    def get_all(self) -> list[User]: ...
