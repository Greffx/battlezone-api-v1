"""
@module: card_controller
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from api.mappers import card_mapper
from api.schemas.card_request_schemas import CardSearchRequest
from api.schemas.card_response_schemas import CardResponse
from api.validation.user_auth import get_current_user
from application.services.cards_service import CardsService

# Logged-in only, so the API does not become an open proxy for the card APIs.
card_controller = APIRouter(
    prefix="/cards", tags=["cards"], dependencies=[Depends(get_current_user)]
)


@card_controller.get("/search", response_model=list[CardResponse])
def search_cards(search: Annotated[CardSearchRequest, Query()]) -> list[CardResponse]:
    """Search the cards of a game by name, for the deck builder

    A term searched in the last 30 days answers from the database; a new one
    goes to the API of the game and is stored.

    Args:
        search (CardSearchRequest): game and term, 3 to 60 characters
    Returns:
        list[CardResponse]: up to 60 cards
    Raises:
        BadGatewayException: 502 `card_api_unavailable` when the API of the
            game failed and nothing is stored for the term
    """
    service = CardsService()

    return [
        card_mapper.to_response(card)
        for card in service.search(game=search.game, query=search.q)
    ]
