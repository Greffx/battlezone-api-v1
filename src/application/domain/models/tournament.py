"""
@module: tournament domain
"""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel

from application.domain.enums.card_game import CardGame
from application.domain.enums.tournament_category import TournamentCategory
from application.domain.enums.tournament_status import TournamentStatus
from application.domain.enums.tournament_structure import TournamentStructure
from application.domain.models.company import Company
from utils import datetime_utils


class Tournament(BaseModel):
    """Tournament hosted by a company. The owner and the address come from the company."""

    id: Optional[int] = None
    company: Company
    name: str
    description: Optional[str] = None
    game: CardGame
    category: TournamentCategory
    structure: TournamentStructure
    rounds: Optional[int] = None
    top_cut: Optional[int] = None
    max_players: int
    entry_fee: int = 0
    requires_decklist: bool = False
    # Whether players may keep signing up once the seats run out.
    allows_waitlist: bool = False
    starts_at: datetime
    ends_at: datetime
    registration_closes_at: datetime
    status: TournamentStatus = TournamentStatus.DRAFT
    created_at: Optional[datetime] = None
    # Seats actually taken right now, counted by the read query. It is a
    # snapshot, not state the tournament owns, so nothing writes it back.
    occupied_seats: int = 0
    # How far the store is, in kilometres, from the position the player
    # searched with. Like occupied_seats it is measured by the read query and
    # nothing writes it back. None when the search carried no position, and
    # also when the store has no coordinates on file.
    distance_km: Optional[float] = None

    def effective_status(self, now: Optional[datetime] = None) -> TournamentStatus:
        """Status the tournament really is in right now.

        The column holds what a person decided: it is a draft until the
        organizer publishes it, and it can be cancelled. From there the clock
        takes over, using dates the tournament already carries, so the answer
        is never stale and no scheduled job has to keep it in sync.

        Args:
            now (Optional[datetime]): reference time, defaults to the clock
        Returns:
            TournamentStatus: status as of now
        """
        now = now or datetime_utils.now()

        # Anything but "published" was decided by a person and stands: a draft
        # was never opened, and cancelling or closing by hand is deliberate.
        if self.status != TournamentStatus.OPEN:
            return self.status

        if now > self.ends_at:
            return TournamentStatus.FINISHED

        if now >= self.starts_at:
            return TournamentStatus.IN_PROGRESS

        if now > self.registration_closes_at:
            return TournamentStatus.CLOSED

        return TournamentStatus.OPEN

    def is_editable(self) -> bool:
        """Whether the organizer can still change the tournament.

        This reads the stored status on purpose: a tournament already running
        can still have its description fixed, and only closing or cancelling
        it by hand takes that away.
        """
        return self.status in (TournamentStatus.DRAFT, TournamentStatus.OPEN)

    def accepts_registrations(self, now: Optional[datetime] = None) -> bool:
        """Whether players can see the tournament and sign up for it.

        Args:
            now (Optional[datetime]): reference time, defaults to the clock
        Returns:
            bool: True while the tournament is open and the store is active
        """
        return self.effective_status(now) == TournamentStatus.OPEN and self.company.active
