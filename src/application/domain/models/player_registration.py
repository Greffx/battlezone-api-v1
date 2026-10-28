"""
@module: player registration domain
"""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel

from application.domain.enums.card_format import CardFormat
from application.domain.enums.card_game import CardGame
from application.domain.enums.tournament_category import TournamentCategory
from application.domain.enums.tournament_status import TournamentStatus
from application.domain.models.decklist import DecklistSummary
from application.domain.models.registration import Registration
from application.domain.models.tournament import resolve_effective_status

# How many places count as a podium. Three, as on any podium: the profile
# header counts them, and spelling the number into that count would hide a
# product rule inside a loop.
PODIUM_PLACES = 3


class TournamentSummary(BaseModel):
    """The little a registration row shows about the tournament behind it.

    It is not a Tournament on purpose: a player reading their own list needs a
    title, a date and where to go, and loading the whole tournament would drag
    the company, the address and the seat counts into every row.
    """

    id: int
    name: str
    game: CardGame
    card_format: CardFormat
    category: TournamentCategory
    entry_fee: int = 0
    # Whether the list is asked, so the row can tell when the decklist
    # deadline closes the sign-ups and the payment of this tournament.
    requires_decklist: bool = False
    starts_at: datetime
    ends_at: datetime
    # These two are carried to answer `effective_status`, not to be printed:
    # `status` is the decision somebody made, and the deadline is what tells
    # an open tournament from one that simply stopped taking sign-ups.
    registration_closes_at: datetime
    status: TournamentStatus
    store_name: str
    store_city: str
    # The UF of the store that hosted it, the same field the ranking filters
    # by. The public profile prints it so a visitor can see where somebody
    # plays; the player's own list has no use for it and leaves it out.
    store_state: str

    def effective_status(self, now: Optional[datetime] = None) -> TournamentStatus:
        """Status this tournament really is in right now.

        The same rule the rest of the API publishes, shared with Tournament so
        the two can never disagree. A player reading their own list has to see
        `closed` for the tournament whose sign-ups are over, and the column
        alone would still say `open` for it.

        `in_progress` and `finished` reach this list straight from the column
        now: the first because the organizer started the tournament, the
        second because they closed it and the points were paid.

        Args:
            now (Optional[datetime]): reference time, defaults to the clock
        Returns:
            TournamentStatus: status as of now
        """
        return resolve_effective_status(
            status=self.status,
            registration_closes_at=self.registration_closes_at,
            now=now,
        )


class PlayedResult(BaseModel):
    """What one played tournament was worth to a player, and when.

    The three columns the header counters and the points curve of a profile
    are built from, read without the tournament summary and without the cap
    the printed history has: a running total that began halfway through a
    career would be wrong, not merely short.

    It is not a `Registration`: there is no status and no player here, because
    the read that answers it has already decided both — these are the
    registrations the player really played, in finished tournaments.

    `placement` is None for somebody who took part without placing, which is
    most of a field, and `points_awarded` is 0 for them.
    """

    starts_at: datetime
    placement: Optional[int] = None
    points_awarded: int = 0

    def is_podium(self) -> bool:
        """Whether this result was a top-three finish.

        The rule lives on the model and not in the service that counts, so
        "podium" means one thing on every screen that ever asks.

        Returns:
            bool: True for first, second or third place
        """
        return self.placement is not None and 1 <= self.placement <= PODIUM_PLACES


class PlayerRegistration(BaseModel):
    """A registration of a player together with the tournament it is for.

    Registration keeps only the tournament id, because it is always read
    inside one tournament. The list of a player is read the other way round,
    so each registration travels paired with the tournament it points at.
    """

    registration: Registration
    tournament: TournamentSummary
    # The list saved for this registration, None when there is none. Only the
    # player's own list reads it; the public history never does.
    decklist: Optional[DecklistSummary] = None
