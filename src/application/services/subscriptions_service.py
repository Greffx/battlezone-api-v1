"""
@module: subscriptions service class
"""

import logging
from datetime import datetime, timedelta
from http import HTTPStatus
from typing import Optional
from uuid import uuid4

import requests

from application.domain.enums.plan_state import PlanState
from application.domain.enums.subscription_status import SubscriptionStatus
from application.domain.models.organizer import Organizer
from application.domain.models.plan import Plan
from application.domain.models.subscription import Subscription
from application.domain.models.subscription_checkout import SubscriptionCheckout
from application.services.plans_service import PlansService
from infrastructure.clients.mercado_pago_client import MercadoPagoClient
from infrastructure.repositories.organizers_repository import (
    OrganizersRepository,
)
from infrastructure.repositories.subscription_checkouts_repository import (
    SubscriptionCheckoutsRepository,
)
from infrastructure.repositories.subscriptions_repository import (
    SubscriptionsRepository,
)
from utils.config import ApiConfig
from utils.datetime_utils import APP_TIMEZONE, now
from utils.exceptions.common_exceptions import (
    ConflictException,
    DuplicateRecordException,
    ExternalServiceException,
    SubscriptionException,
    SubscriptionInactiveException,
)

logger = logging.getLogger(__name__)

# How long the link of a plan checkout takes payments: an old link must not renew
# (or downgrade) the plan of somebody who forgot it.
CHECKOUT_VALIDITY = timedelta(days=7)


class SubscriptionsService:
    """Subscriptions service class"""

    def __init__(
        self,
        subscriptions_repository: Optional[SubscriptionsRepository] = None,
        organizers_repository: Optional[OrganizersRepository] = None,
        plans_service: Optional[PlansService] = None,
        mercado_pago_client: Optional[MercadoPagoClient] = None,
        checkouts_repository: Optional[SubscriptionCheckoutsRepository] = None,
    ):
        self._subscriptions_repository = (
            subscriptions_repository or SubscriptionsRepository()
        )
        self._plans_service = plans_service or PlansService()
        self._organizers_repository = organizers_repository or OrganizersRepository()
        self._mercado_pago_client = mercado_pago_client or MercadoPagoClient()
        self._checkouts_repository = (
            checkouts_repository or SubscriptionCheckoutsRepository()
        )

    def create_subscription(
        self,
        organizer: Organizer,
        plan_id: int,
    ) -> dict:
        """Start a plan: the free one at once, a paid one through a checkout

        A paid plan never touches the subscription that exists: the checkout is
        a row of its own, and only the approved payment changes the plan (see
        confirm_payment). An abandoned checkout therefore blocks nobody and
        takes nothing from the plan that still holds. The organizer who has no
        subscription yet gets one `pending`, which cannot use the platform.

        The free plan is for whoever never paid: no subscription, or one still
        `pending`, which it turns into an active free plan. Requests of the same
        organizer at the same time are settled by the database: whoever loses the
        race for the row reads it again (a paid checkout) or is told the free plan
        is taken.

        Args:
            organizer (Organizer): organizer object
            plan_id (int): plan id
        Returns:
            dict with the subscription and the checkout_url, None on a free plan
        Raises:
            SubscriptionException if any validation fails
            ConflictException: 409 when the plan is still in order (subscription_active)
                or the free plan is asked for a second time (trial_used)
            ExternalServiceException: 503 when the payment gateway is unreachable
        """
        plan = self._plans_service.get_available(plan_id=plan_id)

        if not plan:
            raise SubscriptionException("Plan not found.")

        if not plan.active:
            raise SubscriptionException("Plan is not available.")

        existing = self._subscriptions_repository.get_by_organizer_id(
            organizer_id=organizer.id
        )
        state = existing.state() if existing else PlanState.NONE

        if state == PlanState.ACTIVE:
            raise ConflictException(
                "Seu plano está em dia. A renovação abre 5 dias antes do vencimento.",
                reason="subscription_active",
            )

        started = now()

        # A free plan never goes through the payment gateway, and it is only a start.
        if plan.price == 0:
            if state not in (PlanState.NONE, PlanState.PENDING):
                raise ConflictException(
                    "O plano gratuito é só para começar. Escolha um plano pago.",
                    reason="trial_used",
                )

            return {
                "subscription": self._start_free_plan(
                    organizer=organizer, plan=plan, existing=existing, started=started
                ),
                "checkout_url": None,
            }

        # Our own reference, sent as the external_reference of the checkout:
        # the gateway hands it back on the payment, which is how the webhook
        # finds the checkout.
        reference = str(uuid4())

        try:
            preference = self._mercado_pago_client.create_preference(
                title=f"BattleZone - plano {plan.name}",
                unit_price=plan.price / 100,
                external_reference=reference,
                back_url=ApiConfig.checkout_return_url(),
                notification_url=ApiConfig.mercado_pago_notification_url(),
                expires_at=(started + CHECKOUT_VALIDITY).replace(tzinfo=APP_TIMEZONE),
            )
        except requests.RequestException as exc:
            logger.error("Mercado Pago checkout failed: %s", exc)
            raise ExternalServiceException(
                "The payment gateway is unavailable. Try again later."
            ) from exc

        if not existing:
            logger.info("Creating pending subscription for organizer %s.", organizer.id)
            try:
                existing = self._subscriptions_repository.create(
                    subscription=Subscription(
                        organizer=organizer,
                        plan=plan,
                        status=SubscriptionStatus.PENDING,
                        started_at=started,
                        expires_at=started,
                        created_at=started,
                    )
                )
            except DuplicateRecordException:
                # Another request of this organizer got the row first: use it.
                existing = self._subscriptions_repository.get_by_organizer_id(
                    organizer_id=organizer.id
                )

        self._checkouts_repository.create(
            SubscriptionCheckout(
                organizer_id=organizer.id,
                plan=plan,
                reference=reference,
                amount_cents=plan.price,
                created_at=started,
            )
        )

        return {
            "subscription": existing,
            "checkout_url": preference["init_point"],
        }

    def _start_free_plan(
        self,
        organizer: Organizer,
        plan: Plan,
        existing: Optional[Subscription],
        started: datetime,
    ) -> Subscription:
        """Give the free plan for 30 days to an organizer who never paid

        Args:
            organizer (Organizer): organizer object
            plan (Plan): the free plan
            existing (Optional[Subscription]): the pending subscription, None when there is none
            started (datetime): start of the plan
        Returns:
            Subscription: the active subscription
        Raises:
            ConflictException: 409 trial_used when another request got the plan first
        """
        expires_at = started + timedelta(days=30)

        try:
            if existing:
                subscription = self._subscriptions_repository.start_trial(
                    subscription_id=existing.id,
                    plan_id=plan.id,
                    started_at=started,
                    expires_at=expires_at,
                )
            else:
                subscription = self._subscriptions_repository.create(
                    Subscription(
                        organizer=organizer,
                        plan=plan,
                        status=SubscriptionStatus.ACTIVE,
                        started_at=started,
                        expires_at=expires_at,
                        created_at=started,
                    )
                )
        except DuplicateRecordException:
            subscription = None

        if subscription is None:
            raise ConflictException(
                "O plano gratuito é só para começar. Escolha um plano pago.",
                reason="trial_used",
            )

        return subscription

    def get_subscription_by_id(
        self,
        subscription_id: int,
    ) -> Subscription:
        """Get subscriptions by id

        Args:
            subscription_id (int): subscriptions id
        Returns:
            Subscription object
        Raises:
            SubscriptionException if any validation fails
        """

        subscription = self._subscriptions_repository.get_by_id(
            subscription_id=subscription_id
        )

        if not subscription:
            raise SubscriptionException("Subscription not found.")

        return subscription

    def get_subscription_by_organizer_id(
        self,
        organizer_id: int,
    ) -> Subscription:
        """Get subscriptions by organizer

        Args:
            organizer_id (int): organizer id
        Returns:
            Subscription object
        Raises:
            SubscriptionInactiveException: 403, the organizer has no plan (state none)
        """

        subscription = self._subscriptions_repository.get_by_organizer_id(
            organizer_id=organizer_id
        )

        if not subscription:
            raise SubscriptionInactiveException(PlanState.NONE)

        return subscription

    def find_subscription_by_organizer_id(
        self,
        organizer_id: int,
    ) -> Optional[Subscription]:
        """Get the subscription of an organizer, None when there is none

        Args:
            organizer_id (int): organizer id
        Returns:
            Optional[Subscription]: subscription object
        """
        return self._subscriptions_repository.get_by_organizer_id(
            organizer_id=organizer_id
        )

    def confirm_payment(
        self,
        payment_id: str,
    ) -> Optional[Subscription]:
        """Apply the checkout a gateway payment pays for

        The payment is read back from the gateway, never taken from the
        notification. The amount must be the one the checkout asked for. The
        plan of the checkout becomes the plan of the organizer, for 30 days
        counted from the end of the plan that still holds, or from now when
        none does; the repository works that out on the locked row, so payments
        applied at the same time all count. A notification may arrive more than
        once, so a checkout already applied extends nothing.

        Args:
            payment_id (str): payment id received on the webhook
        Returns:
            Optional[Subscription]: the subscription, or None when nothing was activated
        Raises:
            ExternalServiceException: 503 when the payment gateway is unreachable,
                so the gateway resends the notification later
        """
        try:
            payment = self._mercado_pago_client.get_payment(payment_id=payment_id)
        except requests.HTTPError as exc:
            # An unknown payment, such as the test notification of the panel, is
            # an answer, not an outage: a 503 would make the gateway resend it forever.
            if exc.response is not None and exc.response.status_code == HTTPStatus.NOT_FOUND:
                logger.warning("Payment %s is unknown to the gateway.", payment_id)
                return None
            logger.error("Mercado Pago payment %s could not be read: %s", payment_id, exc)
            raise ExternalServiceException(
                "The payment gateway is unavailable. Try again later."
            ) from exc
        except requests.RequestException as exc:
            logger.error("Mercado Pago payment %s could not be read: %s", payment_id, exc)
            raise ExternalServiceException(
                "The payment gateway is unavailable. Try again later."
            ) from exc

        if payment.get("status") != "approved":
            logger.info(
                "Payment %s is %s, nothing to activate.", payment_id, payment.get("status")
            )
            return None

        checkout = self._checkouts_repository.get_by_reference(
            reference=payment.get("external_reference")
        )

        if not checkout:
            logger.warning("Payment %s matches no checkout.", payment_id)
            return None

        paid_cents = round(float(payment.get("transaction_amount") or 0) * 100)

        if paid_cents != checkout.amount_cents:
            logger.error(
                "Payment %s paid %s cents and checkout %s asked %s: not applied.",
                payment_id,
                paid_cents,
                checkout.id,
                checkout.amount_cents,
            )
            return None

        subscription = self._subscriptions_repository.get_by_organizer_id(
            organizer_id=checkout.organizer_id
        )

        if not subscription:
            logger.error("Checkout %s has no subscription to renew.", checkout.id)
            return None

        if checkout.paid_at:
            logger.info("Checkout %s was already applied.", checkout.id)
            return subscription

        logger.info("Applying checkout %s to subscription %s.", checkout.id, subscription.id)
        # None: a resent notification got there first, and nothing was activated here.
        return self._subscriptions_repository.apply_payment(
            subscription_id=subscription.id,
            plan_id=checkout.plan.id,
            checkout_id=checkout.id,
            payment_id=str(payment_id),
            paid_at=now(),
        )

    def validate_subscription(
        self,
        organizer_id: int,
    ) -> bool:
        """Validate subscriptions

        Args:
            organizer_id (int): organizer id
        Returns:
            subscriptions validation status
        """

        subscription = self.get_subscription_by_organizer_id(organizer_id)
        return subscription.can_use_platform()
