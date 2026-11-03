"""
@module: organizer_registration_controller
"""

from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends

from api.mappers import decklist_mapper, registration_mapper
from api.schemas.decklist_response_schemas import DecklistResponse
from api.schemas.registration_request_schemas import (
    RegistrationBatchCheckInRequest,
    RegistrationUpdateRequest,
)
from api.schemas.registration_response_schemas import (
    RegistrationBatchCheckInResponse,
    TournamentRegistrationResponse,
)
from api.validation.organizer_auth import get_current_organizer
from application.domain.enums.registration_status import RegistrationStatus
from application.domain.models.organizer import Organizer
from application.services.registrations_service import RegistrationsService
from utils.sql_db_utils import request_connection

organizer_registration_controller = APIRouter(
    prefix="/organizers/me/tournaments",
    tags=["organizer registrations"],
    # The connection comes first, so the guard and the service share it.
    dependencies=[Depends(request_connection), Depends(get_current_organizer)],
)


@organizer_registration_controller.get(
    "/{tournament_id}/registrations", response_model=list[TournamentRegistrationResponse]
)
def get_tournament_registrations(
    tournament_id: int,
    status: Optional[RegistrationStatus] = None,
    organizer: Organizer = Depends(get_current_organizer),
) -> list[TournamentRegistrationResponse]:
    """List who signed up for a tournament of the logged-in organizer

    Args:
        tournament_id (int): tournament id
        status (Optional[RegistrationStatus]): only registrations in this status
        organizer (Organizer): logged-in organizer, resolved by the guard
    Returns:
        list[TournamentRegistrationResponse]: registrations with the players, oldest first
    Raises:
        ForbiddenException: 403 when the account is not an organizer
        NotFoundException: 404 when the tournament does not belong to the organizer
    """
    service = RegistrationsService()

    registrations = service.list_tournament_registrations(
        organizer, tournament_id=tournament_id, status=status
    )

    return [
        registration_mapper.to_tournament_response(registration)
        for registration in registrations
    ]


@organizer_registration_controller.get(
    "/{tournament_id}/registrations/{registration_id}/decklist",
    response_model=DecklistResponse,
)
def get_tournament_decklist(
    tournament_id: int,
    registration_id: int,
    organizer: Organizer = Depends(get_current_organizer),
) -> DecklistResponse:
    """Read the decklist a player sent, in a tournament of the logged-in organizer

    Read-only, in the same shape as the player's own route.

    Args:
        tournament_id (int): tournament id
        registration_id (int): registration id
        organizer (Organizer): logged-in organizer, resolved by the guard
    Returns:
        DecklistResponse: the list as it was last sent
    Raises:
        ForbiddenException: 403 when the account is not an organizer
        NotFoundException: 404 when the tournament belongs to someone else, the
            registration is not part of it, or the list was not sent (reason
            `decklist_not_sent`)
    """
    service = RegistrationsService()

    return decklist_mapper.to_response(
        service.get_tournament_decklist(
            organizer, tournament_id=tournament_id, registration_id=registration_id
        )
    )


@organizer_registration_controller.patch(
    "/{tournament_id}/registrations/{registration_id}",
    response_model=TournamentRegistrationResponse,
)
def patch_tournament_registration(
    tournament_id: int,
    registration_id: int,
    request: RegistrationUpdateRequest,
    background_tasks: BackgroundTasks,
    organizer: Organizer = Depends(get_current_organizer),
) -> TournamentRegistrationResponse:
    """Check a player in, or remove one, in a tournament of the logged-in organizer

    Removing a player frees the seat, which is offered to the first of the waitlist
    the same way a player giving up their own seat does, after this response.

    Args:
        tournament_id (int): tournament id
        registration_id (int): registration id
        request (RegistrationUpdateRequest): new status of the registration
        background_tasks (BackgroundTasks): queue that mails the player who gets the offer
        organizer (Organizer): logged-in organizer, resolved by the guard
    Returns:
        TournamentRegistrationResponse: registration as stored
    Raises:
        ForbiddenException: 403 when the account is not an organizer
        NotFoundException: 404 when the tournament belongs to someone else, or
            the registration is not part of this tournament
        ConflictException: 409 when the player is not confirmed yet, or the
            seat was already taken back
    """
    service = RegistrationsService()

    registration = service.update_registration(
        organizer,
        tournament_id=tournament_id,
        registration_id=registration_id,
        status=request.status,
        tasks=background_tasks,
    )

    return registration_mapper.to_tournament_response(registration)


@organizer_registration_controller.post(
    "/{tournament_id}/registrations/check-in",
    response_model=RegistrationBatchCheckInResponse,
)
def post_batch_check_in(
    tournament_id: int,
    request: RegistrationBatchCheckInRequest,
    organizer: Organizer = Depends(get_current_organizer),
) -> RegistrationBatchCheckInResponse:
    """Check a whole selection of players into a tournament, in one transaction

    The body carries the registrations the screen has ticked:
    `{"registrationIds": [12, 13, 14]}`. Up to 200 of them, repeats collapsed.
    It exists because starting a tournament demands every check-in, and doing
    that one registration at a time is one request per player.

    All or nothing. A selection holding a registration that is not confirmed —
    somebody who cancelled, or who is still waiting in the queue — is refused
    whole, with 409, `resultData.reason` of `registrations_not_confirmed` and
    the offending rows named in `resultData.details.refused`. Nothing is
    written in that case: a check-in asked for and quietly skipped is the one
    outcome the endpoint must not have.

    A registration that was already checked in does not fail the batch. It is
    already in the state the call asks for, and a selection of a whole list
    always holds a few. It comes back in `alreadyCheckedIn` instead of
    `checkedIn`, so the answer never dresses it up as a change.

    Args:
        tournament_id (int): tournament id
        request (RegistrationBatchCheckInRequest): registrations to check in
        organizer (Organizer): logged-in organizer, resolved by the guard
    Returns:
        RegistrationBatchCheckInResponse: the registrations this call checked
            in, in full, and the ids of those already checked in
    Raises:
        ForbiddenException: 403 when the account is not an organizer
        NotFoundException: 404 when the tournament belongs to someone else, or
            a registration is not part of this tournament
        ConflictException: 409 when a registration is neither confirmed nor
            already checked in
    """
    service = RegistrationsService()

    batch = service.check_in_registrations(
        organizer,
        tournament_id=tournament_id,
        registration_ids=request.registration_ids,
    )

    return registration_mapper.to_batch_check_in_response(batch)
