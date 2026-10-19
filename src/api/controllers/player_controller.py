"""
@module: player_controller
"""

from fastapi import APIRouter, Depends

from api.mappers import player_mapper, registration_mapper
from api.schemas.player_response_schemas import (
    PlayerStandingResponse,
    RankingResponse,
)
from api.schemas.registration_response_schemas import PlayerRegistrationListResponse
from api.validation.user_auth import get_current_user
from application.domain.models.user import User
from application.services.players_service import PlayersService
from application.services.registrations_service import RegistrationsService

player_controller = APIRouter(prefix="/players", tags=["players"])


@player_controller.get("/me/registrations", response_model=PlayerRegistrationListResponse)
def get_my_registrations(
    user: User = Depends(get_current_user),
) -> PlayerRegistrationListResponse:
    """List every registration of the logged-in user, latest first

    Each row carries a summary of its tournament, so the screen is drawn with
    one request instead of one per registration.

    Args:
        user (User): logged-in user, resolved from the bearer token
    Returns:
        PlayerRegistrationListResponse: registrations of the user, empty when
            the user never signed up for a tournament
    Raises:
        ForbiddenException: 403 when the account is an organizer
    """
    service = RegistrationsService()

    return registration_mapper.to_player_registration_list_response(
        service.list_my_registrations(user)
    )


@player_controller.get("/ranking", response_model=RankingResponse)
def get_ranking() -> RankingResponse:
    """List the players who scored, best first

    Open to anyone: the ranking is part of what the platform shows a visitor
    who is deciding whether to play here. It carries no contact data.

    Points come from the placements an organizer records when closing a
    tournament, weighted by category, so the table only moves when a
    tournament is finished.

    Returns:
        RankingResponse: top of the ranking, empty while nobody has scored
    """
    service = PlayersService()
    return player_mapper.to_ranking_response(service.list_ranking())


@player_controller.get("/me", response_model=PlayerStandingResponse)
def get_my_standing(user: User = Depends(get_current_user)) -> PlayerStandingResponse:
    """Read the score, record and ranking position of the logged-in player

    Args:
        user (User): logged-in user, resolved from the bearer token
    Returns:
        PlayerStandingResponse: standing of the player
    Raises:
        NotFoundException: 404 when the account has no player profile, which
            is the case for an organizer and for anyone who never signed up
    """
    service = PlayersService()
    return player_mapper.to_standing_response(service.get_standing(user))
