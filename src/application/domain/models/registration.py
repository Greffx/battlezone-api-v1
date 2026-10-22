"""
@module: registration domain
"""

from datetime import datetime, timedelta
from typing import Optional

from pydantic import BaseModel

from application.domain.enums.registration_status import RegistrationStatus
from application.domain.models.player import Player
from utils import datetime_utils

# How long a player keeps a seat claimed from the waitlist. It is the time to
# finish the registration: today only confirming it, tomorrow paying for it.
HOLD_DURATION = timedelta(minutes=15)

# A seat opening tells the whole waitlist at once, and several players giving
# their seat back in a row would mail the same person again and again. Nobody
# hears about a seat twice inside this window.
WAITLIST_NOTICE_COOLDOWN = timedelta(minutes=30)


class Registration(BaseModel):
    """Registration of a player in a tournament.

    The tournament is kept as an id instead of a nested object: a registration
    is always read in the context of one tournament, and nesting it would drag
    the company and the address of the store into every row of the list.
    """

    id: Optional[int] = None
    player: Player
    tournament_id: int
    status: RegistrationStatus = RegistrationStatus.CONFIRMED
    # Where the player finished, 1 to 5, written when the organizer closes the
    # tournament. None for everybody who did not score, which is most of the
    # field and every registration of a tournament that has not ended yet.
    placement: Optional[int] = None
    # What this one registration earned, written by the same transaction that
    # writes the placement. They are the source the ranking sums, which is how
    # it can be filtered by game or by state: a total on the player could only
    # ever answer "everything, everywhere". Zero is the honest value for
    # somebody who played without placing, for a turnout below the floor of
    # its category, and for a tournament that has not been closed yet.
    points_awarded: int = 0
    coins_awarded: int = 0
    registered_at: Optional[datetime] = None
    held_until: Optional[datetime] = None
    waitlist_notified_at: Optional[datetime] = None
    waitlist_email_id: Optional[str] = None

    def occupies_seat(self, now: Optional[datetime] = None) -> bool:
        """Whether this registration is taking one of the seats of the tournament.

        A seat is taken by whoever is confirmed, already checked in, or holding
        it while finishing the registration. An expired hold takes nothing: the
        player ran out of time and the seat is free again.

        The same rule is written in SQL in COUNT_OCCUPIED_SEATS, because
        counting the seats of a tournament cannot load every row to ask here.

        Args:
            now (Optional[datetime]): reference time, defaults to the clock
        Returns:
            bool: True when the registration holds a seat
        """
        if self.is_active():
            return True

        return self.has_valid_hold(now)

    def is_active(self) -> bool:
        """Whether the player is really in the tournament, and not waiting or out.

        Confirmed and checked in are the two statuses of somebody who played:
        a cancelled registration gave the seat back, and a waitlisted or
        holding one never had it for the whole tournament. It is the rule that
        decides who can be given a placement when the standings are typed in.

        Returns:
            bool: True when the registration is a seat in use
        """
        return self.status in (RegistrationStatus.CONFIRMED, RegistrationStatus.CHECKED_IN)

    def has_valid_hold(self, now: Optional[datetime] = None) -> bool:
        """Whether the player is holding a seat and still has time to confirm it.

        Args:
            now (Optional[datetime]): reference time, defaults to the clock
        Returns:
            bool: True while the hold stands
        """
        if self.status != RegistrationStatus.HELD or self.held_until is None:
            return False

        return self.held_until > (now or datetime_utils.now())

    def can_be_notified_about_seat(self, now: Optional[datetime] = None) -> bool:
        """Whether the player can be told again that a seat opened.

        Args:
            now (Optional[datetime]): reference time, defaults to the clock
        Returns:
            bool: True when nobody told this player recently
        """
        if self.waitlist_notified_at is None:
            return True

        return self.waitlist_notified_at < (now or datetime_utils.now()) - WAITLIST_NOTICE_COOLDOWN


class BatchCheckIn(BaseModel):
    """What one check-in of a whole selection actually did.

    Two lists instead of one, because "it worked" is not the same answer as
    "it was already like that": the organizer who ticks the twelve names on
    the screen has to be told which of them this call moved. `checked_in` is
    the change — the rows that went from confirmed to checked in — and
    `already_checked_in` is what the call found in place and left alone.

    Nothing in here is "refused": a selection holding a registration that
    cannot be checked in never reaches this model, because the batch is
    all-or-nothing and answers a conflict instead.
    """

    checked_in: list[Registration] = []
    already_checked_in: list[Registration] = []
