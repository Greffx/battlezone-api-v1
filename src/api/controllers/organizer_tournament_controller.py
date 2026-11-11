"""
@module: organizer_tournament_controller
"""

from http import HTTPStatus
from typing import Optional

from fastapi import APIRouter, Depends, File, Query, Response, UploadFile

from api.mappers import tournament_mapper
from api.schemas.tournament_request_schemas import (
    TournamentBatchRequest,
    TournamentFinishRequest,
    TournamentRequest,
    TournamentUpdateRequest,
)
from api.schemas.tournament_response_schemas import TournamentResponse
from api.validation.organizer_auth import get_current_organizer
from application.domain.enums.tournament_status import TournamentStatus
from application.domain.models.organizer import Organizer
from application.domain.models.tournament_day import TournamentDay
from application.services.public_image_storage import MAX_BYTES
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

    The prizes travel as a list, one entry per rewarded placement, and each
    one is either money in cents or a product the store hands over.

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
        UnprocessableException: 422 `card_format_not_in_game` when the card format
            is not one of the game
        TournamentException: 400 when the dates or the structure are inconsistent,
            the category cannot require a decklist, or a prize breaks a rule
            of its own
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
        card_format=request.card_format,
        rounds=request.rounds,
        top_cut=request.top_cut,
        max_players=request.max_players,
        entry_fee=request.entry_fee,
        cashback=request.cashback,
        prizes=tournament_mapper.to_prizes(request.prizes),
        requires_decklist=request.requires_decklist,
        allows_waitlist=request.allows_waitlist,
        starts_at=request.starts_at,
        ends_at=request.ends_at,
        registration_closes_at=request.registration_closes_at,
    )

    return tournament_mapper.to_response(tournament)


@organizer_tournament_controller.post(
    "/batch", status_code=HTTPStatus.CREATED, response_model=list[TournamentResponse]
)
def post_tournaments_batch(
    request: TournamentBatchRequest,
    organizer: Organizer = Depends(get_current_organizer),
) -> list[TournamentResponse]:
    """Create the same pre-release tournament on several days, all or none

    Each day becomes a draft of its own, named `{name} – DD/MM`, with its own
    registrations, seats and standings. If any day is refused nothing is
    created, and the refusal carries `details.dayIndex`, the position of that
    day in `days`, counted from 0.

    Args:
        request (TournamentBatchRequest): the tournament without its dates, and
            from 2 to 15 days
        organizer (Organizer): logged-in organizer, resolved by the guard
    Returns:
        list[TournamentResponse]: created tournaments, earliest start first
    Raises:
        ForbiddenException: 403 when the account is not an organizer or the
            subscription is inactive
        NotFoundException: 404 when the company does not belong to the organizer
        ConflictException: 409 when the company is deactivated, or the free
            tournaments of the month do not fit the batch, or it is paid and
            the store has no Mercado Pago account
        UnprocessableException: 422 `batch_only_for_pre_release`,
            `batch_duplicate_day` or `card_format_not_in_game`
        TournamentException: 400 when a day breaks a rule of a single creation
    """
    service = TournamentsService()

    tournaments = service.create_tournaments_batch(
        organizer,
        company_id=request.company_id,
        name=request.name,
        description=request.description,
        game=request.game,
        category=request.category,
        structure=request.structure,
        card_format=request.card_format,
        rounds=request.rounds,
        top_cut=request.top_cut,
        max_players=request.max_players,
        entry_fee=request.entry_fee,
        cashback=request.cashback,
        prizes=tournament_mapper.to_prizes(request.prizes),
        requires_decklist=request.requires_decklist,
        allows_waitlist=request.allows_waitlist,
        days=[TournamentDay(**day.model_dump()) for day in request.days],
    )

    return [tournament_mapper.to_response(tournament) for tournament in tournaments]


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

    An omitted field keeps the stored value, with two documented exceptions.
    The prize list is replaced as a whole. The list that arrives is what the
    tournament ends up with, an empty list clears the prizes, and only
    leaving the field out keeps the stored ones. Merging placement by
    placement would leave no way to remove a prize. The rounds are told
    apart by what the body carries: an explicit `null` clears them, and only
    leaving the field out keeps them.

    Args:
        tournament_id (int): tournament id
        request (TournamentUpdateRequest): fields to change
        organizer (Organizer): logged-in organizer, resolved by the guard
    Returns:
        TournamentResponse: tournament as stored
    Raises:
        NotFoundException: 404 when the tournament does not belong to the organizer
        ConflictException: 409 when the tournament is no longer editable, or the
            card format changes after a decklist was sent, or the game changes
            after the tournament was published
        UnprocessableException: 422 `card_format_not_in_game` when the card format
            is not one of the game
        TournamentException: 400 when the dates or the structure are inconsistent,
            the category cannot require a decklist, or a prize breaks a rule
            of its own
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
        card_format=request.card_format,
        rounds=request.rounds,
        clear_rounds="rounds" in request.model_fields_set and request.rounds is None,
        top_cut=request.top_cut,
        max_players=request.max_players,
        entry_fee=request.entry_fee,
        cashback=request.cashback,
        prizes=tournament_mapper.to_prizes(request.prizes),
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


@organizer_tournament_controller.post(
    "/{tournament_id}/start", response_model=TournamentResponse
)
def start_tournament(
    tournament_id: int,
    organizer: Organizer = Depends(get_current_organizer),
) -> TournamentResponse:
    """Put a tournament of the logged-in organizer under way

    `in_progress` is a status somebody writes, never one the clock derives:
    the hour of the first round coming round is not the same as a tournament
    being played, and this is the route that says it is.

    Four requirements, in this order: the registrations are closed, the start
    time has come, somebody signed up, and every single one of the players
    checked in. The refusal reports *all* of them that failed, not only the
    first, so the organizer is not sent back to the screen once per rule.

    Every refusal carries a stable identifier in `resultData.reason`, with the
    whole list in `resultData.details.reasons`:

    - `tournament_not_published`, `tournament_already_started`,
      `tournament_cancelled`, `tournament_finished` — the state is wrong, and
      these never come with a list because they are not requirements to meet;
    - `registrations_still_open`, `before_start_time` — a date has not
      arrived yet;
    - `no_registrations` — nobody signed up;
    - `registrations_not_checked_in` — somebody did not check in. Its details
      carry `pendingCheckIns`, the real total, `activeRegistrations`, and
      `pendingPlayers`, the missing players by name with their registration
      id, in sign-up order and cut at ten, with `pendingPlayersTruncated`
      saying whether the list is all of them.

    Starting is idempotent: the status change is conditional, so a double
    click starts the tournament once and the second call answers 409.

    Args:
        tournament_id (int): tournament id
        organizer (Organizer): logged-in organizer, resolved by the guard
    Returns:
        TournamentResponse: tournament as stored, now under way
    Raises:
        ForbiddenException: 403 when the account is not an organizer
        NotFoundException: 404 when the tournament does not belong to the organizer
        ConflictException: 409 when the tournament is not in a state that can
            be started, or a requirement of the start is not met
    """
    service = TournamentsService()
    return tournament_mapper.to_response(
        service.start_tournament(organizer=organizer, tournament_id=tournament_id)
    )


@organizer_tournament_controller.post(
    "/{tournament_id}/finish", response_model=TournamentResponse
)
def finish_tournament(
    tournament_id: int,
    request: TournamentFinishRequest,
    organizer: Organizer = Depends(get_current_organizer),
) -> TournamentResponse:
    """Close a tournament of the logged-in organizer and pay the ranking points

    The body carries the final standings, one entry per rewarded placement:
    `{"placements": [{"registrationId": 12, "placement": 1}]}`. Each entry
    names a registration of this tournament, not a player, because that is
    what the organizer has in front of them.

    The list may be shorter than the top five, for a tournament with fewer
    players, and `{"placements": []}` — or no body field at all — closes the
    tournament without scoring anybody. The points of each placement come
    from the category of the tournament, and the same call writes the
    placements, adds the points to the score of each player and closes the
    tournament, all or nothing.

    Closing is final: a second call answers 409 instead of paying twice.

    Args:
        tournament_id (int): tournament id
        request (TournamentFinishRequest): final standings, may be empty
        organizer (Organizer): logged-in organizer, resolved by the guard
    Returns:
        TournamentResponse: tournament as stored, now finished
    Raises:
        ForbiddenException: 403 when the account is not an organizer
        NotFoundException: 404 when the tournament does not belong to the
            organizer, or a placement names a registration that is not part
            of it
        ConflictException: 409 when the tournament has not started yet, was
            already finished or was cancelled, or a placed registration is
            not an active one
        TournamentException: 400 when a placement is outside the top five, or
            the standings repeat a placement, a registration or a player
    """
    service = TournamentsService()

    tournament = service.finish_tournament(
        organizer,
        tournament_id,
        placements=tournament_mapper.to_placements(request.placements),
    )

    return tournament_mapper.to_response(tournament)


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
        SubscriptionInactiveException: 403 when the plan cannot be used
        PayloadTooLargeException: 413 `too_large`
        UnsupportedMediaTypeException: 415 `invalid_format`
        UnprocessableException: 422 `unsafe_image` when the art looks like adult content
        ExternalServiceException: 503 `moderation_unavailable` when the check is down
    """
    service = TournamentsService()
    tournament = service.require_editable_tournament(
        organizer=organizer, tournament_id=tournament_id
    )

    TournamentImagesService().save(
        tournament_id=tournament.id,
        # One byte past the limit is enough to know the file is too large without reading the rest.
        content=file.file.read(MAX_BYTES + 1),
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
