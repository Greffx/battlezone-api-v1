"""
@module: tournament mapper

Translates the tournament domain model into the organizer and player response DTOs.
"""

from api.mappers import company_mapper
from api.schemas.tournament_response_schemas import (
    TournamentPublicResponse,
    TournamentResponse,
    TournamentStoreResponse,
)
from application.domain.models.tournament import Tournament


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
        entry_fee=tournament.entry_fee,
        starts_at=tournament.starts_at,
        ends_at=tournament.ends_at,
        registration_closes_at=tournament.registration_closes_at,
        status=tournament.status.value,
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
        entry_fee=tournament.entry_fee,
        starts_at=tournament.starts_at,
        ends_at=tournament.ends_at,
        registration_closes_at=tournament.registration_closes_at,
        store=TournamentStoreResponse(
            name=tournament.company.name,
            address=company_mapper.to_address_response(tournament.company.address),
        ),
    )
