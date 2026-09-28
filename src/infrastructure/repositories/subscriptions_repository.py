"""
@module: subscriptions.json repositories
"""

import logging
from typing import Optional

from application.domain.models.subscription import Subscription
from infrastructure.db.queries.subscription_queries import (
    CREATE_SUBSCRIPTION,
    GET_SUBSCRIPTION_BY_ID,
    GET_SUBSCRIPTION_BY_ORGANIZER,
    UPDATE_SUBSCRIPTION,
)
from utils.exceptions.common_exceptions import RepositoryException
from utils.sql_db_utils import DbUtils

logger = logging.getLogger(__name__)


class SubscriptionsRepository:
    """Subscriptions repository."""

    def __init__(self, connection: Optional[DbUtils] = None):
        self._conn = connection or DbUtils.connect()

    def create(self, subscription: Subscription) -> Subscription:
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
                    },
                )
                subscription_id = cur.fetchone()["id"]

                cur.execute(
                    GET_SUBSCRIPTION_BY_ID,
                    {"id": subscription_id},
                )
                row = cur.fetchone()
                self._conn.commit()

                return Subscription.from_dict(row)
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
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    GET_SUBSCRIPTION_BY_ID,
                    {"id": subscription_id},
                )
                row = cur.fetchone()

                return Subscription.from_dict(row) if row else None
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(
                f"Error while searching subscriptions.json by id: {exc}"
            ) from exc

    def get_by_organizer_id(
        self,
        organizer_id: int,
    ) -> Optional[Subscription]:
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    GET_SUBSCRIPTION_BY_ORGANIZER,
                    {"organizer_id": organizer_id},
                )
                row = cur.fetchone()

                return Subscription.from_dict(row) if row else None
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(
                f"Error while searching subscriptions.json by organizer: {exc}"
            ) from exc

    def update(
        self,
        subscription: Subscription,
    ) -> Subscription:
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

                return Subscription.from_dict(row)
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(
                f"Error while updating subscriptions.json: {exc}"
            ) from exc
