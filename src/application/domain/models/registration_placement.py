"""
@module: registration placement domain
"""

from typing import Optional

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


class TournamentAward(BaseModel):
    """What one registration takes home, already priced and ready to write.

    There is one of these for every player who actually played, not only for
    the five who placed: ranking points are a prize for finishing well, while
    coins are paid for turning up, so the list that closes a tournament has to
    cover the whole field. `placement` is None for everybody outside the top
    five, which is most of it.

    Everything is worked out before the transaction opens, so the write is
    only writing: the placement and the two amounts go to the registration,
    and the same amounts are added to the totals of the player.
    """

    registration_id: int
    player_id: int
    placement: Optional[int] = None
    points: int = 0
    coins: int = 0

    def grants_win(self) -> bool:
        """Whether this award counts a tournament win for the player.

        `wins` counts tournaments won, not matches: nothing in the system
        records a match result, so the only win it can honestly report is a
        first place. A win is counted even when the turnout paid no points,
        because the player did win the tournament.

        Returns:
            bool: True when the award is a first place
        """
        return self.placement == 1

    def pays_nothing(self) -> bool:
        """Whether this award leaves the totals of the player untouched.

        A tournament below the floor of its category pays neither points nor
        coins, and most of the field never places, so the transaction can skip
        the row lock on the player instead of adding zero to it.

        Returns:
            bool: True when there is nothing to credit
        """
        return not self.points and not self.coins and not self.grants_win()
