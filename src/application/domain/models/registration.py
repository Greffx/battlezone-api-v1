"""
@module: registration domain
"""

from datetime import datetime, timedelta
from typing import Optional

from pydantic import BaseModel

from application.domain.enums.refund_status import RefundStatus
from application.domain.enums.registration_status import RegistrationStatus
from application.domain.models.player import Player
from utils import datetime_utils

# How long a player keeps a seat claimed from the waitlist. It is the time to
# finish the registration: today only confirming it, tomorrow paying for it.
HOLD_DURATION = timedelta(minutes=15)

# How long before the start a decklist is due. Until then a registration that
# still owes one keeps its seat; after it, the seat counts as free.
DECKLIST_LEAD = timedelta(minutes=10)

# The statuses whose seat lasts until `held_until`: a hold claimed from the
# waitlist, and a fresh sign-up waiting for its payment.
DEADLINE_STATUSES = (RegistrationStatus.HELD, RegistrationStatus.AWAITING_PAYMENT)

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
    # Our reference of the last checkout, sent to the gateway as
    # external_reference; the approved payment that paid the seat; and how
    # its refund went, when there was one.
    payment_reference: Optional[str] = None
    payment_id: Optional[str] = None
    refund_status: Optional[RefundStatus] = None
    # When the decklist of this registration was sent, None while it was not.
    # Only the reads that join the decklist fill it; the rest leave it None.
    decklist_submitted_at: Optional[datetime] = None

    def occupies_seat(
        self, now: Optional[datetime] = None, *, starts_at: datetime
    ) -> bool:
        """Whether this registration is taking one of the seats of the tournament.

        A seat is taken by whoever is confirmed, already checked in, holding
        it or paying for it inside the deadline, or owing a decklist that is
        not due yet. An expired deadline takes nothing: the player ran out of
        time and the seat is free again.

        The same rule is written in SQL in shared_fragments.occupies_seat,
        because counting the seats of a tournament cannot load every row to
        ask here.

        Args:
            now (Optional[datetime]): reference time, defaults to the clock
            starts_at (datetime): start of the tournament, which sets when
                the decklist is due
        Returns:
            bool: True when the registration holds a seat
        """
        reference = now or datetime_utils.now()

        if self.status == RegistrationStatus.REQUIRES_DECKLIST:
            return starts_at - DECKLIST_LEAD > reference

        return self.is_active() or self.has_valid_hold(reference)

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
        """Whether the player is holding a seat and still has time to pay for it.

        Args:
            now (Optional[datetime]): reference time, defaults to the clock
        Returns:
            bool: True while the hold, or the payment deadline, stands
        """
        if self.status not in DEADLINE_STATUSES or self.held_until is None:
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
