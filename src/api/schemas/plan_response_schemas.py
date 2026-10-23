"""
@module: plan response schemas
"""

from typing import Optional

from api.schemas.common_schemas import ApiModel


class PlanResponse(ApiModel):
    """Subscription plan as returned by the API."""

    id: Optional[int] = None
    name: str
    price: float
    billing_period: str
    company_limit: Optional[int] = None
    free_tournament_limit: Optional[int] = None
    active: bool
