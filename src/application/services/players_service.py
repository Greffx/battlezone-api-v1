"""
@module: player service class
"""

import logging
from typing import Optional

from application.domain.models.ranking_entry import PlayerStanding, RankingEntry
from application.domain.models.user import User
from infrastructure.repositories.players_repository import PlayersRepository
from utils.exceptions.common_exceptions import NotFoundException

logger = logging.getLogger(__name__)

# How many places the ranking answers with. A leaderboard is read from the
# top: nobody scrolls to the four hundredth place, and paging a table that
# changes only when a tournament is closed would cost more than it returns.
RANKING_SIZE = 100


class PlayersService:
    """Player service class"""

    def __init__(self, repo: Optional[PlayersRepository] = None):
        self._repo = repo or PlayersRepository()

    def list_ranking(self) -> list[RankingEntry]:
        """List the players who scored, best first

        Open to anyone: the ranking is part of what the platform shows a
        visitor deciding whether to play here.

        Returns:
            list[RankingEntry]: top of the ranking, empty while nobody scored
        """
        return self._repo.list_ranking(limit=RANKING_SIZE)

    def get_standing(self, user: User) -> PlayerStanding:
        """Read the standing of the logged-in player

        Args:
            user (User): logged-in user
        Returns:
            PlayerStanding: score, record and position
        Raises:
            NotFoundException: the account has no player profile, which is
                the case for an organizer and for anyone who never signed up
        """
        player = self._repo.get_by_user_id(user_id=user.id)

        if not player:
            raise NotFoundException("Player profile not found.")

        return PlayerStanding(
            player_id=player.id,
            name=player.name,
            score=player.score,
            wins=player.wins,
            # None while the player has not scored: the ranking only lists
            # who has points, so there is no place to report yet.
            position=self._repo.get_position(player_id=player.id),
        )
