"""
@module: plan domain
"""

from typing import Optional

from pydantic import BaseModel


class Plan(BaseModel):
    """Subscription plan an organizer can hold.

    A None company_limit means unlimited. Inactive plans cannot be chosen
    anymore, but organizers already on them keep them.
    """

    id: Optional[int] = None
    name: str
    price: int
    billing_period: str
    company_limit: Optional[int] = None
    active: bool = True
    abacate_product_id: Optional[str] = None
