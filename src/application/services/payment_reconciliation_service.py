"""
@module: payment reconciliation service class
"""

import logging
from datetime import datetime, timedelta
from http import HTTPStatus
from typing import Callable, NamedTuple, Optional

import requests

from application.domain.enums.refund_status import RefundStatus
from application.domain.enums.registration_status import RegistrationStatus
from application.domain.models.payment_check import PaymentCheck, PaymentCheckList
from application.services.payment_accounts_service import PaymentAccountsService
from application.services.registrations_service import RegistrationsService
from infrastructure.clients.mercado_pago_client import MercadoPagoClient
from infrastructure.repositories.registrations_repository import RegistrationsRepository
from utils.datetime_utils import now
from utils.exceptions.common_exceptions import (
    ConflictException,
    ExternalServiceException,
    NotFoundException,
    RepositoryException,
)

logger = logging.getLogger(__name__)

# Each of the three lists has its own window and its own limit, so that a run makes a bounded
# number of calls to the gateway and a crowded list cannot hide another. (b) a failed refund and
# (c) a seat are checked for 60 days; (a) a cancelled checkout, which piles up with every
# abandoned one, for 7. The fourth list, the seats that may have been paid twice, has the window
# of (c) and a limit of 300: each one is a search at the gateway. The fifth, the seats given back
# and never refunded, has the window of (b) and a limit of 100: each one is a refund.
CHECK_WINDOW = timedelta(days=60)
CANCELLED_CHECK_WINDOW = timedelta(days=7)
CHECK_LIMITS = {
    PaymentCheckList.CANCELLED: 200,
    PaymentCheckList.FAILED_REFUND: 100,
    PaymentCheckList.SEAT: 300,
    PaymentCheckList.DUPLICATE: 300,
    PaymentCheckList.GIVEN_BACK: 100,
}

# PROVISIONAL: when the checkout went live in production (merge of BP-55, 28/10/2026 20:15
# -03:00). A seat confirmed before it was paid at the counter or before the Mercado Pago
# integration and has no payment id, so (c) would report it every day. Change it here only.
CHECKOUT_LIVE_SINCE = datetime(2026, 10, 28, 20, 15)

# PROVISIONAL: when the refund on the spot went live (deploy of BP-70; set it to the merge time
# when it ships). Before it a player who gave a paid seat back was not refunded, so the job only
# refunds the seats signed up for since then, which were necessarily given back after it.
REFUND_ON_THE_SPOT_SINCE = datetime(2026, 11, 11)

# What the gateway says about a payment that no longer pays the seat.
_DEAD_PAYMENT_STATUSES = ("refunded", "charged_back", "cancelled")

APPROVED_ON_CANCELLED = "approved_payment_on_cancelled"
REFUND_FAILED = "refund_failed"
CONFIRMED_WITHOUT_PAYMENT = "confirmed_without_payment"
PAYMENT_NOT_APPROVED = "payment_not_approved"
COULD_NOT_CHECK = "could_not_check"
DUPLICATE_REFUND_FAILED = "duplicate_refund_failed"
GIVEN_BACK_REFUND_FAILED = "given_back_refund_failed"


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
    refunded: int = 0

    @property
    def truncated(self) -> bool:
        """Whether a limit left registrations out of the run"""
        return self.unchecked > 0


class PaymentReconciliationService:
    """Compares the paid registrations of the platform with what Mercado Pago says

    It reads, and changes two things: a second approved payment of a seat that the webhook did
    not refund is refunded here, as a duplicate, and a seat given back whose refund never
    happened is refunded as the cancellation would have. Everything else is only reported. The
    gateway is asked with the token of each store, outside any lock, and the limit of a run
    bounds the calls.
    """

    def __init__(
        self,
        repo: Optional[RegistrationsRepository] = None,
        payment_accounts_service: Optional[PaymentAccountsService] = None,
        mercado_pago_client: Optional[MercadoPagoClient] = None,
        registrations_service: Optional[RegistrationsService] = None,
    ):
        self._repo = repo or RegistrationsRepository()
        self._payment_accounts_service = payment_accounts_service or PaymentAccountsService()
        self._mercado_pago_client = mercado_pago_client or MercadoPagoClient()
        # Opened on first use: only a refund needs it.
        self._registrations_service = registrations_service

    def reconcile(self, *, limit: Optional[int] = None) -> Reconciliation:
        """Check the paid registrations of the last days against the gateway

        A store whose token cannot be had, or a gateway that does not answer, is a finding
        too: a check that could not be made must not read as a clean one.

        Args:
            limit (Optional[int]): how many registrations at most per list, CHECK_LIMITS when
                None
        Returns:
            Reconciliation: how many were checked, what was found, how many registrations the
                limits left out (each once) and how many refunds were made
        Raises:
            RepositoryException: when the registrations cannot be listed
        """
        reference = now()
        windows = {
            PaymentCheckList.CANCELLED: reference - CANCELLED_CHECK_WINDOW,
            PaymentCheckList.FAILED_REFUND: reference - CHECK_WINDOW,
            PaymentCheckList.SEAT: max(reference - CHECK_WINDOW, CHECKOUT_LIVE_SINCE),
            PaymentCheckList.DUPLICATE: max(reference - CHECK_WINDOW, CHECKOUT_LIVE_SINCE),
            PaymentCheckList.GIVEN_BACK: max(reference - CHECK_WINDOW, REFUND_ON_THE_SPOT_SINCE),
        }
        # The lists that refund are not checked: each one asks the gateway only what it needs.
        lists: dict[PaymentCheckList, list[PaymentCheck]] = {}
        left_out: set[int] = set()

        for which, since in windows.items():
            listed, cut = self._repo.list_payment_checks(
                which=which, since=since, limit=limit or CHECK_LIMITS[which]
            )
            lists[which] = listed
            left_out |= cut

        checks = [
            check
            for which, listed in lists.items()
            if which not in (PaymentCheckList.DUPLICATE, PaymentCheckList.GIVEN_BACK)
            for check in listed
        ]
        tokens: dict[int, Optional[str]] = {}
        findings = []

        for check in checks:
            kind, payment_id = self._check(check, tokens)

            if kind:
                self._report(
                    Finding(kind, check.registration_id, check.tournament_id, payment_id),
                    findings,
                )

        refunded = 0

        # Given back first: a duplicate search of the same row then skips the payment it holds.
        for check in lists[PaymentCheckList.GIVEN_BACK]:
            refunded += self._refund(
                lambda c=check: self._registrations().refund_given_back_seat(
                    registration_id=c.registration_id
                ),
                Finding(
                    GIVEN_BACK_REFUND_FAILED,
                    check.registration_id,
                    check.tournament_id,
                    check.payment_id,
                ),
                findings,
            )

        for check in lists[PaymentCheckList.DUPLICATE]:
            refunded += self._refund_duplicates(check, tokens, findings)

        return Reconciliation(
            checked=len(checks), findings=findings, unchecked=len(left_out), refunded=refunded
        )

    def _refund_duplicates(self, check: PaymentCheck, tokens: dict, findings: list) -> int:
        """Refund every other approved payment of the reference of a paid registration.

        Only a payment the gateway still says is `approved`, not the one the registration
        holds and with nothing refunded of it yet. The key of the refund is the one the
        webhook uses, so the two paths together refund once. A refund that fails is a
        finding, and the others go on.

        Args:
            check (PaymentCheck): registration holding a payment, with its reference
            tokens (dict): token of each store already asked for
            findings (list): findings of the run, filled here
        Returns:
            int: how many duplicate payments the gateway accepted to refund
        """
        payments = self._search(check, tokens)

        if payments is None:
            self._report(
                Finding(
                    COULD_NOT_CHECK, check.registration_id, check.tournament_id, check.payment_id
                ),
                findings,
            )

            return 0

        refunded = 0

        for payment in payments:
            if not self._is_duplicate(payment, check):
                continue

            payment_id = str(payment["id"])
            refunded += self._refund(
                lambda p=payment_id: self._registrations().refund_duplicate_payment(
                    registration_id=check.registration_id, payment_id=p
                ),
                Finding(
                    DUPLICATE_REFUND_FAILED, check.registration_id, check.tournament_id, payment_id
                ),
                findings,
            )

        return refunded

    def _refund(
        self, refund: Callable[[], Optional[bool]], failed: Finding, findings: list
    ) -> int:
        """Make one refund through the registrations service, and count it or report it.

        Args:
            refund (Callable[[], Optional[bool]]): the call, True when the gateway accepted it,
                None when there was nothing left to refund
            failed (Finding): what to report when it fails or the row cannot be read
            findings (list): findings of the run, filled here
        Returns:
            int: 1 when a refund was made, 0 otherwise
        """
        try:
            done = refund()
        except (NotFoundException, RepositoryException) as exc:
            logger.warning("Registration %s: %s", failed.registration_id, exc)
            done = False

        if done is None:
            return 0

        if not done:
            self._report(failed, findings)

            return 0

        logger.warning(
            "Refunded by the reconciliation: registration=%s tournament=%s payment=%s",
            failed.registration_id,
            failed.tournament_id,
            failed.payment_id or "-",
        )

        return 1

    def _search(self, check: PaymentCheck, tokens: dict) -> Optional[list]:
        """Ask the gateway for the payments of the reference of a registration.

        Args:
            check (PaymentCheck): registration with its reference
            tokens (dict): token of each store already asked for
        Returns:
            Optional[list]: the payments, None when the store has no usable token or the
                gateway did not answer
        """
        token = self._token(check.company_id, tokens)

        if not token:
            return None

        try:
            return self._mercado_pago_client.search_payments(
                external_reference=check.payment_reference, access_token=token
            )
        except requests.RequestException as exc:
            logger.warning(
                "Registration %s: the gateway did not answer: %s", check.registration_id, exc
            )

            return None

    @staticmethod
    def _is_duplicate(payment: object, check: PaymentCheck) -> bool:
        """Whether a payment of the search is a second one to refund.

        Args:
            payment (object): one entry of the search, as the gateway answers it
            check (PaymentCheck): the registration, with the payment it holds
        Returns:
            bool: True for an approved payment, not the held one, with nothing refunded of it
        """
        return (
            isinstance(payment, dict)
            and payment.get("status") == "approved"
            and payment.get("id") is not None
            and str(payment["id"]) != check.payment_id
            and not payment.get("transaction_amount_refunded")
        )

    def _registrations(self) -> RegistrationsService:
        """The service that refunds and tells the player, opened on first use.

        Returns:
            RegistrationsService: the service
        """
        self._registrations_service = self._registrations_service or RegistrationsService()

        return self._registrations_service

    @staticmethod
    def _report(finding: Finding, findings: list) -> None:
        """Log a finding and keep it, once: a registration of two lists reports it once.

        Args:
            finding (Finding): what was found
            findings (list): findings of the run
        """
        if finding in findings:
            return

        findings.append(finding)
        logger.error(
            "Reconciliation finding: type=%s registration=%s tournament=%s payment=%s",
            finding.kind,
            finding.registration_id,
            finding.tournament_id,
            finding.payment_id or "-",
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
