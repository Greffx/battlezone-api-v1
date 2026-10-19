"""
@module: organizer_registration_controller
"""

from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends

from api.mappers import registration_mapper
from api.schemas.registration_request_schemas import RegistrationUpdateRequest
from api.schemas.registration_response_schemas import TournamentRegistrationResponse
from api.validation.organizer_auth import get_current_organizer
from application.domain.enums.registration_status import RegistrationStatus
from application.domain.models.organizer import Organizer
from application.services.registrations_service import RegistrationsService

organizer_registration_controller = APIRouter(
    prefix="/organizers/me/tournaments",
    tags=["organizer registrations"],
    dependencies=[Depends(get_current_organizer)],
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

    Removing a player frees the seat, which tells the waitlist the same way a
    player giving up their own seat does, after this response.

    Args:
        tournament_id (int): tournament id
        registration_id (int): registration id
        request (RegistrationUpdateRequest): new status of the registration
        background_tasks (BackgroundTasks): queue that mails the waitlist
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
