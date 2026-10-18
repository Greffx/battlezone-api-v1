"""
@module: player mapper

Translates the ranking domain models into their DTOs.
"""

from api.schemas.player_response_schemas import (
    PlayerStandingResponse,
    RankingEntryResponse,
    RankingResponse,
)
from application.domain.models.ranking_entry import PlayerStanding, RankingEntry


def to_ranking_response(entries: list[RankingEntry]) -> RankingResponse:
    """Map the ranking to its DTO.

    Args:
        entries (list[RankingEntry]): players who scored, in order
    Returns:
        RankingResponse: ranking as the API answers it
    """
    return RankingResponse(
        items=[
            RankingEntryResponse(
                position=entry.position,
                player_id=entry.player_id,
                name=entry.name,
                score=entry.score,
                wins=entry.wins,
            )
            for entry in entries
        ]
    )


def to_standing_response(standing: PlayerStanding) -> PlayerStandingResponse:
    """Map the standing of one player to its DTO.

    Args:
        standing (PlayerStanding): score, record and position
    Returns:
        PlayerStandingResponse: standing as the API answers it
    """
    return PlayerStandingResponse(
        id=standing.player_id,
        name=standing.name,
        score=standing.score,
        wins=standing.wins,
        position=standing.position,
    )
