"""
@module: registration mapper

Translates the registration domain model into the player and organizer response DTOs.
"""

from api.schemas.registration_response_schemas import (
    RegistrationResponse,
    TournamentRegistrationResponse,
)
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
        registered_at=registration.registered_at,
        held_until=registration.held_until,
    )
