"""
@module: player response schemas
"""

from typing import Optional

from api.schemas.common_schemas import ApiModel


class RankingEntryResponse(ApiModel):
    """One place in the public ranking.

    Carries no contact data on purpose: this is readable without a login.
    """

    position: int
    player_id: int
    name: Optional[str] = None
    score: int
    wins: int


class RankingResponse(ApiModel):
    """The ranking in an envelope, the same shape the notifications use."""

    items: list[RankingEntryResponse]


class PlayerStandingResponse(ApiModel):
    """What a player reads about their own standing.

    `position` is null while the player has not scored, because the ranking
    lists who has points. The score still comes, so the screen can say "no
    points yet" instead of showing nothing.
    """

    id: int
    name: Optional[str] = None
    score: int
    wins: int
    position: Optional[int] = None
