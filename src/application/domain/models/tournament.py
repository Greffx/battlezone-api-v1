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
from application.domain.models.ranking_points import (
    RankingPoints,
    min_players_to_score,
    ranking_table,
)
from application.domain.models.tournament_prize import TournamentPrize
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
    # What the top five take home, one entry per rewarded placement, ordered
    # by placement. A placement with no prize has no entry, so an empty list
    # means the tournament hands out nothing. The public listing does not load
    # the prizes, to keep that query cheap, and arrives here empty as well.
    prizes: list[TournamentPrize] = []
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
    # Quantos esperam na fila. Diz a posicao de quem entrar agora.
    waitlisted_count: int = 0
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

    def ranking_points(self) -> list[RankingPoints]:
        """What each placement of this tournament is worth in the ranking.

        Derived from the category, never stored: it is what a player is told
        before signing up, and what the organizer pays out when the standings
        are typed in.

        Returns:
            list[RankingPoints]: one entry per rewarded placement, first first
        """
        return ranking_table(self.category)

    def min_players_to_score(self) -> int:
        """How many players this tournament needs before it pays points.

        Also derived from the category. A player deciding whether to sign up
        reads the points next to the prizes; without this number the table
        would promise points a six-person regional will not pay.

        Returns:
            int: minimum turnout, zero when the category has no floor
        """
        return min_players_to_score(self.category)

    def can_be_finished(self, now: Optional[datetime] = None) -> bool:
        """Whether the organizer can still type the standings of this tournament.

        The clock opens the door and the column closes it. A tournament that
        has started, or whose end date has passed, is one that was played, so
        the standings make sense; a draft or an open tournament has no
        standings to type. Once the status column says finished or cancelled
        the answer is no: the points were already paid, or the tournament
        never happened.

        Args:
            now (Optional[datetime]): reference time, defaults to the clock
        Returns:
            bool: True while the standings can be typed in
        """
        if self.status in (TournamentStatus.FINISHED, TournamentStatus.CANCELLED):
            return False

        return self.effective_status(now) in (
            TournamentStatus.IN_PROGRESS,
            TournamentStatus.FINISHED,
        )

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
