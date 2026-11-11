"""
@module: subscriptions.json repositories
"""

import logging
from datetime import datetime
from typing import Optional

from psycopg2 import errors

from application.domain.models.organizer import Organizer
from application.domain.models.plan import Plan
from application.domain.models.subscription import Subscription
from infrastructure.db.queries.subscription_queries import (
    APPLY_PAYMENT_TO_SUBSCRIPTION,
    CREATE_SUBSCRIPTION,
    GET_SUBSCRIPTION_BY_ID,
    GET_SUBSCRIPTION_BY_ORGANIZER,
    START_TRIAL_ON_PENDING_SUBSCRIPTION,
    UPDATE_SUBSCRIPTION,
)
from infrastructure.db.queries.subscription_checkout_queries import (
    MARK_SUBSCRIPTION_CHECKOUT_PAID,
)
from utils.exceptions.common_exceptions import DuplicateRecordException, RepositoryException
from utils.sql_db_utils import DbUtils

logger = logging.getLogger(__name__)


class SubscriptionsRepository:
    """Subscriptions repository."""

    def __init__(self, connection: Optional[DbUtils] = None):
        self._conn = connection or DbUtils.connect()

    def create(self, subscription: Subscription) -> Optional[Subscription]:
        """Creates subscription.

        Args:
            subscription (Subscription): subscription object
        Returns:
            Optional[Subscription]: subscription object
        Raises:
            DuplicateRecordException: the organizer already has a subscription (a
                request of the same organizer wrote it first)
            RepositoryException: when subscription is invalid
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    CREATE_SUBSCRIPTION,
                    {
                        "organizer_id": subscription.organizer.id,
                        "plan_id": subscription.plan.id,
                        "status": subscription.status.value,
                        "started_at": subscription.started_at,
                        "expires_at": subscription.expires_at,
                        "created_at": subscription.created_at,
                        "payment_reference": subscription.payment_reference,
                    },
                )
                subscription_id = cur.fetchone()["id"]

                cur.execute(
                    GET_SUBSCRIPTION_BY_ID,
                    {"id": subscription_id},
                )
                row = cur.fetchone()
                self._conn.commit()

                return self._build_subscription(row=row)
        except errors.UniqueViolation as exc:
            self._conn.rollback()
            raise DuplicateRecordException(
                f"The organizer already has a subscription: {exc}"
            ) from exc
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(
                f"Error while creating subscriptions.json: {exc}"
            ) from exc

    def get_by_id(
        self,
        subscription_id: int,
    ) -> Optional[Subscription]:
        """Gets subscription by id.

        Args:
            subscription_id (int): subscription id
        Returns:
            Optional[Subscription]: subscription object
        Raises:
            RepositoryException: when subscription_id is invalid
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    GET_SUBSCRIPTION_BY_ID,
                    {"id": subscription_id},
                )
                row = cur.fetchone()

                if row is None:
                    return None

                return self._build_subscription(row=row)
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(
                f"Error while searching subscriptions.json by id: {exc}"
            ) from exc

    def get_by_organizer_id(
        self,
        organizer_id: int,
    ) -> Optional[Subscription]:
        """Gets subscription by organizer id.

        Args:
            organizer_id (int): organizer id
        Returns:
            Optional[Subscription]: subscription object
        Raises:
            RepositoryException: when organizer_id is invalid
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    GET_SUBSCRIPTION_BY_ORGANIZER,
                    {"organizer_id": organizer_id},
                )
                row = cur.fetchone()

                if row is None:
                    return None

                return self._build_subscription(row=row)
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(
                f"Error while searching subscriptions.json by organizer: {exc}"
            ) from exc

    def update(
        self,
        subscription: Subscription,
    ) -> Subscription:
        """Updates subscription.

        Args:
            subscription (Subscription): subscription object
        Returns:
            Optional[Subscription]: subscription object
        Raises:
            RepositoryException: when subscription is invalid
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    UPDATE_SUBSCRIPTION,
                    {
                        "id": subscription.id,
                        "plan_id": subscription.plan.id,
                        "status": subscription.status.value,
                        "expires_at": subscription.expires_at,
                    },
                )
                cur.execute(
                    GET_SUBSCRIPTION_BY_ID,
                    {"id": subscription.id},
                )
                row = cur.fetchone()
                self._conn.commit()

                return self._build_subscription(row=row)
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(
                f"Error while updating subscriptions.json: {exc}"
            ) from exc

    def apply_payment(
        self,
        subscription_id: int,
        plan_id: int,
        checkout_id: int,
        payment_id: str,
        paid_at: datetime,
    ) -> Optional[Subscription]:
        """Marks a checkout as paid and renews the subscription for 30 days, together.

        One transaction, so a failure leaves the checkout open for the resent
        notification, and the guard on the checkout makes a notification that
        comes twice (or at the same time) apply once. The new expiry is worked out
        by the update itself, on the locked row: payments of the same organizer
        applied at the same time add up instead of overwriting each other.

        Args:
            subscription_id (int): subscription the checkout renews
            plan_id (int): plan of the checkout, which becomes the plan of the subscription
            checkout_id (int): checkout the payment belongs to
            payment_id (str): id of the payment at the gateway
            paid_at (datetime): when the payment was applied; the plan counts from here
                when it is no longer usable
        Returns:
            Optional[Subscription]: the subscription as stored, None when the
                checkout had already been applied
        Raises:
            RepositoryException: when the update fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    MARK_SUBSCRIPTION_CHECKOUT_PAID,
                    {"id": checkout_id, "payment_id": payment_id, "paid_at": paid_at},
                )

                if cur.rowcount == 0:
                    self._conn.rollback()
                    return None

                cur.execute(
                    APPLY_PAYMENT_TO_SUBSCRIPTION,
                    {"id": subscription_id, "plan_id": plan_id, "moment": paid_at},
                )
                cur.execute(GET_SUBSCRIPTION_BY_ID, {"id": subscription_id})
                row = cur.fetchone()
                self._conn.commit()

                return self._build_subscription(row=row)
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(
                f"Error while applying the payment to the subscription: {exc}"
            ) from exc

    def start_trial(
        self,
        subscription_id: int,
        plan_id: int,
        started_at: datetime,
        expires_at: datetime,
    ) -> Optional[Subscription]:
        """Turns a subscription that was never paid into the free plan, active.

        Args:
            subscription_id (int): subscription id
            plan_id (int): the free plan
            started_at (datetime): start of the plan
            expires_at (datetime): end of the plan
        Returns:
            Optional[Subscription]: the subscription as stored, None when it is no
                longer pending (a payment was applied, or the plan started, meanwhile)
        Raises:
            RepositoryException: when the update fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    START_TRIAL_ON_PENDING_SUBSCRIPTION,
                    {
                        "id": subscription_id,
                        "plan_id": plan_id,
                        "started_at": started_at,
                        "expires_at": expires_at,
                    },
                )

                if cur.rowcount == 0:
                    self._conn.rollback()
                    return None

                cur.execute(GET_SUBSCRIPTION_BY_ID, {"id": subscription_id})
                row = cur.fetchone()
                self._conn.commit()

                return self._build_subscription(row=row)
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(
                f"Error while starting the free plan: {exc}"
            ) from exc

    @staticmethod
    def _build_subscription(row: dict) -> Subscription:
        """Helper method to build subscription object.

        Args:
            row (dict): subscription row
        Returns:
            Subscription: subscription object
        """
        organizer = Organizer.model_validate(
            {
                "id": row["organizer_id"],
                "user_id": row["user_id"],
                "name": row["name"],
                "email": row["email"],
                "phone": row["phone"],
            }
        )

        plan = Plan.model_validate(
            {
                "id": row["plan_id"],
                "name": row["plan_name"],
                "price": row["plan_price"],
                "billing_period": row["plan_billing_period"],
                "company_limit": row["plan_company_limit"],
                "free_tournament_limit": row["plan_free_tournament_limit"],
                "active": row["plan_active"],
            }
        )

        return Subscription.model_validate(
            {**row, "organizer": organizer, "plan": plan}
        )
