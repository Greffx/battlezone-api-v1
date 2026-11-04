"""
@module: payment reconciliation service class
"""

import logging
from datetime import datetime, timedelta
from http import HTTPStatus
from typing import NamedTuple, Optional

import requests

from application.domain.enums.refund_status import RefundStatus
from application.domain.enums.registration_status import RegistrationStatus
from application.domain.models.payment_check import PaymentCheck, PaymentCheckList
from application.services.payment_accounts_service import PaymentAccountsService
from infrastructure.clients.mercado_pago_client import MercadoPagoClient
from infrastructure.repositories.registrations_repository import RegistrationsRepository
from utils.datetime_utils import now
from utils.exceptions.common_exceptions import ConflictException, ExternalServiceException

logger = logging.getLogger(__name__)

# Each of the three lists has its own window and its own limit, so that a run makes a bounded
# number of calls to the gateway and a crowded list cannot hide another. (b) a failed refund and
# (c) a seat are checked for 60 days; (a) a cancelled checkout, which piles up with every
# abandoned one, for 7.
CHECK_WINDOW = timedelta(days=60)
CANCELLED_CHECK_WINDOW = timedelta(days=7)
CHECK_LIMITS = {
    PaymentCheckList.CANCELLED: 200,
    PaymentCheckList.FAILED_REFUND: 100,
    PaymentCheckList.SEAT: 300,
}

# PROVISIONAL: when the checkout went live in production (merge of BP-55, 28/10/2026 20:15
# -03:00). A seat confirmed before it was paid at the counter or before the Mercado Pago
# integration and has no payment id, so (c) would report it every day. Change it here only.
CHECKOUT_LIVE_SINCE = datetime(2026, 10, 28, 20, 15)

# What the gateway says about a payment that no longer pays the seat.
_DEAD_PAYMENT_STATUSES = ("refunded", "charged_back", "cancelled")

APPROVED_ON_CANCELLED = "approved_payment_on_cancelled"
REFUND_FAILED = "refund_failed"
CONFIRMED_WITHOUT_PAYMENT = "confirmed_without_payment"
PAYMENT_NOT_APPROVED = "payment_not_approved"
COULD_NOT_CHECK = "could_not_check"


class Finding(NamedTuple):
    """Something the reconciliation found that a person has to look at"""

    kind: str
    registration_id: int
    tournament_id: int
    payment_id: Optional[str]


class Reconciliation(NamedTuple):
    """What one run looked at and found"""

    checked: int
    findings: list[Finding]
    unchecked: int = 0

    @property
    def truncated(self) -> bool:
        """Whether a limit left registrations out of the run"""
        return self.unchecked > 0


class PaymentReconciliationService:
    """Compares the paid registrations of the platform with what Mercado Pago says

    It only reads: it never refunds and never changes a registration. The gateway is asked
    with the token of each store, outside any lock, and the limit of a run bounds the calls.
    """

    def __init__(
        self,
        repo: Optional[RegistrationsRepository] = None,
        payment_accounts_service: Optional[PaymentAccountsService] = None,
        mercado_pago_client: Optional[MercadoPagoClient] = None,
    ):
        self._repo = repo or RegistrationsRepository()
        self._payment_accounts_service = payment_accounts_service or PaymentAccountsService()
        self._mercado_pago_client = mercado_pago_client or MercadoPagoClient()

    def reconcile(self, *, limit: Optional[int] = None) -> Reconciliation:
        """Check the paid registrations of the last days against the gateway

        A store whose token cannot be had, or a gateway that does not answer, is a finding
        too: a check that could not be made must not read as a clean one.

        Args:
            limit (Optional[int]): how many registrations at most per list, CHECK_LIMITS when
                None
        Returns:
            Reconciliation: how many were checked, what was found, and how many the limits
                left out
        Raises:
            RepositoryException: when the registrations cannot be listed
        """
        reference = now()
        windows = {
            PaymentCheckList.CANCELLED: reference - CANCELLED_CHECK_WINDOW,
            PaymentCheckList.FAILED_REFUND: reference - CHECK_WINDOW,
            PaymentCheckList.SEAT: max(reference - CHECK_WINDOW, CHECKOUT_LIVE_SINCE),
        }
        checks = []
        unchecked = 0

        for which, since in windows.items():
            listed, left_out = self._repo.list_payment_checks(
                which=which, since=since, limit=limit or CHECK_LIMITS[which]
            )
            checks += listed
            unchecked += left_out

        tokens: dict[int, Optional[str]] = {}
        findings = []

        for check in checks:
            kind, payment_id = self._check(check, tokens)

            if kind:
                finding = Finding(kind, check.registration_id, check.tournament_id, payment_id)
                findings.append(finding)
                logger.error(
                    "Reconciliation finding: type=%s registration=%s tournament=%s payment=%s",
                    finding.kind,
                    finding.registration_id,
                    finding.tournament_id,
                    finding.payment_id or "-",
                )

        return Reconciliation(
            checked=len(checks), findings=findings, unchecked=unchecked
        )

    def _check(self, check: PaymentCheck, tokens: dict) -> tuple:
        """Decide whether one registration is a finding.

        Args:
            check (PaymentCheck): the registration
            tokens (dict): token of each store already asked for, by company id
        Returns:
            tuple: the kind of the finding and the payment it is about, (None, None) when fine
        """
        if check.refund_status == RefundStatus.FAILED:
            return REFUND_FAILED, check.payment_id

        if check.status == RegistrationStatus.CANCELLED:
            return self._approved_payment_of_cancelled(check, tokens)

        if not check.payment_id:
            return CONFIRMED_WITHOUT_PAYMENT, None

        return self._payment_still_approved(check, tokens)

    def _approved_payment_of_cancelled(self, check: PaymentCheck, tokens: dict) -> tuple:
        """Ask the gateway for an approved payment on a cancelled registration.

        Args:
            check (PaymentCheck): cancelled registration with a reference, no payment applied
            tokens (dict): token of each store already asked for
        Returns:
            tuple: the finding and the payment, (None, None) when none is approved
        """
        token = self._token(check.company_id, tokens)

        if not token:
            return COULD_NOT_CHECK, None

        try:
            payments = self._mercado_pago_client.search_payments(
                external_reference=check.payment_reference, access_token=token
            )
        except requests.RequestException as exc:
            logger.warning(
                "Registration %s: the gateway did not answer: %s", check.registration_id, exc
            )
            return COULD_NOT_CHECK, None

        for payment in payments:
            if isinstance(payment, dict) and payment.get("status") == "approved":
                return APPROVED_ON_CANCELLED, str(payment.get("id"))

        return None, None

    def _payment_still_approved(self, check: PaymentCheck, tokens: dict) -> tuple:
        """Ask the gateway whether the payment of a registration holding a seat still stands.

        Args:
            check (PaymentCheck): registration holding a seat, with its payment id
            tokens (dict): token of each store already asked for
        Returns:
            tuple: the finding and the payment, (None, None) when it stands
        """
        token = self._token(check.company_id, tokens)

        if not token:
            return COULD_NOT_CHECK, check.payment_id

        try:
            payment = self._mercado_pago_client.get_payment(check.payment_id, access_token=token)
        except requests.RequestException as exc:
            if (
                isinstance(exc, requests.HTTPError)
                and exc.response is not None
                and exc.response.status_code == HTTPStatus.NOT_FOUND
            ):
                return PAYMENT_NOT_APPROVED, check.payment_id

            logger.warning(
                "Registration %s: the gateway did not answer: %s", check.registration_id, exc
            )
            return COULD_NOT_CHECK, check.payment_id

        if payment.get("status") in _DEAD_PAYMENT_STATUSES:
            return PAYMENT_NOT_APPROVED, check.payment_id

        return None, None

    def _token(self, company_id: int, tokens: dict) -> Optional[str]:
        """The access token of a store, asked for once per run.

        Args:
            company_id (int): store
            tokens (dict): tokens already asked for, filled here
        Returns:
            Optional[str]: the token, None when the store has none usable
        """
        if company_id not in tokens:
            try:
                tokens[company_id] = self._payment_accounts_service.require_access_token(
                    company_id=company_id
                )
            except (ConflictException, ExternalServiceException) as exc:
                logger.warning("Company %s: no usable token to check payments: %s", company_id, exc)
                tokens[company_id] = None

        return tokens[company_id]
