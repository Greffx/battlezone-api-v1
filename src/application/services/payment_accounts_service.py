"""
@module: payment accounts service class
"""

import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Optional
from urllib.parse import urlencode

import jwt
import requests

from application.domain.enums.notification_type import NotificationType
from application.domain.models.company import Company
from application.domain.models.organizer import Organizer
from application.domain.models.payment_account import PaymentAccount
from application.services.notifications_service import NotificationsService
from infrastructure.clients.mercado_pago_client import MercadoPagoClient
from infrastructure.clients.resend_client import ResendClient
from infrastructure.repositories.companies_repository import CompaniesRepository
from infrastructure.repositories.company_payment_accounts_repository import (
    CompanyPaymentAccountsRepository,
)
from infrastructure.repositories.organizers_repository import OrganizersRepository
from utils.config import ApiConfig
from utils.datetime_utils import now
from utils.exceptions.common_exceptions import (
    ConflictException,
    ExternalServiceException,
    NotFoundException,
    UnauthorizedException,
)

logger = logging.getLogger(__name__)

AUTHORIZATION_URL = "https://auth.mercadopago.com.br/authorization"

# Stable identifier of the refusal the screen turns into "Conectar Mercado Pago".
PAYMENT_ACCOUNT_MISSING_REASON = "payment_account_missing"

# The store had an account and the gateway turned it down: the store has to connect again.
PAYMENT_ACCOUNT_DISCONNECTED_REASON = "payment_account_disconnected"

# What the player reads for either refusal, and what the organizer reads for a lost connection.
PLAYER_PAYMENT_UNAVAILABLE = (
    "O pagamento online desta loja está indisponível no momento. "
    "Tente mais tarde ou fale com o organizador."
)
ORGANIZER_PAYMENT_DISCONNECTED = (
    "A conexão da loja com o Mercado Pago caiu. Reconecte em Minhas lojas."
)

# The answers of the gateway that say the token of the store is no longer good.
_TOKEN_REFUSED_STATUSES = (401, 403)

# Seconds to wait before each read of the account after a refused renewal: a concurrent
# renewal that won the single-use refresh token is still writing it when the refusal arrives.
# shortcut: a winner slower than 1.5 s still has the store marked; serialize the renewal
# under a lock if that ever shows up.
_RENEWAL_REREAD_PAUSES = (0, 0.25, 0.5, 0.75)

_CONNECTION_LOST_TITLE = "Conexão com o Mercado Pago perdida"
_CONNECTION_LOST_BODY = (
    "A conexão da loja {company} com o Mercado Pago caiu. "
    "Os jogadores não conseguem pagar a inscrição até você reconectar."
)

# What the state of the OAuth is for, so a login token can never stand in for it.
OAUTH_STATE_PURPOSE = "mp_oauth"
OAUTH_STATE_DURATION = timedelta(minutes=10)


class PaymentAccountsService:
    """Payment accounts service class

    Each store connects its own Mercado Pago account through OAuth and the
    registrations of its tournaments are charged with that account's token.
    """

    def __init__(
        self,
        repo: Optional[CompanyPaymentAccountsRepository] = None,
        companies_repo: Optional[CompaniesRepository] = None,
        mercado_pago_client: Optional[MercadoPagoClient] = None,
        *,
        organizers_repo: Optional[OrganizersRepository] = None,
        notifications_service: Optional[NotificationsService] = None,
        resend_client: Optional[ResendClient] = None,
    ):
        self._repo = repo or CompanyPaymentAccountsRepository()
        self._companies_repo = companies_repo or CompaniesRepository()
        self._mercado_pago_client = mercado_pago_client or MercadoPagoClient()
        self._organizers_repo = organizers_repo or OrganizersRepository()
        self._notifications_service = notifications_service or NotificationsService()
        self._resend_client = resend_client or ResendClient()

    def get_account(self, organizer: Organizer, company_id: int) -> Optional[PaymentAccount]:
        """Get the account a store of the logged-in organizer connected

        Args:
            organizer (Organizer): logged-in organizer
            company_id (int): company id
        Returns:
            Optional[PaymentAccount]: the account, None when there is none
        Raises:
            NotFoundException: the company does not exist or belongs to someone else
        """
        self._require_own_company(organizer_id=organizer.id, company_id=company_id)

        return self._repo.get_by_company_id(company_id=company_id)

    def authorization_url(self, organizer: Organizer, company_id: int) -> str:
        """Build the Mercado Pago page where the store authorizes the platform

        The state carries the store and the organizer, signed with the secret
        of the project's JWT and valid for ten minutes: the callback has no
        bearer token, so the state is what proves who started the flow.

        Args:
            organizer (Organizer): logged-in organizer
            company_id (int): company to connect
        Returns:
            str: authorization url
        Raises:
            NotFoundException: the company does not exist or belongs to someone else
        """
        self._require_own_company(organizer_id=organizer.id, company_id=company_id)

        state = jwt.encode(
            {
                "company_id": company_id,
                "organizer_id": organizer.id,
                "purpose": OAUTH_STATE_PURPOSE,
                "exp": datetime.now(timezone.utc) + OAUTH_STATE_DURATION,
            },
            ApiConfig.jwt_secret_key(),
            algorithm="HS256",
        )

        query = urlencode(
            {
                "client_id": ApiConfig.mercado_pago_client_id(),
                "response_type": "code",
                "platform_id": "mp",
                "redirect_uri": ApiConfig.mercado_pago_oauth_redirect_url(),
                "state": state,
            }
        )

        return f"{AUTHORIZATION_URL}?{query}"

    def connect(self, *, code: Optional[str], state: Optional[str]) -> int:
        """Finish the OAuth: check the state, trade the code and store the account

        Args:
            code (Optional[str]): authorization code sent by the gateway
            state (Optional[str]): state built by authorization_url
        Returns:
            int: id of the company that was connected
        Raises:
            UnauthorizedException: the state is missing, invalid or expired,
                or the gateway refused the code
            NotFoundException: the organizer of the state does not own the company
            ExternalServiceException: the gateway is unreachable
        """
        if not code or not state:
            raise UnauthorizedException("The OAuth callback is missing the code or the state.")

        try:
            claims = jwt.decode(state, ApiConfig.jwt_secret_key(), algorithms=["HS256"])
        except jwt.InvalidTokenError as exc:
            raise UnauthorizedException(f"Invalid OAuth state: {exc}") from exc

        if claims.get("purpose") != OAUTH_STATE_PURPOSE:
            raise UnauthorizedException("Invalid OAuth state: wrong purpose.")

        company = self._require_own_company(
            organizer_id=claims.get("organizer_id"), company_id=claims.get("company_id")
        )

        try:
            tokens = self._mercado_pago_client.exchange_code(code=code)
        except requests.HTTPError as exc:
            raise UnauthorizedException(f"The authorization code was refused: {exc}") from exc
        except requests.RequestException as exc:
            raise ExternalServiceException(
                "The payment gateway is unavailable. Try again later."
            ) from exc

        moment = now()

        logger.info("Connecting the Mercado Pago account of company %s.", company.id)
        self._repo.save(
            PaymentAccount(
                company_id=company.id,
                mp_user_id=tokens["user_id"],
                access_token=tokens["access_token"],
                refresh_token=tokens["refresh_token"],
                expires_at=moment + timedelta(seconds=tokens["expires_in"]),
                created_at=moment,
                updated_at=moment,
            )
        )

        return company.id

    def require_account(self, company_id: int) -> None:
        """Refuse a store that has no usable Mercado Pago account, in the words of the organizer

        Args:
            company_id (int): company id
        Raises:
            ConflictException: no account (reason `payment_account_missing`), or the
                connection was marked as lost (reason `payment_account_disconnected`)
        """
        account = self._repo.get_by_company_id(company_id=company_id)

        if not account:
            raise self._missing_account("This store has no Mercado Pago account connected.")

        if account.needs_reconnect:
            raise self._disconnected_account(ORGANIZER_PAYMENT_DISCONNECTED)

    def require_account_for_player(self, company_id: int) -> None:
        """Refuse a store that has no usable Mercado Pago account, in the words of the player

        Reads only the database: the gateway is never asked.

        Args:
            company_id (int): company id
        Raises:
            ConflictException: no account (reason `payment_account_missing`), or the
                connection was marked as lost (reason `payment_account_disconnected`)
        """
        account = self._repo.get_by_company_id(company_id=company_id)

        if not account:
            raise self._missing_account(PLAYER_PAYMENT_UNAVAILABLE)

        if account.needs_reconnect:
            raise self._disconnected_account(PLAYER_PAYMENT_UNAVAILABLE)

    def require_access_token(self, company_id: int) -> str:
        """Token of the store, renewed first when it expires within seven days

        A connection marked as lost is never used: the gateway is not asked. A renewal
        the gateway refuses marks the connection as lost.

        Args:
            company_id (int): company id
        Returns:
            str: access token of the store
        Raises:
            ConflictException: no account (reason `payment_account_missing`), or the
                connection is lost or the renewal was refused (reason
                `payment_account_disconnected`)
            ExternalServiceException: the gateway is unreachable for the renewal
        """
        account = self._repo.get_by_company_id(company_id=company_id)

        if not account:
            raise self._missing_account(PLAYER_PAYMENT_UNAVAILABLE)

        if account.needs_reconnect:
            raise self._disconnected_account(PLAYER_PAYMENT_UNAVAILABLE)

        moment = now()

        if not account.needs_refresh(moment):
            return account.access_token

        try:
            tokens = self._mercado_pago_client.refresh_token(
                refresh_token=account.refresh_token
            )
        except requests.HTTPError as exc:
            logger.error("Mercado Pago refused to renew the token of company %s: %s",
                         company_id, exc)

            # A gateway that is failing (5xx, 429) refused nothing: the connection stays.
            if exc.response is not None and (
                exc.response.status_code >= 500 or exc.response.status_code == 429
            ):
                raise ExternalServiceException(
                    "The payment gateway is unavailable. Try again later."
                ) from exc

            # The refresh token is single use: another request may have just spent it on a
            # renewal of its own, and then the connection is good.
            fresh = self._renewed_meanwhile(account)

            if fresh:
                if fresh.needs_reconnect:
                    raise self._disconnected_account(PLAYER_PAYMENT_UNAVAILABLE) from exc

                return fresh.access_token

            self._mark_as_lost(company_id=company_id, access_token=account.access_token)
            raise self._disconnected_account(PLAYER_PAYMENT_UNAVAILABLE) from exc
        except requests.RequestException as exc:
            logger.error("Mercado Pago token of company %s could not be renewed: %s",
                         company_id, exc)
            raise ExternalServiceException(
                "The payment gateway is unavailable. Try again later."
            ) from exc

        logger.info("Renewing the Mercado Pago token of company %s.", company_id)
        renewed = self._repo.update_tokens(
            account.model_copy(
                update={
                    "access_token": tokens["access_token"],
                    "refresh_token": tokens["refresh_token"],
                    "expires_at": moment + timedelta(seconds=tokens["expires_in"]),
                    "updated_at": moment,
                }
            )
        )

        return renewed.access_token

    def disconnect_on_refusal(
        self, *, company_id: int, error: Exception, access_token: Optional[str]
    ) -> Optional[ConflictException]:
        """Mark the connection as lost when the gateway refused the token of the store

        Only a 401 or a 403 counts: a 5xx, a 429 and a network error say nothing about the
        token, so they mark nothing and the caller answers 503 as before.

        Args:
            company_id (int): store whose token made the call
            error (Exception): what the call raised
            access_token (Optional[str]): token the call was made with; a store that
                connected again since then has another one and is not marked
        Returns:
            Optional[ConflictException]: the refusal to answer the player with when the
                connection was marked, None when the error is not a refusal of the token
        """
        response = error.response if isinstance(error, requests.HTTPError) else None

        if response is None or response.status_code not in _TOKEN_REFUSED_STATUSES:
            return None

        self._mark_as_lost(company_id=company_id, access_token=access_token)

        return self._disconnected_account(PLAYER_PAYMENT_UNAVAILABLE)

    def refund(self, *, company_id: int, payment_id: str, idempotency_key: str) -> bool:
        """Refund the whole of a payment a store received, without raising

        A refund that fails is logged and answered as False: the caller marks
        the registration to be resolved by hand and carries on.

        Args:
            company_id (int): store that received the payment
            payment_id (str): payment to refund
            idempotency_key (str): key that makes a retry refund only once
        Returns:
            bool: True when the gateway accepted the refund
        """
        access_token = None

        try:
            access_token = self.require_access_token(company_id=company_id)
            self._mercado_pago_client.refund_payment(
                access_token=access_token,
                payment_id=payment_id,
                idempotency_key=idempotency_key,
            )
        except Exception as exc:  # pylint: disable=broad-exception-caught
            detail = str(exc)
            # The reason of a refusal is only in the body; it never carries the token.
            if isinstance(exc, requests.HTTPError) and exc.response is not None:
                detail = f"{detail} - gateway answered: {exc.response.text[:500]}"
            logger.error("Refund of payment %s of company %s failed: %s",
                         payment_id, company_id, detail)
            # A failed read of the account leaves the shared transaction aborted, and the
            # caller writes the refund mark right after this.
            self._repo.release()
            self.disconnect_on_refusal(
                company_id=company_id, error=exc, access_token=access_token
            )
            return False

        logger.info("Payment %s of company %s refunded.", payment_id, company_id)
        return True

    def _renewed_meanwhile(self, account: PaymentAccount) -> Optional[PaymentAccount]:
        """The account read again, when another request renewed it after it was read

        Args:
            account (PaymentAccount): account whose renewal the gateway refused
        Returns:
            Optional[PaymentAccount]: the account holding another refresh token, None when
                it still holds the refused one
        """
        for pause in _RENEWAL_REREAD_PAUSES:
            time.sleep(pause)
            fresh = self._repo.get_by_company_id(company_id=account.company_id)

            if fresh and fresh.refresh_token != account.refresh_token:
                return fresh

        return None

    def _mark_as_lost(self, *, company_id: int, access_token: Optional[str]) -> None:
        """Mark the connection of a store as lost and tell its organizer, once per drop.

        A short write of its own, committed here. It never raises: the caller is already
        refusing the player, and a mark that failed is made again by the next refusal.

        Args:
            company_id (int): company id
            access_token (Optional[str]): token the gateway refused; only the account
                still holding it is marked
        """
        try:
            first = self._repo.mark_reconnect_required(
                company_id=company_id, access_token=access_token
            )
        except Exception as exc:  # pylint: disable=broad-exception-caught
            logger.error("Could not mark the connection of company %s as lost: %s",
                         company_id, exc)
            return

        if first:
            logger.warning("The Mercado Pago connection of company %s is lost.", company_id)
            self._tell_the_organizer(company_id=company_id)

    def _tell_the_organizer(self, *, company_id: int) -> None:
        """Put the lost connection in the bell of the organizer and mail it, best effort.

        Args:
            company_id (int): company whose connection was just marked
        """
        try:
            company = self._companies_repo.get_by_id(company_id=company_id)
            organizer = self._organizers_repo.get_by_id(organizer_id=company.organizer_id)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            logger.error("Could not find who to tell about company %s: %s", company_id, exc)
            return

        try:
            self._notifications_service.notify(
                user_id=organizer.user_id,
                notification_type=NotificationType.PAYMENT_CONNECTION_LOST,
                title=_CONNECTION_LOST_TITLE,
                body=_CONNECTION_LOST_BODY.format(company=company.name),
                link="/organizador/lojas",
            )
        except Exception as exc:  # pylint: disable=broad-exception-caught
            logger.error("Could not notify organizer %s of the lost connection: %s",
                         organizer.id, exc)

        try:
            self._resend_client.send_payment_connection_lost_email(
                email=organizer.email, organizer_name=organizer.name, company_name=company.name
            )
        except Exception as exc:  # pylint: disable=broad-exception-caught
            logger.error("Could not email organizer %s about the lost connection: %s",
                         organizer.id, exc)

    def _require_own_company(self, *, organizer_id: int, company_id: int) -> Company:
        """Load a company and refuse when it is not owned by the organizer.

        Args:
            organizer_id (int): organizer id
            company_id (int): company id
        Returns:
            Company: the company
        Raises:
            NotFoundException: the company does not exist or belongs to someone else
        """
        company = self._companies_repo.get_by_id(company_id=company_id)

        if not company or company.organizer_id != organizer_id:
            raise NotFoundException("Company not found.")

        return company

    @staticmethod
    def _missing_account(message: str) -> ConflictException:
        """The refusal of a store that never connected a Mercado Pago account.

        Args:
            message (str): what the caller reads
        Returns:
            ConflictException: 409 with reason `payment_account_missing`
        """
        return ConflictException(message, reason=PAYMENT_ACCOUNT_MISSING_REASON)

    @staticmethod
    def _disconnected_account(message: str) -> ConflictException:
        """The refusal of a store whose Mercado Pago connection was marked as lost.

        Args:
            message (str): what the caller reads
        Returns:
            ConflictException: 409 with reason `payment_account_disconnected`
        """
        return ConflictException(message, reason=PAYMENT_ACCOUNT_DISCONNECTED_REASON)
