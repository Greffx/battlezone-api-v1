"""
@module: saved_decklist_controller
"""

from http import HTTPStatus
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, Response

from api.mappers import saved_decklist_mapper
from api.schemas.saved_decklist_request_schemas import (
    SavedDecklistCreateRequest,
    SavedDecklistUpdateRequest,
)
from api.schemas.saved_decklist_response_schemas import (
    SavedDecklistResponse,
    SavedDecklistSummaryResponse,
)
from api.validation.user_auth import get_current_user
from application.domain.enums.card_game import CardGame
from application.domain.models.user import User
from application.services.saved_decklists_service import SavedDecklistsService

saved_decklist_controller = APIRouter(prefix="/players/me/decklists", tags=["saved decklists"])


@saved_decklist_controller.get("", response_model=list[SavedDecklistSummaryResponse])
def list_my_decklists(
    game: Optional[CardGame] = None,
    user: User = Depends(get_current_user),
) -> list[SavedDecklistSummaryResponse]:
    """List the decklists of the logged-in player, latest change first

    Args:
        game (Optional[CardGame]): only the lists of this game
        user (User): logged-in user, resolved from the bearer token
    Returns:
        list[SavedDecklistSummaryResponse]: decklists, empty when there are none
    Raises:
        ForbiddenException: 403 when the account is an organizer
    """
    service = SavedDecklistsService()

    return [
        saved_decklist_mapper.to_summary_response(summary)
        for summary in service.list_my_decklists(user, game=game)
    ]


@saved_decklist_controller.post(
    "", status_code=HTTPStatus.CREATED, response_model=SavedDecklistResponse
)
def create_my_decklist(
    body: SavedDecklistCreateRequest,
    user: User = Depends(get_current_user),
) -> SavedDecklistResponse:
    """Create an empty decklist of a game for the logged-in player

    Args:
        body (SavedDecklistCreateRequest): name and game
        user (User): logged-in user, resolved from the bearer token
    Returns:
        SavedDecklistResponse: the decklist created
    Raises:
        ForbiddenException: 403 when the account is an organizer
        ConflictException: 409 when the name is taken in the game (reason
            `decklist_name_taken`) or the player keeps the most decklists
            allowed (reason `decklist_limit_reached`)
    """
    service = SavedDecklistsService()

    return saved_decklist_mapper.to_response(
        service.create_my_decklist(user, name=body.name, game=body.game)
    )


@saved_decklist_controller.get("/{decklist_id}", response_model=SavedDecklistResponse)
def get_my_decklist(
    decklist_id: int,
    user: User = Depends(get_current_user),
) -> SavedDecklistResponse:
    """Get a decklist of the logged-in player

    Args:
        decklist_id (int): decklist id
        user (User): logged-in user, resolved from the bearer token
    Returns:
        SavedDecklistResponse: the decklist
    Raises:
        ForbiddenException: 403 when the account is an organizer
        NotFoundException: 404 when the player has no such decklist
    """
    service = SavedDecklistsService()

    return saved_decklist_mapper.to_response(
        service.get_my_decklist(user, decklist_id=decklist_id)
    )


@saved_decklist_controller.put("/{decklist_id}", response_model=SavedDecklistResponse)
def put_my_decklist(
    decklist_id: int,
    body: SavedDecklistUpdateRequest,
    background_tasks: BackgroundTasks,
    user: User = Depends(get_current_user),
) -> SavedDecklistResponse:
    """Save the cards and the name of a decklist of the logged-in player

    A save whose `savedAt` is not newer than the stored one writes nothing
    and answers the stored list. The pictures of the cards are downloaded
    after the response.

    Args:
        decklist_id (int): decklist id
        body (SavedDecklistUpdateRequest): cards, name and when the change was made
        background_tasks (BackgroundTasks): queue that downloads the card pictures
        user (User): logged-in user, resolved from the bearer token
    Returns:
        SavedDecklistResponse: the decklist as stored
    Raises:
        ForbiddenException: 403 when the account is an organizer
        NotFoundException: 404 when the player has no such decklist
        ConflictException: 409 when the name is taken in the game (reason
            `decklist_name_taken`)
        UnprocessableException: 422 when a card sits in a section the game
            of the decklist does not have
    """
    service = SavedDecklistsService()

    return saved_decklist_mapper.to_response(
        service.save_my_decklist(
            user,
            decklist_id=decklist_id,
            cards=saved_decklist_mapper.to_cards(body),
            name=body.name,
            saved_at=body.saved_at,
            tasks=background_tasks,
        )
    )


@saved_decklist_controller.post(
    "/{decklist_id}/duplicate",
    status_code=HTTPStatus.CREATED,
    response_model=SavedDecklistResponse,
)
def duplicate_my_decklist(
    decklist_id: int,
    user: User = Depends(get_current_user),
) -> SavedDecklistResponse:
    """Copy a decklist of the logged-in player under "<name> (cópia)"

    Args:
        decklist_id (int): decklist to copy
        user (User): logged-in user, resolved from the bearer token
    Returns:
        SavedDecklistResponse: the copy
    Raises:
        ForbiddenException: 403 when the account is an organizer
        NotFoundException: 404 when the player has no such decklist
        ConflictException: 409, reasons `decklist_name_taken` and
            `decklist_limit_reached`
    """
    service = SavedDecklistsService()

    return saved_decklist_mapper.to_response(
        service.duplicate_my_decklist(user, decklist_id=decklist_id)
    )


@saved_decklist_controller.delete("/{decklist_id}", status_code=HTTPStatus.NO_CONTENT)
def delete_my_decklist(
    decklist_id: int,
    user: User = Depends(get_current_user),
) -> Response:
    """Delete a decklist of the logged-in player

    Deleted for good, not deactivated: nothing points at a saved decklist
    (a registration holds a copy of the cards), and a hidden row would still
    hold its name.

    Args:
        decklist_id (int): decklist id
        user (User): logged-in user, resolved from the bearer token
    Returns:
        Response: 204 with no body
    Raises:
        ForbiddenException: 403 when the account is an organizer
        NotFoundException: 404 when the player has no such decklist
    """
    service = SavedDecklistsService()
    service.delete_my_decklist(user, decklist_id=decklist_id)

    return Response(status_code=HTTPStatus.NO_CONTENT)
