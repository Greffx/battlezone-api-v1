"""
@module: subscriptions.json response schemas
"""

from datetime import datetime
from typing import Optional

from api.schemas.common_schemas import ApiModel


class SubscriptionResponse(ApiModel):
    """
    Subscription response schema

    An organizer with no plan gets `state` none, `can_renew` true and nothing else.
    `state` is none, pending, active, expiring or expired; `days_left` is rounded up
    and 0 once the plan expired; `plan_price` is in reais.
    """

    id: Optional[int] = None
    organizer_id: Optional[int] = None
    plan_id: Optional[int] = None
    status: Optional[str] = None
    started_at: Optional[datetime] = None
    expires_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    state: str
    days_left: Optional[int] = None
    can_renew: bool
    plan_name: Optional[str] = None
    plan_price: Optional[float] = None

class CreateSubscriptionResponse(ApiModel):
    """Create subscription response schema"""
    subscription: SubscriptionResponse
    checkout_url: Optional[str] = None
