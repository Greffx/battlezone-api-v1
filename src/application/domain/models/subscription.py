"""
@module: subscriptions.json domain
"""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel

from application.domain.enums.subscription_status import SubscriptionStatus
from application.domain.models.organizer import Organizer
from application.domain.models.plan import Plan
from utils.datetime_utils import now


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
