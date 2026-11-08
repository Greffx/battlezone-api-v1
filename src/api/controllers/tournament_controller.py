"""
@module: tournament_controller
"""

from typing import Annotated, Optional

from fastapi import APIRouter, Header, Query, Response

from api.mappers import tournament_mapper
from api.schemas.tournament_request_schemas import TournamentSearchRequest
from api.schemas.tournament_response_schemas import TournamentPublicResponse
from application.services.tournament_images_service import TournamentImagesService
from application.services.tournaments_service import TournamentsService
from utils.image_response import image_response

tournament_controller = APIRouter(prefix="/tournaments", tags=["tournaments"])


@tournament_controller.get("", response_model=list[TournamentPublicResponse])
def get_open_tournaments(
    search: Annotated[TournamentSearchRequest, Query()],
) -> list[TournamentPublicResponse]:
    """List the tournaments players can sign up for, soonest first

    Public on purpose: players browse tournaments before signing in.

    Sending latitude and longitude switches the answer to nearest first, cut
    to radiusKm, with the distance on every tournament. Half a position, or a
    value outside its range, answers 422 instead.

    Args:
        search (TournamentSearchRequest): game, city, position, radius and page
    Returns:
        list[TournamentPublicResponse]: open tournaments
    """
    service = TournamentsService()

    tournaments = service.list_open(
        game=search.game,
        city=search.city,
        latitude=search.latitude,
        longitude=search.longitude,
        # The radius measures from the player, so with nobody to measure from
        # there is nothing for it to cut and sending the default anyway would
        # only mislead whoever reads the query log.
        radius_km=search.radius_km if search.has_position() else None,
        page=search.page,
        page_size=search.page_size,
    )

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


@tournament_controller.get("/{tournament_id}/image")
def get_tournament_image(
    tournament_id: int, if_none_match: Optional[str] = Header(default=None)
) -> Response:
    """Serve the art of a tournament

    Public like the tournament itself, and a single URL whatever the format
    the organizer uploaded, so the client never has to guess an extension.

    Args:
        tournament_id (int): tournament id
        if_none_match (Optional[str]): the tag of the art the client already has
    Returns:
        Response: the image streamed from the open file, or 304 when the client has this one
    Raises:
        NotFoundException: 404 when the tournament has no art
    """
    handle, media_type = TournamentImagesService().read(tournament_id=tournament_id)

    return image_response(handle, media_type, if_none_match)
