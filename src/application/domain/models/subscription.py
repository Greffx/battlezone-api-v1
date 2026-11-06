"""
@module: subscriptions.json domain
"""

import math
from datetime import datetime, timedelta
from typing import Optional

from pydantic import BaseModel

from application.domain.enums.plan_state import PlanState
from application.domain.enums.subscription_status import SubscriptionStatus
from application.domain.models.organizer import Organizer
from application.domain.models.plan import Plan
from utils.datetime_utils import now

# A usable plan can be renewed from this long before it expires.
RENEWAL_WINDOW = timedelta(days=5)


class Subscription(BaseModel):
    """Subscription linked to an organizer and a plan."""

    id: Optional[int] = None
    organizer: Organizer
    plan: Plan
    status: SubscriptionStatus
    started_at: datetime
    expires_at: datetime
    created_at: datetime
    payment_reference: Optional[str] = None

    def is_active(self) -> bool:
        return (
            self.status == SubscriptionStatus.ACTIVE
            and self.expires_at > now()
        )

    def can_use_platform(self) -> bool:
        return (
            self.status
            in (
                SubscriptionStatus.TRIAL,
                SubscriptionStatus.ACTIVE,
            )
            and self.expires_at > now()
        )

    def state(self, moment: Optional[datetime] = None) -> PlanState:
        """Where the plan stands at a moment (now by default); the none state is no row

        Args:
            moment (Optional[datetime]): naive platform time to judge at
        Returns:
            PlanState: pending, active, expiring (up to 5 days left, inclusive) or expired
        """
        moment = moment or now()

        if self.status == SubscriptionStatus.PENDING:
            return PlanState.PENDING

        if not (
            self.status in (SubscriptionStatus.TRIAL, SubscriptionStatus.ACTIVE)
            and self.expires_at > moment
        ):
            return PlanState.EXPIRED

        if self.expires_at - moment <= RENEWAL_WINDOW:
            return PlanState.EXPIRING

        return PlanState.ACTIVE

    def days_left(self, moment: Optional[datetime] = None) -> int:
        """Days until the plan expires, rounded up; 0 once it did

        Args:
            moment (Optional[datetime]): naive platform time to count from
        Returns:
            int: whole days left
        """
        seconds = (self.expires_at - (moment or now())).total_seconds()

        return max(0, math.ceil(seconds / 86400))
