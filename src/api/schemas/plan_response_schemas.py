"""
@module: plan response schemas
"""

from typing import Optional

from api.schemas.common_schemas import ApiModel


class PlanResponse(ApiModel):
    """Subscription plan as returned by the API."""

    id: int
    name: str
    price: float
    billing_period: str
    company_limit: Optional[int] = None
    active: bool
