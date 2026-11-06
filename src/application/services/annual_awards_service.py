"""
@module: annual awards service class
"""

import logging
from datetime import date, timedelta
from typing import Optional

from pydantic import BaseModel

from application.domain.models.achievement_rule import UnlockedItem
from application.domain.models.ranking_entry import RankingEntry
from application.services.achievements_service import AchievementsService
from infrastructure.repositories.achievement_rules_repository import AchievementRulesRepository
from utils.datetime_utils import now
from utils.exceptions.common_exceptions import ConflictException

logger = logging.getLogger(__name__)

# The top of the Brazil ranking who win the Champion set, and the last days of the year
# in which the set may be handed out (18/12 to 31/12).
WINNERS = 3
WINDOW_DAYS = 14
AWARD_WINDOW_CLOSED_REASON = "award_window_closed"


class AnnualAwardRun(BaseModel):
    """What one run of the yearly award did: who won, what was written, who was told."""

    year: int
    dry_run: bool
    winners: list[RankingEntry]
    granted: list[UnlockedItem]
    notified: list[int]


class AnnualAwardsService:
    """Annual awards service class

    The Champion set (background, border, frame and title) goes to the top 3 of the
    Brazil ranking of the year, with the year kept in the possession. It is handed out
    by hand, only in the last two weeks of the year it is for.
    """

    def __init__(
        self,
        repo: Optional[AchievementRulesRepository] = None,
        *,
        achievements_service: Optional[AchievementsService] = None,
    ):
        self._repo = repo or AchievementRulesRepository()
        self._achievements_service = achievements_service or AchievementsService(self._repo)

    @staticmethod
    def window(year: int) -> tuple[date, date]:
        """The days of a year in which its award may be handed out.

        Args:
            year (int): year of the award
        Returns:
            tuple[date, date]: first and last day, both included
        """
        last = date(year, 12, 31)

        return last - timedelta(days=WINDOW_DAYS - 1), last

    def run(self, year: int, *, dry_run: bool = False) -> AnnualAwardRun:
        """Hand the Champion set of a year to its top 3

        Running twice gives nothing new and tells nobody again; a dry run writes
        and tells nothing, answers what a real one would do, and works on any day.

        Args:
            year (int): year of the award
            dry_run (bool): only report
        Returns:
            AnnualAwardRun: the winners, the possessions written and the users told
        Raises:
            ConflictException: not a dry run, and today, in America/Sao_Paulo, is not in the
                last 14 days of `year`; nothing was written
        """
        first, last = self.window(year)
        today = now().date()

        # The window is for writing: a dry run writes nothing, so it may be tried any day.
        if not dry_run and not first <= today <= last:
            raise ConflictException(
                f"The award of {year} is handed out from {first:%d/%m/%Y} to {last:%d/%m/%Y}.",
                reason=AWARD_WINDOW_CLOSED_REASON,
                details={"from": first.isoformat(), "to": last.isoformat()},
            )

        winners = self._repo.list_top_of_year(year, WINNERS)
        granted = []

        if winners:
            granted = self._repo.grant_annual_award(
                [winner.player_id for winner in winners], year, dry_run=dry_run
            )

        # One bell per winner, and only for who received something now.
        first_items: dict[int, UnlockedItem] = {}
        for item in granted:
            first_items.setdefault(item.player_id, item)

        notified = []

        if not dry_run:
            for item in first_items.values():
                self._achievements_service.tell_awarded(item, year)
                notified.append(item.player_id)

        logger.info(
            "Annual award %s (dry run: %s): %s winner(s), %s item(s), %s notified.",
            year, dry_run, len(winners), len(granted), len(notified),
        )

        return AnnualAwardRun(
            year=year, dry_run=dry_run, winners=winners, granted=granted, notified=notified
        )
