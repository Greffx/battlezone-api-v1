"""
@module: registration placement domain
"""

from pydantic import BaseModel


class RegistrationPlacement(BaseModel):
    """One line of the final standings the organizer sends.

    It points at a registration instead of a player: the organizer is looking
    at the list of who signed up for this tournament, and the registration is
    what ties a player to it. The player behind it is resolved on the way in,
    which is also where it is checked that the registration belongs to the
    tournament and is still active.
    """

    registration_id: int
    placement: int


class PlacementAward(BaseModel):
    """A placement already priced, ready to be written.

    The points are worked out before the transaction opens, so the write is
    only writing: the placement goes to the registration and the points go to
    the score of the player.
    """

    registration_id: int
    player_id: int
    placement: int
    points: int
