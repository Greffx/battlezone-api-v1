"""
@module: user service class
"""

import logging
from typing import Optional

import jwt

from application.domain.enums.token_types import TokenType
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
            raise InvalidEmailException("Este email já está em uso.")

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

        self._send_verification_email(email=email)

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

            if token.get("type") != TokenType.EMAIL_VERIFICATION:
                raise InvalidEmailException("Este token não é um link de confirmação.")

            user = self.get_user_by_email(token.get("sub"))
            if not user:
                raise UserException("Usuário não encontrado.")

            self._repo.activate_user(user)
            logger.info("Email verification successful.")

            return True
        except jwt.ExpiredSignatureError as exc:
            raise InvalidEmailException("Token expirado.") from exc
        except jwt.InvalidTokenError as exc:
            raise InvalidEmailException("Token inválido.") from exc

    def user_login(self, password: str, email: str = None, username: str = None):
        """User login by email/username and password

        Args:
            email (str): optional email address
            username (str): optional username
            password (str): optional Password
        Returns:
            Optional[str]: Token if login successful, else None
        """
        logger.info("Logging realizado pelo email.")
        user = None

        if email:
            user = self._repo.get_by_email(email=email)

        if username:
            user = self._repo.get_by_username(username=username)

        if not user:
            logger.error("Usuário não encontrado.")
            raise UserException("Usuário não encontrado.")

        response = self._security_service.verify_password(
            plain_password=password, hashed_password=user.password
        )

        if not response:
            logger.error("User login failed.")
            raise UserException("Usuário não encontrado.")

        token = self._security_service.create_json_web_token(email=user.email, time=60)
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
            raise UserException("Usuário não encontrado.")

        return self._repo.delete(email=email)

    def resend_verification_email(self, email: str) -> None:
        """Resend the confirmation link to an account not yet confirmed

        Never reveals whether the email exists or is already confirmed: the
        outcome is the same in every case, so account existence is not exposed.

        Args:
            email (str): recipient email
        """
        user = self._repo.get_by_email(email=email)

        if not user:
            logger.info("Resend requested for an unknown email.")
            return

        if user.status:
            logger.info("Resend requested for an already confirmed account.")
            return

        self._send_verification_email(email=user.email)

    def _send_verification_email(self, email: str) -> None:
        """Mint the confirmation token and send the email

        Args:
            email (str): recipient email
        """
        token = self._security_service.create_json_web_token(
            email=email, time=30, token_type=TokenType.EMAIL_VERIFICATION
        )
        self._resend_client.send_verification_email(email=email, token=token)
        logger.info("Email verification sent successful.")
