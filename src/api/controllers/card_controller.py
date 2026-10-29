"""
@module: card_controller
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse

from api.mappers import card_mapper
from api.schemas.card_request_schemas import CardImportRequest, CardSearchRequest
from api.schemas.card_response_schemas import CardImportResponse, CardResponse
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
    goes to the API of the game and is stored. The answer is a page of 60 cards:
    `offset` (0 to 600) skips the cards of the pages before, for "show more".

    Args:
        search (CardSearchRequest): game, term (3 to 60 characters) and offset
    Returns:
        list[CardResponse]: up to 60 cards, the ones from the `offset`th on
    Raises:
        BadGatewayException: 502 `card_api_unavailable` when the API of the
            game failed and nothing is stored for the term
    """
    service = CardsService()

    return [
        card_mapper.to_response(card)
        for card in service.search(game=search.game, query=search.q, offset=search.offset)
    ]


@card_controller.post(
    "/import",
    response_model=CardImportResponse,
    dependencies=[Depends(get_current_user)],
)
def import_cards(body: CardImportRequest) -> CardImportResponse:
    """Read a pasted list of cards and find each one, for the deck builder

    Only reads and finds: no decklist is saved. Lines as `4 Name`, `4x Name`,
    `4 x Name` or just the name, under optional `Main`, `Extra` and `Side`
    headers, or JSON (a list of names, of `{name, qty, section}` objects, or
    an object of those lists by section). A name matches a card of the same
    name, in Portuguese or English, ignoring case and accents; the others are
    answered in `notFound` with their line.

    Args:
        body (CardImportRequest): game of the deck and the text, up to 20 KB
    Returns:
        CardImportResponse: the cards found and the lines not found
    Raises:
        UnprocessableException: 422 with `resultData.reason`, and
            `resultData.details.line` where a line is at fault:
            `import_text_too_long`, `import_bad_format`, `import_bad_quantity`,
            `section_not_in_game`, `import_too_many_cards` and
            `import_over_limit` (details `section`, `limit`, `count`)
        BadGatewayException: 502 `card_api_unavailable` when the API of the
            game failed for a name never searched
    """
    service = CardsService()

    return card_mapper.to_import_response(service.import_list(game=body.game, text=body.text))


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
