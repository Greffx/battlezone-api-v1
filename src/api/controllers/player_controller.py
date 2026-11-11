"""
@module: player_controller
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from api.mappers import player_mapper, registration_mapper, store_credit_mapper
from api.schemas.player_request_schemas import (
    PlayerSearchRequest,
    RankingSearchRequest,
)
from api.schemas.player_response_schemas import (
    PlayerProfileResponse,
    PlayerSearchResponse,
    PlayerStandingResponse,
    RankingResponse,
)
from api.schemas.registration_response_schemas import (
    MyTournamentResponse,
    PlayerRegistrationListResponse,
)
from api.schemas.store_credit_response_schemas import (
    StoreCreditBalanceResponse,
    StoreCreditEntryResponse,
)
from api.validation.user_auth import get_current_user
from application.domain.models.user import User
from application.services.players_service import PlayersService
from application.services.registrations_service import RegistrationsService
from application.services.store_credits_service import StoreCreditsService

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


@player_controller.get(
    "/me/registrations/{tournament_id}", response_model=MyTournamentResponse
)
def get_my_registered_tournament(
    tournament_id: int,
    user: User = Depends(get_current_user),
) -> MyTournamentResponse:
    """Read, without acting, a tournament the logged-in player signed up for

    The public detail only answers for open tournaments, so a player could not
    look back at one that is under way, ended or cancelled. This answers for
    any of them, to the players who have a registration in it, whatever the
    state of that registration.

    The final standings come only when the tournament is finished, with the
    public name of each player and the points they took, like the ranking.

    Args:
        tournament_id (int): tournament id
        user (User): logged-in user, resolved from the bearer token
    Returns:
        MyTournamentResponse: tournament, own registration and standings
    Raises:
        ForbiddenException: 403 when the account is an organizer
        NotFoundException: 404 when the player has no registration in the
            tournament, when it does not exist, and while it is a draft
    """
    service = RegistrationsService()

    return registration_mapper.to_my_tournament_response(
        service.get_my_tournament(user, tournament_id=tournament_id)
    )


@player_controller.get("/ranking", response_model=RankingResponse)
def get_ranking(
    search: Annotated[RankingSearchRequest, Query()],
) -> RankingResponse:
    """List the players who scored, best first

    Open to anyone: the ranking is part of what the platform shows a visitor
    who is deciding whether to play here. It carries no contact data.

    Points come from the placements an organizer records when closing a
    tournament, weighted by category, so the table only moves when a
    tournament is finished.

    `game` narrows it to one card game and `state` to the UF of the store that
    hosted the tournament, which is how a player finds the best Magic players
    in their own state. With neither, the answer is the overall ranking, read
    from the same awards: no filter can disagree with no filter.

    Args:
        search (RankingSearchRequest): game and state to count, both optional
    Returns:
        RankingResponse: top of the ranking, empty while nobody has scored
    """
    service = PlayersService()

    return player_mapper.to_ranking_response(
        service.list_ranking(game=search.game, state=search.state)
    )


@player_controller.get("/me", response_model=PlayerStandingResponse)
def get_my_standing(user: User = Depends(get_current_user)) -> PlayerStandingResponse:
    """Read the score, coins, record and ranking position of the logged-in player

    The totals are the denormalized ones on the player row, which is what the
    navbar reads on every screen. The closing of a tournament is what keeps
    them true, and the ranking is summed from the awards behind them.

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


@player_controller.get("/me/credits", response_model=list[StoreCreditBalanceResponse])
def get_my_credits(
    user: User = Depends(get_current_user),
) -> list[StoreCreditBalanceResponse]:
    """List the stores the logged-in player has credit to spend at

    The wallet. Store credit is money a shop owes the player — part of an
    entry fee handed back, a prize paid in credit, something granted at the
    counter — and it is owed by one shop: a chain with three stores keeps
    three balances, because the credit is spent over a counter and that
    counter is in one city.

    Only stores with something in them are listed. A balance spent to the last
    cent is not somewhere there is money to spend, and the statement of that
    store can still be opened directly.

    Each row carries the address of the store and whether it has a picture, so
    the screen is drawn with one request.

    Args:
        user (User): logged-in user, resolved from the bearer token
    Returns:
        list[StoreCreditBalanceResponse]: balances, by store name, empty when
            the player has credit nowhere
    Raises:
        NotFoundException: 404 when the account has no player profile, which
            is the case for an organizer and for anyone who never signed up
    """
    service = StoreCreditsService()

    return [
        store_credit_mapper.to_balance_response(balance)
        for balance in service.list_my_balances(user)
    ]


@player_controller.get(
    "/me/credits/{company_id}/entries", response_model=list[StoreCreditEntryResponse]
)
def get_my_credit_entries(
    company_id: int,
    user: User = Depends(get_current_user),
) -> list[StoreCreditEntryResponse]:
    """Read the statement of the logged-in player at one store, newest first

    Every movement that made the balance, which is all there is: no total is
    stored anywhere, the balance is the sum of these rows. A movement from a
    tournament names the tournament; one keyed in at the counter carries the
    note the organizer typed.

    A store the player has never been to answers an empty list, not a 404:
    there is nothing private about a balance of nothing.

    Args:
        company_id (int): store whose statement to read
        user (User): logged-in user, resolved from the bearer token
    Returns:
        list[StoreCreditEntryResponse]: movements, newest first
    Raises:
        NotFoundException: 404 when the account has no player profile
    """
    service = StoreCreditsService()

    return [
        store_credit_mapper.to_entry_response(entry)
        for entry in service.list_my_entries(user, company_id=company_id)
    ]


@player_controller.get("/search", response_model=PlayerSearchResponse)
def search_players(
    search: Annotated[PlayerSearchRequest, Query()],
) -> PlayerSearchResponse:
    """Find players by a piece of their name

    Open to anyone, like the profile it leads to: it is the magnifier in the
    navbar, and how a visitor gets from a name they heard at the store to the
    page about that person. It carries no contact data and no coin balance.

    The match ignores case. A player who has never scored is part of the
    answer, with a null position: they have a profile, and this is the only
    way anybody will find it.

    `q` is required and at least two characters long, so a stray keystroke is
    refused with a 422 rather than answered with an arbitrary slice of the
    platform. The answer is capped, best scored first.

    Args:
        search (PlayerSearchRequest): text typed in the search box
    Returns:
        PlayerSearchResponse: players found, empty when nobody matches
    """
    service = PlayersService()

    return player_mapper.to_search_response(service.search_by_name(search.q))


# Declared last on purpose: FastAPI matches routes in order, and a path
# parameter sitting above `/ranking` or `/me` would swallow both.
@player_controller.get("/{player_id}", response_model=PlayerProfileResponse)
def get_player_profile(player_id: int) -> PlayerProfileResponse:
    """Read the public profile of a player and the tournaments they played

    Open to anyone, like the ranking it is reached from: it is what a visitor
    opens to see how somebody plays. It carries no contact data and no coin
    balance — the e-mail and the phone belong to the account, and the balance
    is read by its owner alone through `/players/me`.

    The history lists finished tournaments the player really sat down for,
    latest first and capped: a tournament still to be played is not a result,
    and a seat given back was never disputed. `tournamentsPlayed`, `podiums`
    and `pointsOverTime` are counted over those same registrations, uncapped,
    so the header and the chart agree with the list and with the ranking.

    `positions` is where the player stands in every slice of the ranking they
    are in: the overall table first, then one per game they have points in,
    each read through the query that draws the filtered ranking itself.
    `monthlyRanking` crosses the same slices with time: per month, from the
    first one with points to the current one, the points, the total and the
    place the ranking gave at the end of it.

    There is no count of defeats and no win rate: the platform records where
    somebody finished a tournament, not who won a match, so a loss is not a
    fact it holds. `wins` is tournaments won.

    A player who exists but never played answers 200 with an empty history,
    no positions, zeroed counters and an empty curve. That is a profile, not
    a missing one.

    Args:
        player_id (int): player id, as the ranking reports it
    Returns:
        PlayerProfileResponse: profile of the player with their history
    Raises:
        NotFoundException: 404 when there is no player with this id
    """
    service = PlayersService()

    return player_mapper.to_profile_response(service.get_public_profile(player_id))
