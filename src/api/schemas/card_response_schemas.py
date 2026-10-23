"""
@module: card response schemas
"""

from pydantic import Field

from api.schemas.common_schemas import ApiModel


class CardResponse(ApiModel):
    """A card of the search, the same shape for every game."""

    api_id: str
    name: str
    image_url: str
    type: str
    set_name: str = Field(alias="set")
