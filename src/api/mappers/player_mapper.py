"""
@module: player mapper

Translates the ranking domain models into their DTOs.
"""

from typing import Optional

from api.schemas.player_response_schemas import (
    FavoriteCardResponse,
    FavoriteDecklistResponse,
    PrestigeResponse,
    PublicCustomizationResponse,
    PublicEquippedResponse,
    PublicItemResponse,
    PublicShowcaseResponse,
    PlayerAchievementResponse,
    PlayerGamePositionResponse,
    PlayerHistoryEntryResponse,
    PlayerMonthlyRankingResponse,
    PlayerMonthResponse,
    PlayerPointsEntryResponse,
    PlayerProfileResponse,
    PlayerSearchResponse,
    PlayerSearchResultResponse,
    PlayerStandingResponse,
    RankingEntryResponse,
    RankingResponse,
)
from application.domain.models.achievement import Achievement
from application.domain.models.player_profile import (
    PlayerGamePosition,
    PlayerMonthEntry,
    PlayerMonthlyRanking,
    PlayerPointsEntry,
    PlayerProfile,
    PlayerSearchResult,
)
from application.domain.models.player_item import PlayerItem
from application.domain.models.player_registration import PlayerRegistration
from application.domain.models.public_customization import PublicCustomization
from application.domain.models.ranking_entry import PlayerStanding, RankingEntry


def to_ranking_response(entries: list[RankingEntry]) -> RankingResponse:
    """Map the ranking to its DTO.

    The coin balance is not carried over: the ranking is public and a balance
    is not. Only `to_standing_response` reports it, to its owner.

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
        coins=standing.coins,
        position=standing.position,
    )


def _to_history_entry_response(
    player_registration: PlayerRegistration,
) -> PlayerHistoryEntryResponse:
    """Map one played tournament for the public profile.

    This is the line where the public history parts from the private one: the
    domain registration carries `coins_awarded` and a whole player with the
    contact data behind it, and neither is copied over. Listing the fields out
    instead of dumping the model is what makes that a decision rather than an
    accident.

    Args:
        player_registration (PlayerRegistration): registration and its tournament
    Returns:
        PlayerHistoryEntryResponse: one row of the public history
    """
    registration = player_registration.registration
    tournament = player_registration.tournament

    return PlayerHistoryEntryResponse(
        tournament_id=tournament.id,
        name=tournament.name,
        game=tournament.game.value,
        category=tournament.category.value,
        starts_at=tournament.starts_at,
        store_name=tournament.store_name,
        store_city=tournament.store_city,
        state=tournament.store_state,
        placement=registration.placement,
        points_awarded=registration.points_awarded,
    )


def _to_game_position_response(
    position: PlayerGamePosition,
) -> PlayerGamePositionResponse:
    """Map one slice of the ranking a player appears in.

    The game travels as its value and not as the enum member, which is the
    same thing every other public payload does with it: the screen prints the
    string the rest of the API speaks, and `null` means the overall ranking.

    Args:
        position (PlayerGamePosition): the slice and the place held in it
    Returns:
        PlayerGamePositionResponse: one line of the standings of a profile
    """
    return PlayerGamePositionResponse(
        game=position.game.value if position.game else None,
        position=position.position,
    )


def _to_points_entry_response(entry: PlayerPointsEntry) -> PlayerPointsEntryResponse:
    """Map one point of the score curve of a profile.

    Args:
        entry (PlayerPointsEntry): a day, what it paid and the running total
    Returns:
        PlayerPointsEntryResponse: one point of the chart
    """
    return PlayerPointsEntryResponse(
        date=entry.date,
        points=entry.points,
        total=entry.total,
    )


def _to_month_responses(entries: list[PlayerMonthEntry]) -> list[PlayerMonthResponse]:
    """Map one series of the monthly ranking, oldest month first.

    Args:
        entries (list[PlayerMonthEntry]): months of one slice
    Returns:
        list[PlayerMonthResponse]: the same months as the API answers them
    """
    return [
        PlayerMonthResponse(
            month=entry.month,
            points=entry.points,
            total=entry.total,
            position=entry.position,
        )
        for entry in entries
    ]


def _to_monthly_ranking_response(
    ranking: PlayerMonthlyRanking,
) -> PlayerMonthlyRankingResponse:
    """Map the monthly ranking, keyed by game value like `positions`.

    Args:
        ranking (PlayerMonthlyRanking): the overall series and one per game
    Returns:
        PlayerMonthlyRankingResponse: the series as the API answers them
    """
    return PlayerMonthlyRankingResponse(
        all=_to_month_responses(ranking.all),
        games={
            game.value: _to_month_responses(entries)
            for game, entries in ranking.games.items()
        },
    )


def _to_achievement_response(achievement: Achievement) -> PlayerAchievementResponse:
    """Map one badge of a profile.

    The player id on the domain model is not carried over: the payload is
    already the profile of that player, and repeating it on every badge would
    be noise the screen has to ignore.

    Args:
        achievement (Achievement): badge as the table holds it
    Returns:
        PlayerAchievementResponse: one badge as the API answers it
    """
    return PlayerAchievementResponse(
        id=achievement.id,
        name=achievement.name,
        description=achievement.description,
        acquired_at=achievement.acquired_at,
    )


def _to_public_item(possession: Optional[PlayerItem]) -> Optional[PublicItemResponse]:
    """Map an equipped possession, leaving out its ids and its price.

    Args:
        possession (Optional[PlayerItem]): the possession in a slot, if any
    Returns:
        Optional[PublicItemResponse]: the item with the year of its award, None for an empty slot
    """
    if possession is None:
        return None

    item = possession.item

    return PublicItemResponse(
        slug=item.slug,
        style_slug=item.style_slug,
        kind=item.kind,
        name=item.name,
        rarity=item.rarity,
        variant=possession.variant,
    )


def _to_public_customization(
    custom: Optional[PublicCustomization],
) -> Optional[PublicCustomizationResponse]:
    """Map the personalization of a public profile, field by field.

    Args:
        custom (Optional[PublicCustomization]): what a visitor may read, None if never saved
    Returns:
        Optional[PublicCustomizationResponse]: the DTO, None when there is none
    """
    if custom is None:
        return None

    favorite = custom.favorite_decklist

    return PublicCustomizationResponse(
        bio=custom.bio,
        has_avatar=custom.has_avatar,
        avatar_version=custom.avatar_version,
        equipped=PublicEquippedResponse(
            background=_to_public_item(custom.equipped.background),
            border=_to_public_item(custom.equipped.border),
            frame=_to_public_item(custom.equipped.frame),
            title=_to_public_item(custom.equipped.title),
            emblems=[_to_public_item(emblem) for emblem in custom.equipped.emblems],
        ),
        dim_percent=custom.dim_percent,
        motion=custom.motion.value,
        accent=custom.accent,
        showcases=[
            PublicShowcaseResponse(key=entry.key.value, visible=entry.visible)
            for entry in custom.showcases
        ],
        favorite_decklist=(
            FavoriteDecklistResponse(
                id=favorite.id,
                name=favorite.name,
                game=favorite.game.value,
                card_count=favorite.card_count,
                cards=[FavoriteCardResponse(id=card.id, name=card.name) for card in favorite.cards],
            )
            if favorite
            else None
        ),
    )


def to_profile_response(profile: PlayerProfile) -> PlayerProfileResponse:
    """Map the public profile of a player to its DTO.

    Every list is spelled out field by field rather than dumped, which is what
    keeps the e-mail, the phone and the coin balance behind the history and
    the achievements out of a payload anybody can read.

    Args:
        profile (PlayerProfile): the player, their standings, what they played
            and what they have earned
    Returns:
        PlayerProfileResponse: profile as the API answers it, with no contact
            data and no coin balance
    """
    return PlayerProfileResponse(
        player_id=profile.player_id,
        name=profile.name,
        position=profile.position,
        positions=[
            _to_game_position_response(position) for position in profile.positions
        ],
        score=profile.score,
        wins=profile.wins,
        tournaments_played=profile.tournaments_played,
        podiums=profile.podiums,
        points_over_time=[
            _to_points_entry_response(entry) for entry in profile.points_over_time
        ],
        monthly_ranking=_to_monthly_ranking_response(profile.monthly_ranking),
        achievements=[
            _to_achievement_response(achievement)
            for achievement in profile.achievements
        ],
        history=[_to_history_entry_response(played) for played in profile.history],
        customization=_to_public_customization(profile.customization),
        prestige=PrestigeResponse(
            level=profile.prestige.level,
            xp=profile.prestige.xp,
            level_xp=profile.prestige.level_xp,
            next_level_xp=profile.prestige.next_level_xp,
        ),
    )


def to_search_response(results: list[PlayerSearchResult]) -> PlayerSearchResponse:
    """Map the hits of the player search to their DTO.

    Args:
        results (list[PlayerSearchResult]): players found, best scored first
    Returns:
        PlayerSearchResponse: hits as the API answers them, with no contact
            data and no coin balance
    """
    return PlayerSearchResponse(
        items=[
            PlayerSearchResultResponse(
                player_id=result.player_id,
                name=result.name,
                position=result.position,
                score=result.score,
            )
            for result in results
        ]
    )
