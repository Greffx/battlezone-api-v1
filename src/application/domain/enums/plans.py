"""
@module: plans enums
"""

from enum import StrEnum
from typing import Optional


class Plan(StrEnum):
    """Subscription plans available to an organizer."""

    NORMAL = "normal"
    GOLD = "gold"
    DIAMOND = "diamond"


COMPANY_LIMIT: dict[Plan, Optional[int]] = {
    Plan.NORMAL: 1,
    Plan.GOLD: 3,
    Plan.DIAMOND: None,
}


def company_limit(plan: Plan) -> Optional[int]:
    """Maximum number of active companies allowed by a plan.

    Args:
        plan (Plan): plan of the organizer
    Returns:
        Optional[int]: company limit, or None when unlimited
    """
    return COMPANY_LIMIT[plan]
