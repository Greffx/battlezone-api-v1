"""
@module: tournament_controller
"""

from typing import Optional

from fastapi import APIRouter, Query

from api.mappers import tournament_mapper
from api.schemas.tournament_response_schemas import TournamentPublicResponse
from application.domain.enums.card_game import CardGame
from application.services.tournaments_service import TournamentsService

tournament_controller = APIRouter(prefix="/tournaments", tags=["tournaments"])


@tournament_controller.get("", response_model=list[TournamentPublicResponse])
def get_open_tournaments(
    game: Optional[CardGame] = None,
    city: Optional[str] = Query(default=None, min_length=2, max_length=120),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100, alias="pageSize"),
) -> list[TournamentPublicResponse]:
    """List the tournaments players can sign up for, soonest first

    Public on purpose: players browse tournaments before signing in.

    Args:
        game (Optional[CardGame]): only tournaments of this game
        city (Optional[str]): only tournaments in this city
        page (int): page number, starting at 1
        page_size (int): tournaments per page
    Returns:
        list[TournamentPublicResponse]: open tournaments
    """
    service = TournamentsService()

    tournaments = service.list_open(game=game, city=city, page=page, page_size=page_size)

    return [tournament_mapper.to_public_response(tournament) for tournament in tournaments]


@tournament_controller.get("/{tournament_id}", response_model=TournamentPublicResponse)
def get_open_tournament(tournament_id: int) -> TournamentPublicResponse:
    """Get a tournament players can sign up for

    Args:
        tournament_id (int): tournament id
    Returns:
        TournamentPublicResponse: open tournament
    Raises:
        NotFoundException: 404 when the tournament does not exist or is not open
    """
    service = TournamentsService()
    return tournament_mapper.to_public_response(service.get_open(tournament_id=tournament_id))
