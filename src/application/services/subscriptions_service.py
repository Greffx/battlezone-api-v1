"""
@module: subscriptions service class
"""

import logging
from datetime import timedelta
from http import HTTPStatus
from typing import Optional
from uuid import uuid4

import requests

from application.domain.enums.subscription_status import SubscriptionStatus
from application.domain.models.organizer import Organizer
from application.domain.models.subscription import Subscription
from application.services.plans_service import PlansService
from infrastructure.clients.mercado_pago_client import MercadoPagoClient
from infrastructure.repositories.organizers_repository import (
    OrganizersRepository,
)
from infrastructure.repositories.subscriptions_repository import (
    SubscriptionsRepository,
)
from utils.config import ApiConfig
from utils.datetime_utils import now
from utils.exceptions.common_exceptions import (
    ExternalServiceException,
    SubscriptionException,
)

logger = logging.getLogger(__name__)


class SubscriptionsService:
    """Subscriptions service class"""

    def __init__(
        self,
        subscriptions_repository: Optional[SubscriptionsRepository] = None,
        organizers_repository: Optional[OrganizersRepository] = None,
        plans_service: Optional[PlansService] = None,
        mercado_pago_client: Optional[MercadoPagoClient] = None,
    ):
        self._subscriptions_repository = (
            subscriptions_repository or SubscriptionsRepository()
        )
        self._plans_service = plans_service or PlansService()
        self._organizers_repository = organizers_repository or OrganizersRepository()
        self._mercado_pago_client = mercado_pago_client or MercadoPagoClient()

    def create_subscription(
        self,
        organizer: Organizer,
        plan_id: int,
    ) -> dict:
        """Create subscriptions

        Args:
            organizer (Organizer): organizer object
            plan_id (int): plan id
        Returns:
            dict with the subscription and the checkout_url, None on a free plan
        Raises:
            SubscriptionException if any validation fails
            ExternalServiceException: 503 when the payment gateway is unreachable
        """
        plan = self._plans_service.get_available(plan_id=plan_id)

        if not plan:
            raise SubscriptionException("Plan not found.")

        if not plan.active:
            raise SubscriptionException("Plan is not available.")

        existing_subscription = self._subscriptions_repository.get_by_organizer_id(
            organizer_id=organizer.id
        )

        if existing_subscription:
            logger.info("Subscription already exists.")
            raise SubscriptionException("Organizer already has a subscriptions.")

        started = now()

        # A free plan never goes through the payment gateway.
        if plan.price == 0:
            subscription = Subscription(
                organizer=organizer,
                plan=plan,
                status=SubscriptionStatus.ACTIVE,
                started_at=started,
                expires_at=started + timedelta(days=30),
                created_at=started,
                payment_reference=None,
            )

            subscription = self._subscriptions_repository.create(subscription)

            return {
                "subscription": subscription,
                "checkout_url": None,
            }

        # Our own reference, sent as the external_reference of the checkout:
        # the gateway hands it back on the payment, which is how the webhook
        # finds the subscription.
        payment_reference = str(uuid4())

        try:
            preference = self._mercado_pago_client.create_preference(
                title=f"BattleZone - plano {plan.name}",
                unit_price=plan.price / 100,
                external_reference=payment_reference,
                back_url=ApiConfig.checkout_return_url(),
                notification_url=ApiConfig.mercado_pago_notification_url(),
            )
        except requests.RequestException as exc:
            logger.error("Mercado Pago checkout failed: %s", exc)
            raise ExternalServiceException(
                "The payment gateway is unavailable. Try again later."
            ) from exc

        subscription = Subscription(
            organizer=organizer,
            plan=plan,
            status=SubscriptionStatus.PENDING,
            started_at=started,
            expires_at=started + timedelta(days=30),
            created_at=started,
            payment_reference=payment_reference,
        )

        logger.info("Creating pending subscription for organizer %s.", organizer.id)
        subscription = self._subscriptions_repository.create(subscription=subscription)

        return {
            "subscription": subscription,
            "checkout_url": preference["init_point"],
        }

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
            SubscriptionException if any validation fails
        """

        subscription = self._subscriptions_repository.get_by_organizer_id(
            organizer_id=organizer_id
        )

        if not subscription:
            raise SubscriptionException("Subscription not found.")

        return subscription

    def confirm_payment(
        self,
        payment_id: str,
    ) -> Optional[Subscription]:
        """Activate the subscription a gateway payment pays for

        The payment is read back from the gateway, never taken from the
        notification. A notification may arrive more than once, so a
        subscription that is already active is left as it is.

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

        subscription = self._subscriptions_repository.get_by_payment_reference(
            payment_reference=payment.get("external_reference")
        )

        if not subscription:
            logger.warning("Payment %s matches no subscription.", payment_id)
            return None

        if subscription.status == SubscriptionStatus.ACTIVE:
            logger.info("Subscription %s is already active.", subscription.id)
            return subscription

        #monthly like, need to think if we need annually
        subscription.status = SubscriptionStatus.ACTIVE
        subscription.expires_at = now() + timedelta(days=30)

        logger.info("Activating subscription %s.", subscription.id)
        return self._subscriptions_repository.update(subscription)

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
