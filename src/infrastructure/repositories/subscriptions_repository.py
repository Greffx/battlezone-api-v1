"""
@module: subscriptions.json repositories
"""

import logging
from typing import Optional

from application.domain.models.organizer import Organizer
from application.domain.models.plan import Plan
from application.domain.models.subscription import Subscription
from infrastructure.db.queries.subscription_queries import (
    CREATE_SUBSCRIPTION,
    GET_SUBSCRIPTION_BY_ID,
    GET_SUBSCRIPTION_BY_ORGANIZER,
    UPDATE_SUBSCRIPTION,
    GET_SUBSCRIPTION_BY_PAYMENT_REFERENCE,
)
from utils.exceptions.common_exceptions import RepositoryException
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

    def get_by_payment_reference(
        self,
        payment_reference: str,
    ) -> Optional[Subscription]:
        """Gets subscription by payment reference.

        Args:
            payment_reference (str): payment reference
        Returns:
            Optional[Subscription]: subscription object
        Raises:
            RepositoryException: when payment reference is invalid
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    GET_SUBSCRIPTION_BY_PAYMENT_REFERENCE,
                    {"payment_reference": payment_reference},
                )

                row = cur.fetchone()

                if row is None:
                    return None

                return self._build_subscription(row=row)

        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(
                f"Error while searching subscription by payment reference: {exc}"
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
                "abacate_product_id": row["abacate_product_id"],
                "active": row["plan_active"],
            }
        )

        return Subscription.model_validate(
            {**row, "organizer": organizer, "plan": plan}
        )
