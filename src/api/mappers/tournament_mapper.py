"""
@module: tournament mapper

Translates the tournament domain model into the organizer and player response DTOs.
"""

from typing import Optional

from api.mappers import company_mapper
from api.schemas.tournament_request_schemas import (
    RegistrationPlacementRequest,
    TournamentPrizeRequest,
)
from api.schemas.tournament_response_schemas import (
    RankingPointsResponse,
    TournamentPrizeResponse,
    TournamentPublicResponse,
    TournamentResponse,
    TournamentStoreResponse,
)
from application.domain.models.ranking_points import RankingPoints
from application.domain.models.registration_placement import RegistrationPlacement
from application.domain.models.service_fee import service_fee, total_due
from application.domain.models.tournament import Tournament
from application.domain.models.tournament_prize import TournamentPrize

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


def to_prizes(
    requests: Optional[list[TournamentPrizeRequest]],
) -> Optional[list[TournamentPrize]]:
    """Map the prize DTOs to the domain models.

    None travels through as None, because on an update it means "keep the
    stored prizes", which an empty list would not.

    Args:
        requests (Optional[list[TournamentPrizeRequest]]): prizes received in
            the request body, or None when the field was not sent
    Returns:
        Optional[list[TournamentPrize]]: domain prizes, without ids, or None
    """
    if requests is None:
        return None

    return [
        TournamentPrize(
            placement=request.placement,
            kind=request.kind,
            amount_cents=request.amount_cents,
            description=request.description,
        )
        for request in requests
    ]


def to_placements(
    requests: list[RegistrationPlacementRequest],
) -> list[RegistrationPlacement]:
    """Map the standings DTOs to the domain models.

    Args:
        requests (list[RegistrationPlacementRequest]): standings received in
            the request body, possibly empty
    Returns:
        list[RegistrationPlacement]: domain standings, in the order they arrived
    """
    return [
        RegistrationPlacement(
            registration_id=request.registration_id,
            placement=request.placement,
        )
        for request in requests
    ]


def _to_ranking_points(points: list[RankingPoints]) -> list[RankingPointsResponse]:
    """Map the award table of a tournament to the response DTOs.

    Args:
        points (list[RankingPoints]): award table, first place first
    Returns:
        list[RankingPointsResponse]: award table as exposed by the API
    """
    return [
        RankingPointsResponse(
            placement=entry.placement, points=entry.points, coins=entry.coins
        )
        for entry in points
    ]


def _to_prize_responses(prizes: list[TournamentPrize]) -> list[TournamentPrizeResponse]:
    """Map the domain prizes to the response DTOs.

    Args:
        prizes (list[TournamentPrize]): prizes of the tournament, first place first
    Returns:
        list[TournamentPrizeResponse]: prizes as exposed by the API
    """
    return [
        TournamentPrizeResponse(
            placement=prize.placement,
            kind=prize.kind.value,
            amount_cents=prize.amount_cents,
            description=prize.description,
        )
        for prize in prizes
    ]


def to_response(tournament: Tournament) -> TournamentResponse:
    """Map the domain tournament to the organizer DTO.

    Deliberately narrower than the public one: `ranking_points` and
    `participation_coins` are left out, and `cashback` and `prizes` are not.

    The two sides read the same tournament for different reasons. The player
    is deciding whether to come, and points and coins are the pull — what the
    afternoon is worth to a ranking and to a collection. The organizer is
    settling the day: the cashback is money their own store owes back, and the
    prizes are what goes over the counter. Points and coins cost the shop
    nothing and the organizer does not act on them, so putting them here would
    be answering a question nobody asked, in the screen where the amounts that
    do matter have to be easy to find.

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
        card_format=tournament.card_format.value,
        card_format_locked=tournament.card_format_locked(),
        rounds=tournament.rounds,
        top_cut=tournament.top_cut,
        max_players=tournament.max_players,
        occupied_seats=tournament.occupied_seats,
        entry_fee=tournament.entry_fee,
        cashback=tournament.cashback,
        prizes=_to_prize_responses(tournament.prizes),
        requires_decklist=tournament.requires_decklist,
        allows_waitlist=tournament.allows_waitlist,
        starts_at=tournament.starts_at,
        ends_at=tournament.ends_at,
        registration_closes_at=tournament.registration_closes_at,
        # The clock decides, not the column: see Tournament.effective_status.
        status=tournament.effective_status().value,
        # And the column alongside it, which is the only way to tell a
        # tournament whose dates have passed from one that was really closed.
        stored_status=tournament.status.value,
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
        card_format=tournament.card_format.value,
        rounds=tournament.rounds,
        top_cut=tournament.top_cut,
        max_players=tournament.max_players,
        occupied_seats=tournament.occupied_seats,
        waitlisted_count=tournament.waitlisted_count,
        entry_fee=tournament.entry_fee,
        service_fee=service_fee(tournament.entry_fee),
        total_due=total_due(tournament.entry_fee),
        cashback=tournament.cashback,
        prizes=_to_prize_responses(tournament.prizes),
        requires_decklist=tournament.requires_decklist,
        allows_waitlist=tournament.allows_waitlist,
        starts_at=tournament.starts_at,
        ends_at=tournament.ends_at,
        registration_closes_at=tournament.registration_closes_at,
        ranking_points=_to_ranking_points(tournament.ranking_points()),
        min_players_to_score=tournament.min_players_to_score(),
        participation_coins=tournament.participation_coins(),
        store=TournamentStoreResponse(
            id=tournament.company.id,
            name=tournament.company.name,
            address=company_mapper.to_address_response(tournament.company.address),
        ),
        distance_km=_to_distance(tournament.distance_km),
    )
