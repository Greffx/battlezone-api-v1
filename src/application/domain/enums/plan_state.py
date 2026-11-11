"""
@module: plan state enum
"""
from enum import StrEnum


class PlanState(StrEnum):
    """
    Where the plan of an organizer stands today; calculated, never stored
    """

    NONE = "none"
    PENDING = "pending"
    ACTIVE = "active"
    EXPIRING = "expiring"
    EXPIRED = "expired"
