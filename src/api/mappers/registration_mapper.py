"""
@module: registration mapper

Translates the registration domain model into the player and organizer response DTOs.
"""

from api.schemas.registration_response_schemas import (
    PlayerRegistrationListResponse,
    PlayerRegistrationResponse,
    RegistrationResponse,
    RegistrationTournamentResponse,
    TournamentRegistrationResponse,
)
from application.domain.models.player_registration import PlayerRegistration
from application.domain.models.registration import Registration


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
        held_until=registration.held_until,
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
        status=registration.status.value,
        placement=registration.placement,
        registered_at=registration.registered_at,
        held_until=registration.held_until,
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

    return PlayerRegistrationResponse(
        id=registration.id,
        tournament_id=registration.tournament_id,
        player_id=registration.player.id,
        status=registration.status.value,
        registered_at=registration.registered_at,
        held_until=registration.held_until,
        tournament=RegistrationTournamentResponse(
            id=tournament.id,
            name=tournament.name,
            game=tournament.game.value,
            category=tournament.category.value,
            entry_fee=tournament.entry_fee,
            starts_at=tournament.starts_at,
            ends_at=tournament.ends_at,
            store_name=tournament.store_name,
            store_city=tournament.store_city,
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
