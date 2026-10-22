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

    Every number is a sum over the tournaments the ranking was asked about, so
    with a game or a state filter on they are the score and the wins earned
    *there* — not the lifetime totals the player row holds.

    No coin balance here, on purpose: coins are what a player owns and not a
    measure of how they play, so the public table says nothing about anyone's
    money. The balance lives in `PlayerStanding`, which only its owner reads.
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

    This is the only model that carries `coins`, because it is the only one a
    player reads about themselves: the navbar and the account menu show the
    balance, and the public ranking does not.
    """

    player_id: int
    name: Optional[str] = None
    score: int = 0
    wins: int = 0
    coins: int = 0
    position: Optional[int] = None
