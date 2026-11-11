"""
@module: payment check domain
"""

from enum import Enum
from typing import Optional

from pydantic import BaseModel

from application.domain.enums.refund_status import RefundStatus
from application.domain.enums.registration_status import RegistrationStatus


class PaymentCheckList(str, Enum):
    """The lists of registrations the reconciliation reads, each with its own window"""

    CANCELLED = "cancelled"
    FAILED_REFUND = "failed_refund"
    SEAT = "seat"
    DUPLICATE = "duplicate"
    GIVEN_BACK = "given_back"


class PaymentCheck(BaseModel):
    """A paid registration the daily reconciliation has to look at

    Only what the check needs: where it is, what the platform stored about its payment, and
    the store whose token the gateway is asked with.
    """

    registration_id: int
    tournament_id: int
    company_id: int
    status: RegistrationStatus
    payment_reference: Optional[str] = None
    payment_id: Optional[str] = None
    refund_status: Optional[RefundStatus] = None
