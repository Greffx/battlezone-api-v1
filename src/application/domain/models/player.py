"""
@module: player domain
"""

from typing import Optional

from pydantic import BaseModel


class Player(BaseModel):
    """Player profile of a user.

    It is created on the first registration instead of on signup, so nobody
    fills a form to sign up for a tournament. Contact data is copied from the
    account, the same way the organizer profile does it.
    """

    id: Optional[int] = None
    user_id: int
    name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    score: int = 0
    wins: int = 0
    # Coins are the currency of the profile shop, credited when a tournament
    # is closed. Like `score`, this is a denormalized total: the credits
    # themselves live one per registration, in `coins_awarded`.
    coins: int = 0
    # The place this player holds in the public ranking, counted by the
    # ranking itself and not stored anywhere: it is carried only by the reads
    # that join it, which today means the list the organizer reads of who
    # signed up for their tournament.
    #
    # None is what the ranking answers about anybody who has never scored, and
    # it is also what a read that did not join the ranking leaves here. The two
    # are the same statement — "there is no position to print" — and no caller
    # may conclude from a None that the player is unranked unless it asked.
    position: Optional[int] = None
