"""
@module: user service class
"""

import logging
from typing import Optional

from application.domain.enums.account_type import AccountType
from application.domain.models.user import User
from application.services.player_avatar_service import PlayerAvatarService
from application.services.security_service import INVALID_LINK_MESSAGE, SecurityService
from infrastructure.clients.resend_client import ResendClient
from infrastructure.clients.turnstile_client import TurnstileClient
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
        turnstile_client: Optional[TurnstileClient] = None,
        avatar_service: Optional[PlayerAvatarService] = None,
    ):
        self._repo = repo or UsersRepository()
        self._security_service = security_service or SecurityService()
        self._resend_client = resend_client or ResendClient()
        self._turnstile_client = turnstile_client or TurnstileClient()
        self._avatar_service = avatar_service or PlayerAvatarService()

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
            InvalidEmailException: Este e-mail já está em uso.
        """
        # Inclui contas excluídas: o email continua reservado (uq_user_email).
        if self._repo.email_exists(email=email):
            raise InvalidEmailException("Este e-mail já está em uso.", reason="email_in_use")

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

        # A session token is not a confirmation link: with a freed email, an old session
        # would otherwise confirm the email of the account that signed up afterwards.
        if "uid" in token:
            raise InvalidEmailException(INVALID_LINK_MESSAGE)

        user = self.get_user_by_email(token.get("sub"))
        if not user:
            raise UserException("User not found.")

        self._repo.activate_user(user)
        logger.info("Email verification successful.")

        return True

    def verify_captcha(self, captcha_token: Optional[str], remote_ip: Optional[str]) -> None:
        """Check the captcha of the request. Does nothing when the captcha is off.

        Args:
            captcha_token (Optional[str]): token of the widget
            remote_ip (Optional[str]): IP of the request
        Raises:
            CaptchaException: token missing or refused (400)
            ExternalServiceException: Cloudflare unavailable (503)
        """
        self._turnstile_client.verify(token=captcha_token, remote_ip=remote_ip)

    def user_login(
        self,
        password: str,
        email: str = None,
        username: str = None,
        *,
        captcha_token: Optional[str] = None,
        remote_ip: Optional[str] = None,
    ):
        """User login by email/username and password

        The captcha is checked first, so a request without a valid one never
        reaches the password hash.

        Args:
            email (str): optional email address
            username (str): optional username
            password (str): optional Password
            captcha_token (Optional[str]): token of the captcha widget
            remote_ip (Optional[str]): IP of the request
        Returns:
            Optional[str]: Token if login successful, else None
        Raises:
            CaptchaException: captcha missing or refused
            ExternalServiceException: captcha could not be checked
            UserException: user not found or wrong password
            EmailNotVerifiedException: right credentials, email not confirmed
        """
        self.verify_captcha(captcha_token=captcha_token, remote_ip=remote_ip)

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

        token = self._security_service.create_json_web_token(
            email=user.email, time=60, user_id=user.id
        )
        logger.info("Usuário logado com sucesso.")

        return token

    def delete_user(self, user: User) -> bool:
        """Delete a user: fills deleted_at and anonymizes the personal data

        The account stops being found by login, token validation and the
        verification resend, and its name, email, phone, player contact and
        social logins are wiped. It cannot be restored, and the email is free
        for a new signup. The `status` field keeps meaning only "email confirmed".

        Args:
            user (User): User object
        Returns:
            bool: True if deleted, else False
        """
        logger.info("Deleting user %s.", user.id)
        deleted = self._repo.delete(user_id=user.id)

        if deleted:
            self._erase_photo(user)

        return deleted

    def _erase_photo(self, user: User) -> None:
        """Remove the photo file of a deleted account; a failure only reaches the log

        The row already points at no photo and the endpoint refuses a deleted
        player, so a file left behind is garbage, not a leak: it must not turn a
        committed deletion into an error for the person.

        Args:
            user (User): the deleted user
        """
        try:
            self._avatar_service.erase_for_user(user)
        except Exception:  # pylint: disable=broad-exception-caught
            logger.exception("Photo of deleted user %s was not removed.", user.id)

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

    def send_password_reset_email(self, email: str) -> None:
        """Send the password reset link to an existing account

        Runs after the response (BackgroundTasks), so the answer takes the
        same time whether the account exists or not. Never raises: the person
        already got the same 204 in every case, a failure only reaches the log.
        The link goes to unconfirmed accounts too, since opening it proves the
        person owns the email.

        Args:
            email (str): email typed in the request
        """
        try:
            user = self._repo.get_by_email(email=email)

            if not user:
                logger.info("Password reset requested for an unknown email.")
                return

            token = self._security_service.create_password_reset_token(
                email=user.email, password_hash=user.password
            )
            self._resend_client.send_password_reset_email(email=user.email, token=token)
            logger.info("Password reset email sent.")
        except Exception as exc:  # pylint: disable=broad-exception-caught
            logger.error("Could not send the password reset email: %s", exc)

    def reset_password(self, token: str, password: str) -> None:
        """Set a new password with the token of the reset link

        The link works once without a table: the token carries a fingerprint
        of the password hash it was minted for, and the update only happens
        while that hash is still the stored one. It also confirms the email.

        Args:
            token (str): token of the link
            password (str): new password
        Raises:
            UserException: token invalid, expired, of another purpose, of a deleted
                account or already used (one message for every case)
        """
        invalid_link = UserException("Este link venceu ou já foi usado. Peça um novo.")

        try:
            payload = self._security_service.decode_password_reset_token(token=token)
        except InvalidEmailException as exc:
            raise invalid_link from exc

        user = self._repo.get_by_email(email=payload.get("sub"))

        if not user or not self._security_service.fingerprint_matches(
            fingerprint=payload.get("pwd"), password_hash=user.password
        ):
            raise invalid_link

        changed = self._repo.reset_password(
            user_id=user.id,
            old_password=user.password,
            new_password=self._security_service.hash_password(password),
        )

        if not changed:
            raise invalid_link

        logger.info("Password reset successful.")

    def _send_verification_email(self, email: str) -> None:
        """Mint the confirmation token and send the email

        Args:
            email (str): recipient email
        """
        token = self._security_service.create_json_web_token(email=email, time=30)
        self._resend_client.send_verification_email(email=email, token=token)
        logger.info("Email verification sent successful.")
