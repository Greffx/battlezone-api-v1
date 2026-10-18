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
    losses: int = 0
