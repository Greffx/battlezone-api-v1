"""
@module: card_controller
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse

from api.mappers import card_mapper
from api.schemas.card_request_schemas import CardSearchRequest
from api.schemas.card_response_schemas import CardResponse
from api.validation.user_auth import get_current_user
from application.domain.enums.card_game import CardGame
from application.services.card_images_service import MEDIA_TYPES, CardImagesService
from application.services.cards_service import CardsService

# The guard sits on each route instead of the router: the search is logged-in
# only, so the API does not become an open proxy for the card APIs, while the
# picture is read by an <img> tag, which carries no token.
card_controller = APIRouter(prefix="/cards", tags=["cards"])


@card_controller.get(
    "/search",
    response_model=list[CardResponse],
    dependencies=[Depends(get_current_user)],
)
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


@card_controller.get("/{game}/{api_id}/image")
def get_card_image(game: CardGame, api_id: str) -> FileResponse:
    """Serve the stored picture of a card

    Public like the art of a tournament. The decklists answer this address
    for every card whose picture was downloaded.

    Args:
        game (CardGame): game of the card
        api_id (str): id of the card on the API of its game
    Returns:
        FileResponse: the image file
    Raises:
        NotFoundException: 404 when the picture was not downloaded
    """
    path = CardImagesService().find(game=game, api_id=api_id)

    # Said outright: the type table of the machine may not know AVIF.
    return FileResponse(path, media_type=MEDIA_TYPES[path.suffix[1:]])
