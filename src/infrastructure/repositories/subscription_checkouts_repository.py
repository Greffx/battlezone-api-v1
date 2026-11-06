"""
@module: subscription checkouts repository
"""

import logging
from typing import Optional

from application.domain.models.plan import Plan
from application.domain.models.subscription_checkout import SubscriptionCheckout
from infrastructure.db.queries.subscription_checkout_queries import (
    CREATE_SUBSCRIPTION_CHECKOUT,
    GET_SUBSCRIPTION_CHECKOUT_BY_REFERENCE,
)
from utils.exceptions.common_exceptions import RepositoryException
from utils.sql_db_utils import DbUtils

logger = logging.getLogger(__name__)


class SubscriptionCheckoutsRepository:
    """Subscription checkouts repository."""

    def __init__(self, connection: Optional[DbUtils] = None):
        self._conn = connection or DbUtils.connect()

    def create(self, checkout: SubscriptionCheckout) -> None:
        """Stores a checkout that was just opened.

        Args:
            checkout (SubscriptionCheckout): checkout object
        Raises:
            RepositoryException: when the checkout cannot be written
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    CREATE_SUBSCRIPTION_CHECKOUT,
                    {
                        "organizer_id": checkout.organizer_id,
                        "plan_id": checkout.plan.id,
                        "reference": checkout.reference,
                        "amount_cents": checkout.amount_cents,
                        "created_at": checkout.created_at,
                    },
                )
                self._conn.commit()
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(
                f"Error while creating subscription checkout: {exc}"
            ) from exc

    def get_by_reference(self, reference: Optional[str]) -> Optional[SubscriptionCheckout]:
        """Gets the checkout a payment refers to.

        Args:
            reference (Optional[str]): the external_reference the payment came back with
        Returns:
            Optional[SubscriptionCheckout]: checkout object, None when there is none
        Raises:
            RepositoryException: when the search fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    GET_SUBSCRIPTION_CHECKOUT_BY_REFERENCE, {"reference": reference}
                )
                row = cur.fetchone()

                if row is None:
                    return None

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

                return SubscriptionCheckout.model_validate({**row, "plan": plan})
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(
                f"Error while searching subscription checkout by reference: {exc}"
            ) from exc
