"""
@module: subscriptions service class
"""

import logging
from datetime import timedelta
from typing import Optional

from application.domain.enums.subscription_status import SubscriptionStatus
from application.domain.models.organizer import Organizer
from application.domain.models.subscription import Subscription
from application.services.plans_service import PlansService
from infrastructure.clients.abacate_pay_client import AbacatePayClient
from infrastructure.repositories.organizers_repository import (
    OrganizersRepository,
)
from infrastructure.repositories.subscriptions_repository import (
    SubscriptionsRepository,
)
from utils.datetime_utils import now
from utils.exceptions.common_exceptions import (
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
        abacate_pay_client: Optional[AbacatePayClient] = None,
    ):
        self._subscriptions_repository = (
            subscriptions_repository or SubscriptionsRepository()
        )
        self._plans_service = plans_service or PlansService()
        self._organizers_repository = organizers_repository or OrganizersRepository()
        self._abacate_pay_client = abacate_pay_client or AbacatePayClient()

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
            dict with subscription info and checkout info
        Raises:
            SubscriptionException if any validation fails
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

        # trial plan we are going to take care of it, no need to get payment gateway involve
        if not plan.abacate_product_id:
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
                "checkout": None,
            }

        checkout = self._abacate_pay_client.create_checkout(
            product_id=plan.abacate_product_id, external_id=f"organizer-{organizer.id}"
        )

        subscription = Subscription(
            organizer=organizer,
            plan=plan,
            status=SubscriptionStatus.PENDING,
            started_at=started,
            expires_at=started + timedelta(days=30),
            created_at=started,
            payment_reference=checkout["data"]["id"],
        )

        subscription = self._subscriptions_repository.create(subscription=subscription)

        logger.info("Subscription created successfully.")

        return {
            "subscription": subscription,
            "checkout": checkout,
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

    def activate_subscription_by_payment_reference(
        self,
        payment_reference: str,
    ) -> Subscription:
        """Activate subscription by payment reference

        Args:
            payment_reference (str): payment reference
        Returns:
            Subscription object
        Raises:
            SubscriptionException if any validation fails
        """

        subscription = self._subscriptions_repository.get_by_payment_reference(
            payment_reference=payment_reference
        )

        if not subscription:
            raise SubscriptionException("Subscription not found.")

        #monthly like, need to think if we need annually
        subscription.status = SubscriptionStatus.ACTIVE
        subscription.expires_at = now() + timedelta(days=30)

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
