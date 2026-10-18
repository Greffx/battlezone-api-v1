"""
@module: tournament mapper

Translates the tournament domain model into the organizer and player response DTOs.
"""

from typing import Optional

from api.mappers import company_mapper
from api.schemas.tournament_response_schemas import (
    TournamentPublicResponse,
    TournamentResponse,
    TournamentStoreResponse,
)
from application.domain.models.tournament import Tournament

# What a screen can use: "1.6 km" reads as a distance, "1.5657537966966995 km"
# reads as noise, and a tenth of a kilometre is already finer than the
# geocoding behind it.
DISTANCE_DECIMALS = 1


def _to_distance(distance_km: Optional[float]) -> Optional[float]:
    """Round the measured distance to what is worth showing.

    Args:
        distance_km (Optional[float]): distance measured by the read query
    Returns:
        Optional[float]: distance in kilometres, or None when there is none
    """
    if distance_km is None:
        return None

    return round(distance_km, DISTANCE_DECIMALS)


def to_response(tournament: Tournament) -> TournamentResponse:
    """Map the domain tournament to the organizer DTO.

    Args:
        tournament (Tournament): domain tournament with its company
    Returns:
        TournamentResponse: tournament as the organizer manages it
    """
    return TournamentResponse(
        id=tournament.id,
        company_id=tournament.company.id,
        company_name=tournament.company.name,
        name=tournament.name,
        description=tournament.description,
        game=tournament.game.value,
        category=tournament.category.value,
        structure=tournament.structure.value,
        rounds=tournament.rounds,
        top_cut=tournament.top_cut,
        max_players=tournament.max_players,
        occupied_seats=tournament.occupied_seats,
        entry_fee=tournament.entry_fee,
        requires_decklist=tournament.requires_decklist,
        allows_waitlist=tournament.allows_waitlist,
        starts_at=tournament.starts_at,
        ends_at=tournament.ends_at,
        registration_closes_at=tournament.registration_closes_at,
        # The clock decides, not the column: see Tournament.effective_status.
        status=tournament.effective_status().value,
        created_at=tournament.created_at,
    )


def to_public_response(tournament: Tournament) -> TournamentPublicResponse:
    """Map the domain tournament to the player DTO.

    Args:
        tournament (Tournament): domain tournament with its company
    Returns:
        TournamentPublicResponse: tournament as players see it
    """
    return TournamentPublicResponse(
        id=tournament.id,
        name=tournament.name,
        description=tournament.description,
        game=tournament.game.value,
        category=tournament.category.value,
        structure=tournament.structure.value,
        rounds=tournament.rounds,
        top_cut=tournament.top_cut,
        max_players=tournament.max_players,
        occupied_seats=tournament.occupied_seats,
        entry_fee=tournament.entry_fee,
        requires_decklist=tournament.requires_decklist,
        allows_waitlist=tournament.allows_waitlist,
        starts_at=tournament.starts_at,
        ends_at=tournament.ends_at,
        registration_closes_at=tournament.registration_closes_at,
        store=TournamentStoreResponse(
            name=tournament.company.name,
            address=company_mapper.to_address_response(tournament.company.address),
        ),
        distance_km=_to_distance(tournament.distance_km),
    )
