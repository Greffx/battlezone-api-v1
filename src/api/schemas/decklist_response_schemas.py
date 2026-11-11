"""
@module: decklist response schemas
"""

from datetime import datetime
from typing import Optional

from api.schemas.common_schemas import ApiModel


class DecklistCardResponse(ApiModel):
    """One card of the list, as it was sent."""

    api_id: str
    name: str
    image_url: str
    section: str
    qty: int
    oracle_name: Optional[str] = None


class DecklistResponse(ApiModel):
    """Decklist of the logged-in player; `submittedAt` is null while it is a draft."""

    registration_id: int
    cards: list[DecklistCardResponse]
    submitted_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
