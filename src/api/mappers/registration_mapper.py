"""
@module: registration mapper

Translates the registration domain model into the player and organizer response DTOs.
"""

from typing import Optional

from api.mappers import tournament_mapper
from api.schemas.registration_response_schemas import (
    MyTournamentRegistrationResponse,
    MyTournamentResponse,
    PlayerRegistrationListResponse,
    PlayerRegistrationResponse,
    RegistrationBatchCheckInResponse,
    RegistrationCheckoutResponse,
    RegistrationDecklistResponse,
    RegistrationResponse,
    RegistrationTournamentResponse,
    StandingResponse,
    TournamentRegistrationResponse,
    TournamentViewResponse,
)
from application.domain.models.player_registration import PlayerRegistration
from application.domain.models.registered_tournament import RegisteredTournament
from application.domain.models.registration import DEADLINE_STATUSES, BatchCheckIn, Registration
from application.domain.models.service_fee import service_fee, total_due


def _deadline(registration: Registration):
    """The deadline the client sees: only a held or awaiting-payment registration has one.

    A cancelled registration the job let go keeps its `held_until` to be revived by a late
    payment, but for the screens it is cancelled with no deadline, as it always was.

    Args:
        registration (Registration): domain registration
    Returns:
        Optional[datetime]: `held_until` while it is a deadline, None otherwise
    """
    return registration.held_until if registration.status in DEADLINE_STATUSES else None


def _refund_status(registration: Registration) -> Optional[str]:
    """Whether the payment of the seat went back: `refunded`, `failed` or None.

    Args:
        registration (Registration): domain registration
    Returns:
        Optional[str]: the refund mark, None when there was no refund
    """
    return registration.refund_status.value if registration.refund_status else None


def to_response(registration: Registration) -> RegistrationResponse:
    """Map the domain registration to the player DTO.

    Args:
        registration (Registration): domain registration with its player
    Returns:
        RegistrationResponse: registration as the player sees their own
    """
    return RegistrationResponse(
        id=registration.id,
        tournament_id=registration.tournament_id,
        player_id=registration.player.id,
        status=registration.status.value,
        registered_at=registration.registered_at,
        held_until=_deadline(registration),
        payment_in_progress=registration.payment_in_progress(),
        refund_status=_refund_status(registration),
        refund_reason=registration.refund_reason,
        waitlist_position=registration.waitlist_position,
    )


def to_tournament_response(registration: Registration) -> TournamentRegistrationResponse:
    """Map the domain registration to the organizer DTO.

    Args:
        registration (Registration): domain registration with its player
    Returns:
        TournamentRegistrationResponse: registration with the contact data of the player
    """
    return TournamentRegistrationResponse(
        id=registration.id,
        player_id=registration.player.id,
        player_name=registration.player.name,
        player_email=registration.player.email,
        player_phone=registration.player.phone,
        # The ranking column of the screen. The position is None for a player
        # who never scored, and also for the read that did not join the
        # ranking: either way there is no place to print.
        player_position=registration.player.position,
        player_score=registration.player.score,
        decklist_submitted_at=registration.decklist_submitted_at,
        status=registration.status.value,
        placement=registration.placement,
        registered_at=registration.registered_at,
        held_until=_deadline(registration),
        total_due=registration.total_due,
        refund_status=_refund_status(registration),
    )


def to_batch_check_in_response(
    batch: BatchCheckIn,
) -> RegistrationBatchCheckInResponse:
    """Map what a batch check-in did to the organizer DTO.

    Args:
        batch (BatchCheckIn): registrations this call checked in, and the ones
            that were already checked in
    Returns:
        RegistrationBatchCheckInResponse: the rows that changed, in full, and
            the ids of the rows that were already in place
    """
    return RegistrationBatchCheckInResponse(
        checked_in=[
            to_tournament_response(registration) for registration in batch.checked_in
        ],
        already_checked_in=[
            registration.id for registration in batch.already_checked_in
        ],
    )


def to_player_registration_response(
    player_registration: PlayerRegistration,
) -> PlayerRegistrationResponse:
    """Map one registration of the player, with the tournament it is for.

    Args:
        player_registration (PlayerRegistration): registration and its tournament
    Returns:
        PlayerRegistrationResponse: one row of the "my registrations" screen
    """
    registration = player_registration.registration
    tournament = player_registration.tournament
    decklist = player_registration.decklist

    return PlayerRegistrationResponse(
        id=registration.id,
        tournament_id=registration.tournament_id,
        player_id=registration.player.id,
        status=registration.status.value,
        registered_at=registration.registered_at,
        held_until=_deadline(registration),
        payment_in_progress=registration.payment_in_progress(),
        refund_status=_refund_status(registration),
        refund_reason=registration.refund_reason,
        placement=registration.placement,
        # What this tournament paid, read off the registration row. The
        # balance the player carries around is a different number and is not
        # published here.
        points_awarded=registration.points_awarded,
        coins_awarded=registration.coins_awarded,
        tournament=RegistrationTournamentResponse(
            id=tournament.id,
            name=tournament.name,
            game=tournament.game.value,
            card_format=tournament.card_format.value,
            category=tournament.category.value,
            entry_fee=tournament.entry_fee,
            service_fee=service_fee(tournament.entry_fee),
            total_due=total_due(tournament.entry_fee),
            requires_decklist=tournament.requires_decklist,
            starts_at=tournament.starts_at,
            ends_at=tournament.ends_at,
            # The clock decides, not the column: see effective_status.
            status=tournament.effective_status().value,
            store_name=tournament.store_name,
            store_city=tournament.store_city,
        ),
        decklist=(
            RegistrationDecklistResponse(
                card_count=decklist.card_count,
                updated_at=decklist.updated_at,
                submitted_at=decklist.submitted_at,
            )
            if decklist
            else None
        ),
    )


def to_player_registration_list_response(
    player_registrations: list[PlayerRegistration],
) -> PlayerRegistrationListResponse:
    """Map the whole "my registrations" screen.

    Args:
        player_registrations (list[PlayerRegistration]): registrations of the
            player, latest first
    Returns:
        PlayerRegistrationListResponse: registrations inside the list envelope
    """
    return PlayerRegistrationListResponse(
        items=[
            to_player_registration_response(player_registration)
            for player_registration in player_registrations
        ]
    )


def to_my_tournament_response(registered: RegisteredTournament) -> MyTournamentResponse:
    """Map the read-only view of a tournament the player signed up for.

    Args:
        registered (RegisteredTournament): tournament, own registration and standings
    Returns:
        MyTournamentResponse: the public tournament with its status, the registration
            of the player and the final standings
    """
    tournament = registered.tournament
    registration = registered.registration

    return MyTournamentResponse(
        tournament=TournamentViewResponse(
            **dict(tournament_mapper.to_public_response(tournament)),
            # The clock decides, not the column: see effective_status.
            status=tournament.effective_status().value,
        ),
        registration=MyTournamentRegistrationResponse(
            status=registration.status.value,
            placement=registration.placement,
            points_awarded=registration.points_awarded,
            coins_awarded=registration.coins_awarded,
            refund_status=(
                registration.refund_status.value if registration.refund_status else None
            ),
            held_until=_deadline(registration),
            payment_in_progress=registration.payment_in_progress(),
        ),
        standings=[
            StandingResponse(
                placement=line.placement,
                player_id=line.player_id,
                name=line.name,
                points_awarded=line.points_awarded,
            )
            for line in registered.standings
        ],
    )


def to_checkout_response(checkout_url: str) -> RegistrationCheckoutResponse:
    """Map the checkout url to its response.

    Args:
        checkout_url (str): Mercado Pago checkout url
    Returns:
        RegistrationCheckoutResponse: the url
    """
    return RegistrationCheckoutResponse(checkout_url=checkout_url)
