"""
@module: card mapper

Translates the domain card to the response DTO.
"""

from api.schemas.card_response_schemas import CardResponse
from application.domain.models.card import Card


def to_response(card: Card) -> CardResponse:
    """Map a domain card to the DTO of the search.

    Args:
        card (Card): card found
    Returns:
        CardResponse: card as the deck builder shows it
    """
    return CardResponse(
        api_id=card.api_id,
        name=card.name,
        image_url=card.image_url,
        type=card.type,
        set_name=card.set_name,
    )
