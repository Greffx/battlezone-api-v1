"""
@module: subscriptions.json response schemas
"""

from datetime import datetime
from typing import Optional

from api.schemas.common_schemas import ApiModel


class SubscriptionResponse(ApiModel):
    """
    Subscription response schema
    """

    id: int
    organizer_id: int
    plan_id: int
    status: str
    started_at: datetime
    expires_at: datetime
    created_at: datetime

class CreateSubscriptionResponse(ApiModel):
    """Create subscription response schema"""
    subscription: SubscriptionResponse
    checkout_url: Optional[str] = None
