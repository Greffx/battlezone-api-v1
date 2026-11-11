"""
@module: registration response schemas
"""

from datetime import datetime
from typing import Optional

from api.schemas.common_schemas import ApiModel
from api.schemas.tournament_response_schemas import TournamentPublicResponse


class RegistrationBaseResponse(ApiModel):
    """What every read of the player's own registration carries."""

    id: int
    tournament_id: int
    player_id: int
    status: str
    registered_at: Optional[datetime] = None
    held_until: Optional[datetime] = None
    # A payment of this registration is on its way (a Pix waiting, a card in analysis): the
    # "Pagar" button stays off until it resolves. Never read from the gateway on a request.
    payment_in_progress: bool = False
    # Whether the payment of the seat went back (`refunded`), failed to and waits for a hand
    # (`failed`), or was never refunded (null): the screen promises no refund on `failed`.
    refund_status: Optional[str] = None
    # Why the back refunded it (a RefundReason, e.g. `late_payment`), or null: the player's own
    # reads only, so the screen can say a late payment came back. The organizer list has none.
    refund_reason: Optional[str] = None


class RegistrationResponse(RegistrationBaseResponse):
    """Registration as the player sees their own, in one tournament."""

    # Place in the queue, 1 for the next to be offered the seat. Null unless
    # the status is `waitlisted`. The list of all registrations does not carry
    # it: the list is a history, and the place is read in the tournament.
    waitlist_position: Optional[int] = None


class TournamentRegistrationResponse(ApiModel):
    """Registration as the organizer reads it, with the player behind it."""

    # When the player sent the decklist; null while it was not sent.
    decklist_submitted_at: Optional[datetime] = None

    id: int
    player_id: int
    player_name: Optional[str] = None
    player_email: Optional[str] = None
    player_phone: Optional[str] = None
    # Where this player stands in the public ranking, and what they have
    # scored. The organizer screen prints them in one column — "#41 geral" —
    # so the list says who is turning up before a single match is typed in.
    #
    # The position is the ranking's own number, read through the ranking
    # fragment by the same query that lists the registrations: the table, the
    # player's profile and this screen can never disagree about a place.
    #
    # Null for everybody who has never scored, which is what the ranking says
    # about them and what the screen prints as "sem ranking". They are listed
    # all the same: this is the field of a tournament, not a ranking.
    #
    # It is filled by the listing, which is the read that joins the ranking.
    # The check-in endpoint answers the same shape and leaves it null, because
    # its read is one registration by id and the ranking is not part of it.
    player_position: Optional[int] = None
    # The points total the player carries around, the same number their own
    # screen and the player search print, and zero for a newcomer. It comes
    # off the player row and is already in every read of a registration.
    player_score: int = 0
    status: str
    # Where this player finished, 1 to 5, once the tournament was closed.
    # Null for everybody who did not score, and for every registration of a
    # tournament that has not been closed yet.
    placement: Optional[int] = None
    registered_at: Optional[datetime] = None
    held_until: Optional[datetime] = None
    # What goes back to the player when the organizer removes a paid seat: the whole payment,
    # entry fee plus service fee, in cents (the same `total_due` of the tournament). Filled by
    # the listing and by the answer of the status change; null in the batch check-in. Whether
    # the seat was paid is the status, as the screen reads it.
    total_due: Optional[int] = None
    # `refunded`, `failed` or null, as in the player's own reads: a failed refund is not
    # asked again, so the screen does not promise the money back.
    refund_status: Optional[str] = None


class RegistrationBatchCheckInResponse(ApiModel):
    """What one batch check-in did, as the organizer screen reads it back.

    Two lists, because the screen has to redraw the rows this call moved and
    say nothing about the rows that were already checked in. `checkedIn`
    carries the whole registration, so the list refreshes from the answer
    instead of asking for it again; `alreadyCheckedIn` carries only the ids,
    because nothing about those rows changed.

    A selection holding a registration that cannot be checked in gets no
    answer of this shape at all: the batch is all-or-nothing and refuses with
    a 409 naming the rows in its way.
    """

    checked_in: list[TournamentRegistrationResponse] = []
    already_checked_in: list[int] = []


class RegistrationTournamentResponse(ApiModel):
    """The tournament of a registration, as a row of "my registrations" shows it."""

    id: int
    name: str
    game: str
    card_format: str
    category: str
    entry_fee: int
    # Platform share on top of the entry fee, in cents, and the sum the player
    # pays. Computed on every read, never stored: see service_fee.
    service_fee: int
    total_due: int
    requires_decklist: bool
    starts_at: datetime
    ends_at: datetime
    # Derived from the clock, like the status of every other tournament the
    # API publishes: see TournamentSummary.effective_status. The screen reads
    # it to know whether to print a result or "aguardando", and the stored
    # column would answer `open` for a tournament being played right now.
    status: str
    store_name: str
    store_city: str


class RegistrationDecklistResponse(ApiModel):
    """Where the player left the decklist: how many cards, saved and sent when."""

    card_count: int
    updated_at: Optional[datetime] = None
    submitted_at: Optional[datetime] = None


class PlayerRegistrationResponse(RegistrationBaseResponse):
    """One registration of the logged-in player, with the tournament behind it."""

    # What this registration earned, which is the whole point of keeping a
    # cancelled or unplaced row in the list: the player opens the screen to
    # read what they did in each tournament.
    #
    # Null placement with zero in both amounts is the honest answer for a
    # tournament that has not been closed yet, and for a cancelled
    # registration. A placement next to two zeroes is also real: a turnout
    # below the floor of the category pays neither points nor coins.
    placement: Optional[int] = None
    # The gain of this one tournament, never the balance of the player: the
    # accumulated coins stay out of every public and shared payload.
    points_awarded: int = 0
    coins_awarded: int = 0
    tournament: RegistrationTournamentResponse
    # Null when no list was ever saved for this registration.
    decklist: Optional[RegistrationDecklistResponse] = None


class PlayerRegistrationListResponse(ApiModel):
    """Every registration of the logged-in player, latest first."""

    items: list[PlayerRegistrationResponse]


class RegistrationCheckoutResponse(ApiModel):
    """Mercado Pago checkout the player is sent to, to pay for the seat."""

    checkout_url: str


class TournamentViewResponse(TournamentPublicResponse):
    """The public tournament, plus the status it is in: the read-only view
    serves tournaments the public detail hides."""

    status: str


class MyTournamentRegistrationResponse(ApiModel):
    """The registration of the logged-in player inside the read-only view.

    `refund_status` tells whether the payment of the seat went back
    (`refunded`), failed to and waits for a hand (`failed`), or was never
    refunded (null). `held_until` is the deadline of a held or awaiting-payment
    registration, and `payment_in_progress` that a payment of it has not
    resolved yet, as in the list. Nothing else of the payment leaves the back.
    """

    status: str
    placement: Optional[int] = None
    points_awarded: int = 0
    coins_awarded: int = 0
    refund_status: Optional[str] = None
    held_until: Optional[datetime] = None
    payment_in_progress: bool = False


class StandingResponse(ApiModel):
    """One line of the final standings. Public name and result, nothing else.
    The name is null when the player has none, as in the ranking."""

    placement: int
    player_id: int
    name: Optional[str] = None
    points_awarded: int


class MyTournamentResponse(ApiModel):
    """A tournament the logged-in player signed up for, read-only.

    `standings` holds the final table once the tournament finished and is
    empty before that.
    """

    tournament: TournamentViewResponse
    registration: MyTournamentRegistrationResponse
    standings: list[StandingResponse] = []
