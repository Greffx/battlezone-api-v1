"""
@module: payment accounts service class
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional
from urllib.parse import urlencode

import jwt
import requests

from application.domain.models.company import Company
from application.domain.models.organizer import Organizer
from application.domain.models.payment_account import PaymentAccount
from infrastructure.clients.mercado_pago_client import MercadoPagoClient
from infrastructure.repositories.companies_repository import CompaniesRepository
from infrastructure.repositories.company_payment_accounts_repository import (
    CompanyPaymentAccountsRepository,
)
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
    ):
        self._repo = repo or CompanyPaymentAccountsRepository()
        self._companies_repo = companies_repo or CompaniesRepository()
        self._mercado_pago_client = mercado_pago_client or MercadoPagoClient()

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
        """Refuse a store that has no Mercado Pago account connected

        Args:
            company_id (int): company id
        Raises:
            ConflictException: no account (reason `payment_account_missing`)
        """
        if not self._repo.get_by_company_id(company_id=company_id):
            raise self._missing_account()

    def require_access_token(self, company_id: int) -> str:
        """Token of the store, renewed first when it expires within seven days

        Args:
            company_id (int): company id
        Returns:
            str: access token of the store
        Raises:
            ConflictException: no account, or the renewal was refused (reason
                `payment_account_missing`)
            ExternalServiceException: the gateway is unreachable for the renewal
        """
        account = self._repo.get_by_company_id(company_id=company_id)

        if not account:
            raise self._missing_account()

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
            raise self._missing_account() from exc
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
            return False

        logger.info("Payment %s of company %s refunded.", payment_id, company_id)
        return True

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
    def _missing_account() -> ConflictException:
        """The refusal of a store with no usable Mercado Pago account.

        Returns:
            ConflictException: 409 with reason `payment_account_missing`
        """
        return ConflictException(
            "This store has no Mercado Pago account connected.",
            reason=PAYMENT_ACCOUNT_MISSING_REASON,
        )
