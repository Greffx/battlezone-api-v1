"""
@module: user service class
"""

import logging
from typing import Optional

from application.domain.enums.account_type import AccountType
from application.domain.models.user import User
from application.services.security_service import SecurityService
from infrastructure.clients.resend_client import ResendClient
from infrastructure.repositories.users_repository import UsersRepository
from utils.exceptions.common_exceptions import (
    EmailNotVerifiedException,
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

    def create_user(
        self,
        username: str,
        phone: str,
        password: str,
        email: str,
        *,
        account_type: Optional[AccountType] = None,
    ):
        """Create new user based on event request

        Signing up as a player creates the player profile together with the
        account, in one transaction, so a player never exists without the
        profile the rest of the platform expects of them.

        Signing up as an organizer creates the account alone. The organizer
        profile needs a plan and a store, which the onboarding asks for after
        the email is confirmed, and writing a player profile here would close
        that door for good: the two profiles are mutually exclusive, and the
        onboarding refuses an account that already plays.

        No account type at all is what an older client sends, and it behaves
        exactly as before: the account is created with no profile, and the
        first registration creates the player profile.

        The account is created even when the confirmation email cannot be sent,
        so a mail provider outage never costs a signup. The client can ask for a
        new link on /users/resend-verification.

        Args:
            username (str): Username to create new user
            phone (str): Phone number
            password (str): Password
            email (str): Email address
            account_type (Optional[AccountType]): what the person signed up
                as, or None when the client did not say
        Raises:
            InvalidEmailException: This email is already in use
        """
        # Inclui contas excluídas: o email continua reservado (uq_user_email).
        if self._repo.email_exists(email=email):
            raise InvalidEmailException("This email is already in use.")

        hashed_password = self._security_service.hash_password(password)

        logger.info("Creating new user as %s.", account_type or "no account type")
        user = User(
            name=username,
            phone=phone,
            password=hashed_password,
            email=email,
            status=False,
        )

        self._repo.create(
            user=user, with_player_profile=account_type == AccountType.PLAYER
        )
        logger.info("New user created successfully.")

        try:
            self._send_verification_email(email=email)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            # The account is already stored, so failing here would answer 500
            # for a signup that worked and push the user into retrying.
            logger.error("Could not send the verification email: %s", exc)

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
        token = self._security_service.decode_token(token=token)

        user = self.get_user_by_email(token.get("sub"))
        if not user:
            raise UserException("User not found.")

        self._repo.activate_user(user)
        logger.info("Email verification successful.")

        return True

    def user_login(self, password: str, email: str = None, username: str = None):
        """User login by email/username and password

        Args:
            email (str): optional email address
            username (str): optional username
            password (str): optional Password
        Returns:
            Optional[str]: Token if login successful, else None
        Raises:
            UserException: user not found or wrong password
            EmailNotVerifiedException: right credentials, email not confirmed
        """
        logger.info("Logging realizado pelo email.")
        user = None

        if email:
            user = self._repo.get_by_email(email=email)

        if username:
            user = self._repo.get_by_username(username=username)

        if not user:
            logger.error("User not found.")
            raise UserException("User not found.")

        response = self._security_service.verify_password(
            plain_password=password, hashed_password=user.password
        )

        if not response:
            logger.error("User login failed.")
            raise UserException("User not found.")

        # Checked after the password, so only the account owner learns that
        # the account exists and is waiting for the email confirmation.
        if not user.status:
            logger.info("Login refused: email not verified.")
            raise EmailNotVerifiedException(
                "Email não confirmado. Verifique sua caixa de entrada ou peça um novo link."
            )

        token = self._security_service.create_json_web_token(email=user.email, time=60)
        logger.info("Usuário logado com sucesso.")

        return token

    def delete_user(self, user: User) -> bool:
        """Logical delete of a user (fills deleted_at)

        The account stops being found by login, token validation and the
        verification resend, so it cannot be restored by confirming the email
        again. The `status` field keeps meaning only "email confirmed".

        Args:
            user (User): User object
        Returns:
            bool: True if deleted, else False
        """
        logger.debug("Deleting user: %s", user)
        return self._repo.delete(user_id=user.id)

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
        token = self._security_service.create_json_web_token(email=email, time=30)
        self._resend_client.send_verification_email(email=email, token=token)
        logger.info("Email verification sent successful.")
