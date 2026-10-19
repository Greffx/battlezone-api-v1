"""
@module: ranking entry domain
"""

from typing import Optional

from pydantic import BaseModel


class RankingEntry(BaseModel):
    """A player's standing in the public ranking.

    A model of its own instead of reusing `Player`: the ranking is readable
    without a login, and `Player` carries the e-mail and the phone copied
    from the account. Nothing here is contact data.
    """

    position: int
    player_id: int
    name: Optional[str] = None
    score: int = 0
    wins: int = 0


class PlayerStanding(BaseModel):
    """What a player sees about their own standing.

    `position` is None while the player has not scored: the ranking lists
    who has points, so someone on zero has no place in it yet. The score is
    still reported, which is how the screen can say "you have no points"
    instead of showing nothing.
    """

    player_id: int
    name: Optional[str] = None
    score: int = 0
    wins: int = 0
    position: Optional[int] = None
