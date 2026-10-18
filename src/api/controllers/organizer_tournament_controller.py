"""
@module: organizer_tournament_controller
"""

from http import HTTPStatus
from typing import Optional

from fastapi import APIRouter, Depends, File, Query, Response, UploadFile

from api.mappers import tournament_mapper
from api.schemas.tournament_request_schemas import TournamentRequest, TournamentUpdateRequest
from api.schemas.tournament_response_schemas import TournamentResponse
from api.validation.organizer_auth import get_current_organizer
from application.domain.enums.tournament_status import TournamentStatus
from application.domain.models.organizer import Organizer
from application.services.tournament_images_service import TournamentImagesService
from application.services.tournaments_service import TournamentsService

organizer_tournament_controller = APIRouter(
    prefix="/organizers/me/tournaments",
    tags=["organizer tournaments"],
    dependencies=[Depends(get_current_organizer)],
)


@organizer_tournament_controller.post(
    "", status_code=HTTPStatus.CREATED, response_model=TournamentResponse
)
def post_tournament(
    request: TournamentRequest,
    organizer: Organizer = Depends(get_current_organizer),
) -> TournamentResponse:
    """Create a tournament for a company of the logged-in organizer

    The tournament starts as a draft and stays hidden from players until published.

    Args:
        request (TournamentRequest): tournament data with the hosting company
        organizer (Organizer): logged-in organizer, resolved by the guard
    Returns:
        TournamentResponse: created tournament
    Raises:
        ForbiddenException: 403 when the account is not an organizer or the
            subscription is inactive
        NotFoundException: 404 when the company does not belong to the organizer
        ConflictException: 409 when the company is deactivated
        TournamentException: 400 when the dates or the structure are inconsistent,
            or the category cannot require a decklist
    """
    service = TournamentsService()

    tournament = service.create_tournament(
        organizer,
        company_id=request.company_id,
        name=request.name,
        description=request.description,
        game=request.game,
        category=request.category,
        structure=request.structure,
        rounds=request.rounds,
        top_cut=request.top_cut,
        max_players=request.max_players,
        entry_fee=request.entry_fee,
        requires_decklist=request.requires_decklist,
        allows_waitlist=request.allows_waitlist,
        starts_at=request.starts_at,
        ends_at=request.ends_at,
        registration_closes_at=request.registration_closes_at,
    )

    return tournament_mapper.to_response(tournament)


@organizer_tournament_controller.get("", response_model=list[TournamentResponse])
def get_my_tournaments(
    company_id: Optional[int] = Query(default=None, gt=0, alias="companyId"),
    status: Optional[TournamentStatus] = None,
    organizer: Organizer = Depends(get_current_organizer),
) -> list[TournamentResponse]:
    """List the tournaments of the logged-in organizer, in every status

    Args:
        company_id (Optional[int]): only tournaments of this company
        status (Optional[TournamentStatus]): only tournaments in this status
        organizer (Organizer): logged-in organizer, resolved by the guard
    Returns:
        list[TournamentResponse]: tournaments of the organizer, latest first
    Raises:
        ForbiddenException: 403 when the account is not an organizer
    """
    service = TournamentsService()

    tournaments = service.list_my_tournaments(organizer, company_id=company_id, status=status)

    return [tournament_mapper.to_response(tournament) for tournament in tournaments]


@organizer_tournament_controller.get("/{tournament_id}", response_model=TournamentResponse)
def get_my_tournament(
    tournament_id: int,
    organizer: Organizer = Depends(get_current_organizer),
) -> TournamentResponse:
    """Get one tournament of the logged-in organizer

    Args:
        tournament_id (int): tournament id
        organizer (Organizer): logged-in organizer, resolved by the guard
    Returns:
        TournamentResponse: tournament in any status
    Raises:
        NotFoundException: 404 when the tournament does not belong to the organizer
    """
    service = TournamentsService()
    return tournament_mapper.to_response(
        service.get_my_tournament(organizer=organizer, tournament_id=tournament_id)
    )


@organizer_tournament_controller.put("/{tournament_id}", response_model=TournamentResponse)
def put_tournament(
    tournament_id: int,
    request: TournamentUpdateRequest,
    organizer: Organizer = Depends(get_current_organizer),
) -> TournamentResponse:
    """Update a tournament of the logged-in organizer

    Args:
        tournament_id (int): tournament id
        request (TournamentUpdateRequest): fields to change
        organizer (Organizer): logged-in organizer, resolved by the guard
    Returns:
        TournamentResponse: tournament as stored
    Raises:
        NotFoundException: 404 when the tournament does not belong to the organizer
        ConflictException: 409 when the tournament is no longer editable
        TournamentException: 400 when the dates or the structure are inconsistent,
            or the category cannot require a decklist
    """
    service = TournamentsService()

    tournament = service.update_tournament(
        organizer,
        tournament_id,
        name=request.name,
        description=request.description,
        game=request.game,
        category=request.category,
        structure=request.structure,
        rounds=request.rounds,
        top_cut=request.top_cut,
        max_players=request.max_players,
        entry_fee=request.entry_fee,
        requires_decklist=request.requires_decklist,
        allows_waitlist=request.allows_waitlist,
        starts_at=request.starts_at,
        ends_at=request.ends_at,
        registration_closes_at=request.registration_closes_at,
    )

    return tournament_mapper.to_response(tournament)


@organizer_tournament_controller.post(
    "/{tournament_id}/publish", response_model=TournamentResponse
)
def publish_tournament(
    tournament_id: int,
    organizer: Organizer = Depends(get_current_organizer),
) -> TournamentResponse:
    """Open a draft tournament for registrations

    Args:
        tournament_id (int): tournament id
        organizer (Organizer): logged-in organizer, resolved by the guard
    Returns:
        TournamentResponse: tournament as stored, now open
    Raises:
        ForbiddenException: 403 when the subscription is inactive
        NotFoundException: 404 when the tournament does not belong to the organizer
        ConflictException: 409 when the tournament is not a draft, its company is
            deactivated, or the registration deadline has passed
    """
    service = TournamentsService()
    return tournament_mapper.to_response(
        service.publish_tournament(organizer=organizer, tournament_id=tournament_id)
    )


@organizer_tournament_controller.put(
    "/{tournament_id}/image", status_code=HTTPStatus.NO_CONTENT
)
def put_tournament_image(
    tournament_id: int,
    file: UploadFile = File(...),
    organizer: Organizer = Depends(get_current_organizer),
) -> Response:
    """Replace the art of a tournament of the logged-in organizer

    The file goes to disk named after the tournament, so nothing about it is
    stored in the database.

    Args:
        tournament_id (int): tournament id
        file (UploadFile): jpeg, png or webp, up to 2 MB
        organizer (Organizer): logged-in organizer, resolved by the guard
    Returns:
        Response: empty 204 response
    Raises:
        NotFoundException: 404 when the tournament does not belong to the organizer
        TournamentException: 400 when the file is not an accepted image
    """
    service = TournamentsService()
    tournament = service.get_my_tournament(organizer=organizer, tournament_id=tournament_id)

    TournamentImagesService().save(
        tournament_id=tournament.id,
        content=file.file.read(),
        content_type=file.content_type or "",
    )

    return Response(status_code=HTTPStatus.NO_CONTENT)


@organizer_tournament_controller.delete(
    "/{tournament_id}", status_code=HTTPStatus.NO_CONTENT
)
def delete_tournament(
    tournament_id: int,
    organizer: Organizer = Depends(get_current_organizer),
) -> Response:
    """Cancel a tournament of the logged-in organizer

    The record is kept, so the history stays readable.

    Args:
        tournament_id (int): tournament id
        organizer (Organizer): logged-in organizer, resolved by the guard
    Returns:
        Response: empty 204 response
    Raises:
        NotFoundException: 404 when the tournament does not belong to the organizer
        ConflictException: 409 when the tournament is already finished or cancelled
    """
    service = TournamentsService()
    service.cancel_tournament(organizer=organizer, tournament_id=tournament_id)

    return Response(status_code=HTTPStatus.NO_CONTENT)
