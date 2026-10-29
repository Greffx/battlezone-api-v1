"""
@module: registration_controller
"""

from http import HTTPStatus
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, Response

from api.mappers import decklist_mapper, registration_mapper
from api.schemas.decklist_request_schemas import DecklistRequest
from api.schemas.decklist_response_schemas import DecklistResponse
from api.schemas.registration_response_schemas import (
    RegistrationCheckoutResponse,
    RegistrationResponse,
)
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
    "/{tournament_id}/registrations/me/checkout", response_model=RegistrationCheckoutResponse
)
def post_my_checkout(
    tournament_id: int,
    user: User = Depends(get_current_user),
) -> RegistrationCheckoutResponse:
    """Open the Mercado Pago checkout of the seat of the logged-in user

    The seat is paid when the gateway notifies the webhook, not here.

    Args:
        tournament_id (int): tournament id
        user (User): logged-in user, resolved from the bearer token
    Returns:
        RegistrationCheckoutResponse: url of the checkout
    Raises:
        NotFoundException: 404 when the tournament or the registration does not exist
        ConflictException: 409 when there is nothing to pay, the deadline
            passed (a hold goes back to the waitlist, a payment due is
            cancelled), the tournament takes no payment, or the store has no
            Mercado Pago account (reason `payment_account_missing`)
        ExternalServiceException: 503 when the payment gateway is unreachable
    """
    service = RegistrationsService()

    return registration_mapper.to_checkout_response(
        service.create_checkout(user, tournament_id=tournament_id)
    )


@registration_controller.get(
    "/{tournament_id}/registrations/me/decklist", response_model=DecklistResponse
)
def get_my_decklist(
    tournament_id: int,
    user: User = Depends(get_current_user),
) -> DecklistResponse:
    """Get the decklist of the logged-in user, draft or sent

    Args:
        tournament_id (int): tournament id
        user (User): logged-in user, resolved from the bearer token
    Returns:
        DecklistResponse: the list, with no cards when none was saved yet
    Raises:
        NotFoundException: 404 when the user never signed up for this tournament
        ConflictException: 409 when the tournament takes no decklist; there
            is no deadline here, past it the list is read-only
    """
    service = RegistrationsService()

    return decklist_mapper.to_response(
        service.get_my_decklist(user, tournament_id=tournament_id)
    )


@registration_controller.put(
    "/{tournament_id}/registrations/me/decklist", response_model=DecklistResponse
)
def put_my_decklist(
    tournament_id: int,
    body: DecklistRequest,
    background_tasks: BackgroundTasks,
    user: User = Depends(get_current_user),
) -> DecklistResponse:
    """Save the decklist of the logged-in user as a draft, without sending it

    The pictures of its cards are downloaded after the response. A save whose
    `savedAt` is not newer than the stored one writes nothing and answers the
    stored list: on a slow network an older save can arrive last.

    Args:
        tournament_id (int): tournament id
        body (DecklistRequest): the whole list, and when the change was made
        background_tasks (BackgroundTasks): queue that downloads the card pictures
        user (User): logged-in user, resolved from the bearer token
    Returns:
        DecklistResponse: the list as stored
    Raises:
        NotFoundException: 404 when the user never signed up for this tournament
        ConflictException: 409 when the tournament takes no decklist, its
            deadline passed or it is no longer open (reason `decklist_closed`),
            the registration does not take one, or the list was already sent
            (reason `decklist_already_sent`)
        UnprocessableException: 422 when a card sits in a section the game
            of the tournament does not have
    """
    service = RegistrationsService()

    return decklist_mapper.to_response(
        service.save_my_decklist(
            user,
            tournament_id=tournament_id,
            cards=decklist_mapper.to_cards(body),
            saved_at=body.saved_at,
            tasks=background_tasks,
        )
    )


@registration_controller.post(
    "/{tournament_id}/registrations/me/decklist/submit", response_model=DecklistResponse
)
def submit_my_decklist(
    tournament_id: int,
    background_tasks: BackgroundTasks,
    body: Optional[DecklistRequest] = None,
    user: User = Depends(get_current_user),
) -> DecklistResponse:
    """Send the decklist of the logged-in user, which confirms the registration

    The pictures of its cards are downloaded after the response.

    Args:
        tournament_id (int): tournament id
        background_tasks (BackgroundTasks): queue that downloads the card pictures
        body (Optional[DecklistRequest]): the list to send; without a body the
            stored draft is sent
        user (User): logged-in user, resolved from the bearer token
    Returns:
        DecklistResponse: the list as stored, with its `submittedAt`
    Raises:
        NotFoundException: 404 when the user never signed up for this tournament
        ConflictException: 409 when the tournament takes no decklist, its
            deadline passed or it is no longer open (reason `decklist_closed`),
            or the registration does not take one
            — and when the Main is under the minimum of the game (reason
            `decklist_too_small`, details `minimum` and `current`) — and when a
            card is outside the card format (reason `decklist_out_of_format`,
            details `format` and `cards`)
        UnprocessableException: 422 when a card sits in a section the game
            of the tournament does not have
        BadGatewayException: 502 `card_api_unavailable` when the cards could
            not be checked because the API of the game is down
    """
    service = RegistrationsService()

    return decklist_mapper.to_response(
        service.submit_my_decklist(
            user,
            tournament_id=tournament_id,
            cards=decklist_mapper.to_cards(body) if body else None,
            tasks=background_tasks,
        )
    )
