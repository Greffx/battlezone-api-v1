"""
@module: decklist mapper

Translates the decklist between the request and response DTOs and the domain model.
"""

from api.schemas.decklist_request_schemas import DecklistRequest
from api.schemas.decklist_response_schemas import DecklistCardResponse, DecklistResponse
from application.domain.models.decklist import Decklist, DecklistCard


def to_cards(request: DecklistRequest) -> list[DecklistCard]:
    """Map the cards of the request to the domain.

    Args:
        request (DecklistRequest): body of the save or the send
    Returns:
        list[DecklistCard]: cards of the list
    """
    return [DecklistCard(**card.model_dump()) for card in request.cards]


def to_card_response(card: DecklistCard) -> DecklistCardResponse:
    """Map one card of a list to its DTO.

    Args:
        card (DecklistCard): card of a list
    Returns:
        DecklistCardResponse: card as answered
    """
    return DecklistCardResponse(
        api_id=card.api_id,
        name=card.name,
        image_url=card.image_url,
        section=card.section.value,
        qty=card.qty,
        oracle_name=card.oracle_name,
    )


def to_response(decklist: Decklist) -> DecklistResponse:
    """Map the domain decklist to the player DTO.

    Args:
        decklist (Decklist): decklist of a registration
    Returns:
        DecklistResponse: decklist as the player sees it
    """
    return DecklistResponse(
        registration_id=decklist.registration_id,
        cards=[to_card_response(card) for card in decklist.cards],
        submitted_at=decklist.submitted_at,
        updated_at=decklist.updated_at,
    )
