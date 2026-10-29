"""
@module: tournament domain
"""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel

from application.domain.enums.card_format import CardFormat
from application.domain.enums.card_game import CardGame
from application.domain.enums.tournament_category import TournamentCategory
from application.domain.enums.tournament_status import TournamentStatus
from application.domain.enums.tournament_structure import TournamentStructure
from application.domain.models.company import Company
from application.domain.models.registration import DECKLIST_LEAD
from application.domain.models.ranking_points import (
    RankingPoints,
    min_players_to_score,
)
from application.domain.models.tournament_coins import award_table, participation_coins
from application.domain.models.tournament_prize import TournamentPrize
from utils import datetime_utils


def resolve_effective_status(
    *,
    status: TournamentStatus,
    registration_closes_at: datetime,
    now: Optional[datetime] = None,
) -> TournamentStatus:
    """Status a tournament with these dates really is in right now.

    It lives outside Tournament because the "my registrations" list carries a
    TournamentSummary instead of the whole tournament, and a second copy of
    this rule there would be free to drift: a tournament being played would
    read `open` on one screen and something else on the other.

    The clock derives exactly one status, and only out of `open`: `closed`,
    meaning sign-ups stopped. Everything past that point is a decision
    somebody made and is read straight off the column.

    `in_progress` used to be derived from `starts_at`, and is not any more: it
    is the organizer pressing "start", which is refused until every player
    checked in. Deriving it as well would give the same fact two owners — the
    hour of the day would say a tournament is being played while the start was
    refused for want of a check-in, and the screen and the API would disagree
    about the very thing the new rule exists to control.

    `finished` is not derived either, for the same reason and a sharper one:
    it is the receipt of the ranking points and the coins having been paid.
    A tournament whose `ends_at` went by with nobody closing it owes its
    players their points, and saying "finished" about it would hide that from
    the one screen that can still fix it. Such a tournament stays `closed`,
    which is honest — nobody started it and nobody closed it — and the way
    out of it is the start route: a tournament nobody started has no standings
    to type, so `can_be_finished` says no to it, and starting it is what makes
    the afternoon a fact. `finished` now means one thing only: the standings
    are in.

    `starts_at` and `ends_at` used to travel in here and no longer do: the
    only date left in the rule is the sign-up deadline. They are still carried
    by everything that calls it, now to answer `can_be_finished` and the
    requirements of the start, which is where the clock still has a say.

    Args:
        status (TournamentStatus): status as stored in the column
        registration_closes_at (datetime): when sign-ups stop
        now (Optional[datetime]): reference time, defaults to the clock
    Returns:
        TournamentStatus: status as of now
    """
    now = now or datetime_utils.now()

    # Anything but "published" was decided by a person and stands: a draft was
    # never opened, a tournament under way was started by hand, and cancelling
    # or closing is deliberate too.
    if status != TournamentStatus.OPEN:
        return status

    if now > registration_closes_at:
        return TournamentStatus.CLOSED

    return TournamentStatus.OPEN


class Tournament(BaseModel):
    """Tournament hosted by a company. The owner and the address come from the company."""

    id: Optional[int] = None
    company: Company
    name: str
    description: Optional[str] = None
    game: CardGame
    category: TournamentCategory
    structure: TournamentStructure
    # The format of cards the decklist is checked against: see deck_rules.CARD_FORMATS.
    card_format: CardFormat
    rounds: Optional[int] = None
    top_cut: Optional[int] = None
    max_players: int
    entry_fee: int = 0
    # How much of the entry fee comes back to the player as credit at the
    # store, in cents. The tournament only advertises it; the movement is
    # written when the tournament is closed, in the same transaction that
    # pays the points and the coins.
    cashback: int = 0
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
    # Whether any registration of the tournament sent its decklist, counted by
    # the read query. A snapshot like occupied_seats: the edit that depends on
    # it asks again under the lock of the tournament.
    decklist_sent: bool = False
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
        organizer publishes it, it only reads `in_progress` because somebody
        started it, and it can be cancelled or closed. The clock adds the one
        status nobody presses a button for — `closed`, sign-ups over — out of
        a date the tournament already carries, so that answer is never stale
        and no scheduled job has to keep it in sync.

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

    def card_format_locked(self) -> bool:
        """Whether the card format can no longer change: the tournament left
        the draft and a decklist was already sent against it.

        Returns:
            bool: True when a change of format is refused
        """
        return self.status != TournamentStatus.DRAFT and self.decklist_sent

    def ranking_points(self) -> list[RankingPoints]:
        """What each placement of this tournament is worth, points and coins.

        Derived from the category, never stored: it is what a player is told
        before signing up, and what the organizer pays out when the standings
        are typed in.

        Only the places the ranking rewards have a row, so the table alone
        says nothing to a player who finishes sixth. `participation_coins` is
        what it owes them.

        Returns:
            list[RankingPoints]: one entry per rewarded placement, first first
        """
        return award_table(self.category)

    def participation_coins(self) -> int:
        """Coins everybody who played this tournament earns, placement or not.

        Read next to the award table, never instead of it: without this number
        the table reads as "nothing" to anyone outside the top five, when in
        truth participation is the larger half of what most players take home.

        Also derived from the category, and also subject to the turnout floor
        of `min_players_to_score`: below it the tournament pays no coins at
        all, the same single rule that withholds the points.

        Returns:
            int: coins credited for having played, before any placement bonus
        """
        return participation_coins(self.category)

    def min_players_to_score(self) -> int:
        """How many players this tournament needs before it pays points.

        Also derived from the category. A player deciding whether to sign up
        reads the points next to the prizes; without this number the table
        would promise points a six-person regional will not pay.

        Returns:
            int: minimum turnout, zero when the category has no floor
        """
        return min_players_to_score(self.category)

    def can_be_finished(self) -> bool:
        """Whether the organizer can still type the standings of this tournament.

        A tournament somebody started is one being played, so its standings
        are the next thing to type, whatever the clock says. The column is
        also what closes the door: finished or cancelled and the answer is no,
        because the points were already paid or the tournament never happened.
        A draft has no standings either way.

        The clock does not open this door. A tournament nobody started has no
        standings to record, however long ago its start time went by: the hour
        on the calendar is a plan, and plans are missed. What says an
        afternoon happened is the organizer saying so, and that is what
        starting is for.

        The store that ran the afternoon without touching the app is not
        stranded by this: starting is available to it at any time, and the
        batch check-in exists exactly so a field that already played can be
        marked present in one go. It costs the organizer one more click and
        buys a status that never claims a tournament ran when none did.

        Returns:
            bool: True while the standings can be typed in
        """
        return self.status == TournamentStatus.IN_PROGRESS

    def can_be_cancelled(self) -> bool:
        """Whether the organizer can still call this tournament off.

        The mirror image of `can_be_finished`, and for the same reason.
        Cancelling refunds everybody and closes the door, so it only means
        something while the tournament has not happened: once it is under way
        the players are in the store, and what is left is to record the
        standings, not to undo the afternoon.

        The boundary is the start, and the start is an act of the organizer,
        not an hour on the calendar. Draft and open both cancel, whatever the
        clock says: an afternoon that was scheduled and never began is exactly
        what calling off is for, and a store that found out at six that nobody
        was coming should not be told the tournament is now too real to undo.

        That keeps this the mirror image of `can_be_finished`: both read the
        stored status alone, so a tournament is either still callable off or
        already recordable, never both and never neither. Before the start,
        only this one answers yes; after it, only that one does.

        Returns:
            bool: True while the tournament can still be called off
        """
        return self.status in (TournamentStatus.DRAFT, TournamentStatus.OPEN)

    def is_editable(self) -> bool:
        """Whether the organizer can still change the tournament.

        This reads the stored status on purpose: a tournament already running
        can still have its description fixed, and only closing or cancelling
        it by hand takes that away. `in_progress` is in the list for that very
        reason — it is what a running tournament reads now, and leaving it out
        would take away an edit the organizer had before the start existed.
        """
        return self.status in (
            TournamentStatus.DRAFT,
            TournamentStatus.OPEN,
            TournamentStatus.IN_PROGRESS,
        )

    def decklist_closed(self, now: Optional[datetime] = None) -> bool:
        """Whether a tournament that asks for a decklist is past its deadline.

        From DECKLIST_LEAD before the start, a list owed no longer holds a
        seat. Selling that seat again, or taking a payment for one, would put
        somebody in with no time left to send the list.

        Args:
            now (Optional[datetime]): reference time, defaults to the clock
        Returns:
            bool: True when the list is required and its deadline has come
        """
        if not self.requires_decklist:
            return False

        return (now or datetime_utils.now()) >= self.starts_at - DECKLIST_LEAD

    def accepts_registrations(self, now: Optional[datetime] = None) -> bool:
        """Whether players can see the tournament and sign up for it.

        Args:
            now (Optional[datetime]): reference time, defaults to the clock
        Returns:
            bool: True while the tournament is open and the store is active
        """
        return self.effective_status(now) == TournamentStatus.OPEN and self.company.active
