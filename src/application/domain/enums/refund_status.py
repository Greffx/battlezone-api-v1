"""
@module: refund_status
"""

from enum import StrEnum


class RefundStatus(StrEnum):
    """Outcome of the refund of a registration payment.

    `failed` is the one somebody has to resolve by hand: the gateway refused
    it, usually because the store had no balance left.
    """

    REFUNDED = "refunded"
    FAILED = "failed"
