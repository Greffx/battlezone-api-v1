"""
@module: social login service
"""

import hashlib
import hmac
import logging
import re
import secrets
import unicodedata
from typing import Optional

from pydantic import ValidationError

from application.domain.enums.account_type import AccountType
from application.domain.enums.social_provider import SocialProvider
from application.domain.models.social_profile import (
    SocialCallbackResult,
    SocialProfile,
    SocialSignupInfo,
)
from application.domain.models.user import User
from application.domain.moderation.offensive_names import find_offense
from application.services.security_service import SecurityService
from infrastructure.clients.social_provider_client import SocialProviderClient
from infrastructure.repositories.user_identities_repository import UserIdentitiesRepository
from infrastructure.repositories.users_repository import UsersRepository
from utils.exceptions.common_exceptions import (
    ConflictException,
    DuplicateRecordException,
    ExternalServiceException,
    InvalidEmailException,
    NotFoundException,
    RepositoryException,
    UserException,
)

logger = logging.getLogger(__name__)

LOGIN_CODE_TTL_SECONDS = 120
SESSION_MINUTES = 60
MIN_USERNAME_LENGTH = 5
MAX_USERNAME_LENGTH = 100
MAX_PROVIDER_NAME_LENGTH = 255

EXCHANGE_EXPIRED_MESSAGE = "Este acesso venceu. Entre de novo."
SIGNUP_EXPIRED_MESSAGE = "Este cadastro venceu. Entre de novo com o Google ou o Discord."
SIGNUP_CONFLICT_MESSAGE = "Essa conta já foi criada. Entre com o Google ou o Discord."


class SocialLoginService:
    """Sign-in and signup with Google and Discord"""

    def __init__(
        self,
        *,
        identities_repo: Optional[UserIdentitiesRepository] = None,
        users_repo: Optional[UsersRepository] = None,
        security_service: Optional[SecurityService] = None,
        provider_client: Optional[SocialProviderClient] = None,
    ):
        # The repositories open their connection when built, and listing the providers
        # or starting the sign-in needs no database: they are built on first use.
        self._identities_repo = identities_repo
        self._users_repo = users_repo
        self._security = security_service or SecurityService()
        self._provider_client = provider_client or SocialProviderClient()

    @property
    def _identities(self) -> UserIdentitiesRepository:
        """The identities repository, built on first use"""
        if self._identities_repo is None:
            self._identities_repo = UserIdentitiesRepository()

        return self._identities_repo

    @property
    def _users(self) -> UsersRepository:
        """The users repository, built on first use"""
        if self._users_repo is None:
            self._users_repo = UsersRepository()

        return self._users_repo

    def providers(self) -> list:
        """The providers that are turned on, in the order google, discord

        Returns:
            list: provider names
        """
        return [provider.value for provider in self._provider_client.enabled_providers()]

    def start(self, provider_name: str) -> tuple:
        """Prepare the redirect to the page where the person allows the sign-in

        Args:
            provider_name (str): provider in the address
        Returns:
            tuple: (address of the provider, state to keep in the cookie)
        Raises:
            NotFoundException: provider unknown or turned off
        """
        provider = self._parse_provider(provider_name)

        if provider not in self._provider_client.enabled_providers():
            raise NotFoundException("Provider not found.")

        state = self._security.create_oauth_state_token(provider.value)

        return self._provider_client.authorization_url(provider, state), state

    def handle_callback(
        self,
        provider_name: str,
        *,
        code: Optional[str],
        state: Optional[str],
        cookie_state: Optional[str],
        error: Optional[str],
    ) -> SocialCallbackResult:
        """Decide where the browser goes after the provider sent the person back

        Never raises for a failed sign-in: every outcome is something the login
        screen can say, so the caller always redirects.

        Args:
            provider_name (str): provider in the address
            code (Optional[str]): authorization code
            state (Optional[str]): state the provider echoed
            cookie_state (Optional[str]): state kept in the cookie of this browser
            error (Optional[str]): error the provider reported, such as access_denied
        Returns:
            SocialCallbackResult: an error key, a login code, or a signup ticket
        Raises:
            NotFoundException: provider unknown
        """
        provider = self._parse_provider(provider_name)

        if not state or not cookie_state or not hmac.compare_digest(
            state.encode(), cookie_state.encode()
        ):
            return SocialCallbackResult(error="sessao")

        try:
            self._security.decode_oauth_state_token(state, provider.value)
        except InvalidEmailException:
            return SocialCallbackResult(error="sessao")

        if error == "access_denied":
            return SocialCallbackResult(error="cancelado")

        if error or not code or provider not in self._provider_client.enabled_providers():
            return SocialCallbackResult(error="provedor")

        try:
            profile = self._provider_client.fetch_profile(provider, code)
        except ExternalServiceException:
            return SocialCallbackResult(error="provedor")

        if not profile.email or not profile.email_verified:
            logger.info("%s sign-in refused: email missing or not verified.", provider.value)
            return SocialCallbackResult(error="email_nao_verificado")

        try:
            return self._sign_in(profile)
        except RepositoryException as exc:
            logger.error("Social sign-in could not be stored: %s", type(exc).__name__)
            return SocialCallbackResult(error="provedor")

    def exchange(self, code: str) -> str:
        """Trade a one-time login code for the session token

        Args:
            code (str): code the callback put in the address of the web app
        Returns:
            str: session token, the same kind /login gives
        Raises:
            UserException: code unknown, expired or already used (400)
        """
        account = self._identities.consume_login_code(code_hash=self._hash(code))

        if not account:
            raise UserException(EXCHANGE_EXPIRED_MESSAGE)

        user_id, email = account

        return self._security.create_json_web_token(
            email=email, time=SESSION_MINUTES, user_id=user_id
        )

    def get_signup_info(self, ticket: str) -> SocialSignupInfo:
        """What the signup screen shows for a ticket

        Args:
            ticket (str): ticket of the callback
        Returns:
            SocialSignupInfo: the provider profile and a suggested username
        Raises:
            UserException: ticket invalid or expired (400)
        """
        profile = self._read_ticket(ticket)

        return SocialSignupInfo(
            profile=profile, suggested_username=self.suggest_username(profile.name)
        )

    def complete_signup(
        self, ticket: str, username: str, phone: str, account_type: AccountType
    ) -> str:
        """Create the account of a first-time social sign-in and log it in

        The email is born confirmed, the provider vouched for it. The password
        is a random value nobody knows: password login fails until the person
        sets a real one with "forgot my password".

        Args:
            ticket (str): ticket of the callback
            username (str): chosen username
            phone (str): phone number
            account_type (AccountType): player (gets the player profile) or organizer
        Returns:
            str: session token
        Raises:
            UserException: ticket invalid or expired (400)
            ConflictException: the account already exists (409)
        """
        profile = self._read_ticket(ticket)
        conflict = ConflictException(SIGNUP_CONFLICT_MESSAGE)

        if self._identities.get_user_by_identity(profile):
            raise conflict

        if self._users.find_by_email_any_state(profile.email):
            raise conflict

        user = User(
            name=username,
            phone=phone,
            email=profile.email,
            status=True,
            password=self._security.hash_password(secrets.token_urlsafe(32)),
        )

        try:
            created = self._identities.create_account(
                user=user,
                profile=profile,
                with_player_profile=account_type == AccountType.PLAYER,
            )
        except DuplicateRecordException as exc:
            raise conflict from exc

        logger.info("Social account created through %s.", profile.provider.value)

        return self._security.create_json_web_token(
            email=created.email, time=SESSION_MINUTES, user_id=created.id
        )

    @staticmethod
    def suggest_username(name: Optional[str]) -> str:
        """A username from the name the provider gave

        Accents are dropped, only letters, digits, "." and "_" stay, it is cut
        at 100 characters and completed up to the 5 the signup demands. A name the
        signup would refuse as offensive is not suggested: "jogador" takes its place.

        Args:
            name (Optional[str]): name at the provider
        Returns:
            str: suggested username
        """
        # The column of a name is 255 wide, and the filter and the NFKD cost grows with the text: a
        # name of thousands of characters from the provider is cut before anything reads it.
        name = (name or "")[:MAX_PROVIDER_NAME_LENGTH]
        ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
        base = re.sub(r"[^A-Za-z0-9._]", "", ascii_name)[:MAX_USERNAME_LENGTH] or "jogador"

        if find_offense(name) or find_offense(base):
            base = "jogador"

        if len(base) < MIN_USERNAME_LENGTH:
            base = (base + "12345")[:MIN_USERNAME_LENGTH]

        return base

    def _sign_in(self, profile: SocialProfile) -> SocialCallbackResult:
        """Find, link or defer the creation of the account of a verified profile

        Args:
            profile (SocialProfile): profile with a verified email
        Returns:
            SocialCallbackResult: login code, signup ticket or conta_excluida
        """
        user = self._identities.get_user_by_identity(profile)

        if not user:
            user = self._users.find_by_email_any_state(profile.email)

            if user and not user.deleted_at:
                if not user.status:
                    user.password = self._security.hash_password(secrets.token_urlsafe(32))
                self._identities.link(user, profile)
                logger.info("Social account linked to an existing user.")

        if user is None:
            ticket = self._security.create_social_signup_token(
                {
                    "provider": profile.provider.value,
                    "subject": profile.subject,
                    "email": profile.email,
                    "name": profile.name,
                    "picture": profile.picture,
                }
            )
            return SocialCallbackResult(ticket=ticket)

        if user.deleted_at:
            return SocialCallbackResult(error="conta_excluida")

        code = secrets.token_urlsafe(32)
        self._identities.create_login_code(
            code_hash=self._hash(code), user_id=user.id, ttl_seconds=LOGIN_CODE_TTL_SECONDS
        )

        return SocialCallbackResult(code=code)

    def _read_ticket(self, ticket: str) -> SocialProfile:
        """Open a signup ticket

        Args:
            ticket (str): ticket of the callback
        Returns:
            SocialProfile: what the provider said when the ticket was minted
        Raises:
            UserException: invalid, expired or malformed ticket (400)
        """
        try:
            claims = self._security.decode_social_signup_token(token=ticket)
            return SocialProfile(
                provider=claims["provider"],
                subject=claims["subject"],
                email=claims["email"],
                email_verified=True,
                name=claims.get("name"),
                picture=claims.get("picture"),
            )
        except (InvalidEmailException, KeyError, ValidationError) as exc:
            raise UserException(SIGNUP_EXPIRED_MESSAGE) from exc

    @staticmethod
    def _parse_provider(provider_name: str) -> SocialProvider:
        """Turn the name in the address into a provider

        Args:
            provider_name (str): name in the address
        Returns:
            SocialProvider: provider
        Raises:
            NotFoundException: no such provider
        """
        try:
            return SocialProvider(provider_name)
        except ValueError as exc:
            raise NotFoundException("Provider not found.") from exc

    @staticmethod
    def _hash(code: str) -> str:
        """sha256 of a login code, the only form of it that is stored

        Args:
            code (str): the code
        Returns:
            str: 64 hex characters
        """
        return hashlib.sha256(code.encode()).hexdigest()
