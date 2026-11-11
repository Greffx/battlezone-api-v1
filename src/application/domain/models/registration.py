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

# How long the seat that opened is reserved for the first of the waitlist, who
# accepts it or, in a paid tournament, pays for it inside this time.
OFFER_DURATION = timedelta(minutes=30)

# How long a fresh sign-up of a paid tournament has to pay. It is not an offer of
# the waitlist, so it does not follow OFFER_DURATION.
PAYMENT_DURATION = timedelta(minutes=20)

# How long the job waits, after the deadline of a registration with a checkout open, before it
# cancels it. The gateway indexes a payment a little after it is made, so a payment created at
# the last second is not found by the first search that follows the deadline. Only a
# registration with a `payment_reference` has this slack; one without it ends at `held_until`.
PAYMENT_GRACE = timedelta(minutes=5)

# The states of a payment that is not resolved yet: a Pix waiting to be paid, a card in analysis.
PAYMENT_PENDING = ("pending", "in_process")

# How long before the start a decklist is due. Until then a registration that
# still owes one keeps its seat; after it, the seat counts as free.
DECKLIST_LEAD = timedelta(minutes=10)

# The statuses whose seat lasts until `held_until`: the offer of a seat to the
# first of the waitlist (`held`), and a fresh sign-up waiting for its payment.
DEADLINE_STATUSES = (RegistrationStatus.HELD, RegistrationStatus.AWAITING_PAYMENT)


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
    # When the seat was offered to this player, the moment `held` began.
    waitlist_notified_at: Optional[datetime] = None
    waitlist_email_id: Optional[str] = None
    # When the player accepted the rules of the waitlist, written by the sign-up
    # that lands in the queue; None for whoever took a seat directly.
    waitlist_rules_accepted_at: Optional[datetime] = None
    # Our reference of the last checkout, sent to the gateway as
    # external_reference; the approved payment that paid the seat; and how
    # its refund went, when there was one.
    payment_reference: Optional[str] = None
    payment_id: Optional[str] = None
    refund_status: Optional[RefundStatus] = None
    # Why the back refunded the payment (see RefundReason), None when it did not.
    refund_reason: Optional[str] = None
    # The last state of the payment of this registration that the webhook reported (any
    # payment, approved or not), with its id, when it was created and, for a Pix, when it
    # expires. Requests never ask the gateway, so this is all they know.
    last_payment_status: Optional[str] = None
    last_payment_id: Optional[str] = None
    last_payment_at: Optional[datetime] = None
    last_payment_expires_at: Optional[datetime] = None
    # When the decklist of this registration was sent, None while it was not.
    # Only the reads that join the decklist fill it; the rest leave it None.
    decklist_submitted_at: Optional[datetime] = None
    # What a paid seat of the tournament costs the player, entry fee plus service fee, in
    # cents: the amount that goes back when the seat is given back. Not stored: the organizer
    # reads fill it from the fee of the tournament, the rest leave it None.
    total_due: Optional[int] = None
    # Place in the queue, 1 for the next to be offered a seat. Only the reads
    # that go through REGISTRATION_WITH_PLAYER fill it, and only for a
    # waitlisted registration; None for everybody else.
    waitlist_position: Optional[int] = None

    def occupies_seat(
        self, now: Optional[datetime] = None, *, starts_at: datetime
    ) -> bool:
        """Whether this registration is taking one of the seats of the tournament.

        A seat is taken by whoever is confirmed, already checked in, holding
        it or paying for it inside the deadline, or owing a decklist that is
        not due yet. An expired deadline takes nothing here, but that is not
        always a free seat: a registration past its deadline with a checkout
        open (`payment_reference`) keeps the seat until the job asks the gateway,
        and the sign-up and the offer count it apart (see
        RegistrationsService._status_for_new_registration).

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

    def payment_in_progress(self, now: Optional[datetime] = None) -> bool:
        """Whether a payment of this registration is on its way and has not resolved yet.

        The last state the webhook reported is `pending` (a Pix waiting to be paid) or
        `in_process` (a card under analysis), the Pix has not expired, and the registration is
        still waiting for it. While it is true there is nothing to pay again.

        Args:
            now (Optional[datetime]): reference time, defaults to the clock
        Returns:
            bool: True while a payment is in progress
        """
        if self.status not in DEADLINE_STATUSES or self.last_payment_status not in PAYMENT_PENDING:
            return False

        expires = self.last_payment_expires_at

        return expires is None or expires > (now or datetime_utils.now())

    def lost_to_deadline(self) -> bool:
        """Whether the job cancelled this registration because its deadline passed.

        Only that cancellation keeps `held_until` (a refusal, the player leaving, the
        organizer's removal and the start or cancellation of the tournament all clear it), so
        the deadline that was missed is still there to compare a late payment against.

        Returns:
            bool: True for a cancelled registration that still carries its deadline
        """
        return self.status == RegistrationStatus.CANCELLED and self.held_until is not None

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
