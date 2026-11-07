"""
@module: subscription checkout domain
"""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel

from application.domain.models.plan import Plan


class SubscriptionCheckout(BaseModel):
    """One checkout opened for a plan: what was asked, for how much, and whether it was paid.

    The plan and the amount are those of the moment the checkout opened, so a plan
    repriced afterwards does not change what this payment is worth.
    """

    id: Optional[int] = None
    organizer_id: int
    plan: Plan
    reference: str
    amount_cents: int
    created_at: datetime
    paid_at: Optional[datetime] = None
    payment_id: Optional[str] = None
