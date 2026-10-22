"""
@module: achievement domain
"""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel


class Achievement(BaseModel):
    """A badge a player earned, as the profile shows it.

    Every field but the id is optional because every column but the id is
    nullable in the table, and the table is older than anything that writes to
    it: nothing in the platform awards an achievement yet, so the first rows
    will be whatever the first writer puts there. A model that demanded a name
    and a date would turn a half-filled row into a 500 on a public page.

    The table is read and never seeded. An empty list is the honest answer
    while no achievement exists, and inventing one would be the profile
    claiming something the player never did.
    """

    id: Optional[int] = None
    player_id: Optional[int] = None
    name: Optional[str] = None
    description: Optional[str] = None
    acquired_at: Optional[datetime] = None
