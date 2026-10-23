"""
@module: registration_controller
"""

from http import HTTPStatus

from fastapi import APIRouter, BackgroundTasks, Depends, Response

from api.mappers import registration_mapper
from api.schemas.registration_response_schemas import RegistrationResponse
from api.validation.user_auth import get_current_user
from application.domain.models.user import User
from application.services.registrations_service import RegistrationsService

registration_controller = APIRouter(prefix="/tournaments", tags=["registrations"])


@registration_controller.post(
    "/{tournament_id}/registrations",
    status_code=HTTPStatus.CREATED,
    response_model=RegistrationResponse,
)
def post_registration(
    tournament_id: int,
    user: User = Depends(get_current_user),
) -> RegistrationResponse:
    """Sign the logged-in user up for a tournament

    The player profile is created on this first registration, so playing never
    starts with a form.

    Args:
        tournament_id (int): tournament id
        user (User): logged-in user, resolved from the bearer token
    Returns:
        RegistrationResponse: registration, confirmed or waitlisted
    Raises:
        ForbiddenException: 403 when the account is an organizer
        NotFoundException: 404 when the tournament does not exist
        ConflictException: 409 when the tournament is not accepting
            registrations, the user is already registered, or the tournament
            and its waitlist are both full
    """
    service = RegistrationsService()

    registration = service.register(user, tournament_id=tournament_id)

    return registration_mapper.to_response(registration)


@registration_controller.get(
    "/{tournament_id}/registrations/me", response_model=RegistrationResponse
)
def get_my_registration(
    tournament_id: int,
    user: User = Depends(get_current_user),
) -> RegistrationResponse:
    """Get the registration of the logged-in user in a tournament

    A player who never signed up is an ordinary answer, not a failure: the 404
    is what tells the screen to offer the registration instead of the seat.

    Args:
        tournament_id (int): tournament id
        user (User): logged-in user, resolved from the bearer token
    Returns:
        RegistrationResponse: registration of the user in that tournament
    Raises:
        NotFoundException: 404 when the user never signed up for this tournament
    """
    service = RegistrationsService()

    return registration_mapper.to_response(
        service.get_my_registration(user, tournament_id=tournament_id)
    )


@registration_controller.delete(
    "/{tournament_id}/registrations/me", status_code=HTTPStatus.NO_CONTENT
)
def delete_my_registration(
    tournament_id: int,
    background_tasks: BackgroundTasks,
    user: User = Depends(get_current_user),
) -> Response:
    """Give the seat of the logged-in user back

    The record is kept as cancelled, so the history stays readable. Nobody is
    promoted: the whole waitlist is told and the first to claim takes the seat.
    The notices leave after this response, because a mail provider outage
    cannot be allowed to break a cancellation that is already stored.

    Args:
        tournament_id (int): tournament id
        background_tasks (BackgroundTasks): queue that mails the waitlist
        user (User): logged-in user, resolved from the bearer token
    Returns:
        Response: empty 204 response
    Raises:
        NotFoundException: 404 when the tournament or the registration does not exist
        ConflictException: 409 when the registration was already cancelled
    """
    service = RegistrationsService()
    service.cancel_own_registration(user, tournament_id=tournament_id, tasks=background_tasks)

    return Response(status_code=HTTPStatus.NO_CONTENT)


@registration_controller.post(
    "/{tournament_id}/registrations/me/claim", response_model=RegistrationResponse
)
def claim_seat(
    tournament_id: int,
    user: User = Depends(get_current_user),
) -> RegistrationResponse:
    """Take the free seat of a tournament for the logged-in user

    Args:
        tournament_id (int): tournament id
        user (User): logged-in user, resolved from the bearer token
    Returns:
        RegistrationResponse: registration holding the seat, with its deadline
    Raises:
        NotFoundException: 404 when the tournament or the registration does not exist
        ConflictException: 409 when the user is not on the waitlist, or another
            player claimed the seat first
    """
    service = RegistrationsService()

    return registration_mapper.to_response(
        service.claim_seat(user, tournament_id=tournament_id)
    )


@registration_controller.post(
    "/{tournament_id}/registrations/me/confirm", response_model=RegistrationResponse
)
def confirm_my_registration(
    tournament_id: int,
    user: User = Depends(get_current_user),
) -> RegistrationResponse:
    """Pay for the seat of the logged-in user, held or awaiting payment

    The payment is simulated for now: the screen standing in for the provider
    calls this route.

    Args:
        tournament_id (int): tournament id
        user (User): logged-in user, resolved from the bearer token
    Returns:
        RegistrationResponse: registration requiring a decklist, or confirmed
    Raises:
        NotFoundException: 404 when the tournament or the registration does not exist
        ConflictException: 409 when there is nothing to pay, or the deadline
            passed: a hold goes back to the waitlist, a payment due is cancelled
    """
    service = RegistrationsService()

    return registration_mapper.to_response(
        service.confirm_own_registration(user, tournament_id=tournament_id)
    )
