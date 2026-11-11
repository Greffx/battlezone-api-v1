"""
@module: payment account domain
"""

from datetime import datetime, timedelta
from typing import Optional

from pydantic import BaseModel

# How early a token is renewed before it expires. Renewal is lazy: it happens
# when the token is about to be used, so the margin covers a store that goes
# a few days without selling a seat.
REFRESH_MARGIN = timedelta(days=7)


class PaymentAccount(BaseModel):
    """Mercado Pago account a store connected to receive its entry fees.

    The tokens are plain here: the repository encrypts them on the way to
    the table and decrypts them on the way back.
    """

    id: Optional[int] = None
    company_id: int
    mp_user_id: int
    access_token: str
    refresh_token: str
    expires_at: datetime
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    # When the gateway turned the connection down for good; None is a good connection.
    reconnect_required_at: Optional[datetime] = None

    @property
    def needs_reconnect(self) -> bool:
        """Whether the store has to connect again before this account is used.

        Returns:
            bool: True when the connection was marked as lost
        """
        return self.reconnect_required_at is not None

    def needs_refresh(self, now: datetime) -> bool:
        """Whether the token has to be renewed before it is used.

        Args:
            now (datetime): reference time
        Returns:
            bool: True when it expires in less than seven days, or already expired
        """
        return self.expires_at - now < REFRESH_MARGIN
