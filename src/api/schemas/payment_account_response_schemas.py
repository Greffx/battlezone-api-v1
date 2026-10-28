"""
@module: payment account response schemas
"""

from datetime import datetime
from typing import Optional

from api.schemas.common_schemas import ApiModel


class PaymentAccountResponse(ApiModel):
    """Whether a store has a Mercado Pago account connected. Never the tokens."""

    connected: bool
    connected_at: Optional[datetime] = None


class PaymentAccountConnectResponse(ApiModel):
    """Mercado Pago page where the store authorizes the platform."""

    authorization_url: str
