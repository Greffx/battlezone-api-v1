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
from utils.exceptions.common_exceptions import (
    InvalidEmailException,
    UserException,
)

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
            InvalidEmailException: This email is already in use
        """
        user_check = self.get_user_by_email(email=email)

        if user_check:
            raise InvalidEmailException("This email is already in use.")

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

        token = self._security_service.create_json_web_token(email=email)
        self._resend_client.send_verification_email(email=email, token=token)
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
            UserException: User not found
            ExpiredTokenError: This token is expired
            InvalidEmailException: This email is invalid
        """
        try:
            token = jwt.decode(token, ApiConfig.jwt_secret_key(), algorithms=["HS256"])

            user = self.get_user_by_email(token.get("sub"))
            if not user:
                raise UserException("User not found.")

            self._repo.activate_user(user)
            logger.info("Email verification successful.")

            return True
        except jwt.ExpiredSignatureError as exc:
            raise InvalidEmailException("Expired token.") from exc
        except jwt.InvalidTokenError as exc:
            raise InvalidEmailException("Invalid token.") from exc

    def login_email(self, email: str, password: str) -> Optional[str]:
        """Login user

        Args:
            email (str): email
            password (str): Password
        Returns:
            Optional[str]: Token if login successful, else None
        """
        logger.info("Logging realizado pelo email.")
        user = self._repo.get_by_email(email=email)

        if not user or not self._security_service.verify_password(password, user.password):
            logger.warning("Usuário e senha inválidos.")
            return None

        token = self._security_service.create_json_web_token(email=user.email)
        logger.info("Usuário logado com sucesso.")

        return token

    def delete_user(self, email: str) -> bool:
        """Delete user by email

        Args:
            email (str): User email
        Returns:
            bool: True if deleted, else False
        """
        user = self.get_user_by_email(email=email)
        logger.debug("Deleting user: %s", user)

        if not user:
            raise UserException("User not found.")

        return self._repo.delete(email=email)
