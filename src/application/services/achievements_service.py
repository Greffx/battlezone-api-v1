"""
@module: achievements service class
"""

import logging
from typing import Optional

from application.domain.enums.notification_type import NotificationType
from application.domain.models.achievement_rule import (
    AchievementProgress,
    ItemUnlock,
    UnlockedItem,
)
from application.domain.models.user import User
from application.services.notifications_service import NotificationsService
from application.services.organizers_service import OrganizersService
from infrastructure.repositories.achievement_rules_repository import AchievementRulesRepository
from infrastructure.repositories.players_repository import PlayersRepository
from utils.exceptions.common_exceptions import NotFoundException

logger = logging.getLogger(__name__)

# Where the bell takes the player from a new item and from the yearly award.
UNLOCKED_LINK = "/perfil/conquistas"
AWARDED_LINK = "/perfil/editar"


class AchievementsService:
    """Achievements service class

    The items a player wins by playing: counted over the finished tournaments they
    played, handed out when a tournament closes and, for the past, by a job. What
    was handed out is never taken back.
    """

    def __init__(
        self,
        repo: Optional[AchievementRulesRepository] = None,
        *,
        players_repo: Optional[PlayersRepository] = None,
        notifications_service: Optional[NotificationsService] = None,
        organizers_service: Optional[OrganizersService] = None,
    ):
        self._repo = repo or AchievementRulesRepository()
        self._players_repo = players_repo or PlayersRepository()
        self._notifications_service = notifications_service or NotificationsService()
        self._organizers_service = organizers_service or OrganizersService()

    def grant_for_players(self, player_ids: list[int]) -> list[UnlockedItem]:
        """Count the players and give them what they earned, telling each one of every new item

        Meant for the end of a tournament. A player whose notice fails keeps the
        item: the possession is written first and the bell is only the news of it.

        Args:
            player_ids (list[int]): the players who played the tournament
        Returns:
            list[UnlockedItem]: the items given now
        Raises:
            RepositoryException: the count or the write failed
        """
        if not player_ids:
            return []

        unlocked = self._repo.grant(player_ids)
        logger.info("Gave %s item(s) for %s player(s).", len(unlocked), len(player_ids))

        for item in unlocked:
            self._tell(
                item,
                NotificationType.COSMETIC_UNLOCKED,
                title=f"Você desbloqueou {item.name}!",
                body="Veja a conquista e equipe o item no seu perfil.",
                link=UNLOCKED_LINK,
            )

        return unlocked

    def grant_everyone(self) -> list[UnlockedItem]:
        """Count every player and give what they earned, with no notice

        The job of the past: telling everybody at once about old results would be a
        flood of bells. Running it again gives nothing.

        Returns:
            list[UnlockedItem]: the items given now
        Raises:
            RepositoryException: the count or the write failed
        """
        return self._repo.grant(None)

    def list_my_achievements(self, user: User) -> list[AchievementProgress]:
        """Every achievement item with the progress of the logged-in user

        Args:
            user (User): logged-in user; with no player row yet, everything is at zero
        Returns:
            list[AchievementProgress]: in the order of the shop
        Raises:
            NotFoundException: the account is an organizer
        """
        if self._organizers_service.get_profile(user=user):
            raise NotFoundException("Player profile not found.")

        player = self._players_repo.get_by_user_id(user_id=user.id)

        return self._repo.list_progress(player.id if player else None)

    def unlocks(self, player_id: Optional[int]) -> dict[int, ItemUnlock]:
        """The progress of a player by item, for the shop to show next to the item

        Args:
            player_id (Optional[int]): player; None for somebody with no player row
        Returns:
            dict[int, ItemUnlock]: by item id; the items with no rule are not in it
        """
        return {
            progress.item_id: progress.unlock() for progress in self._repo.list_progress(player_id)
        }

    def tell_awarded(self, item: UnlockedItem, year: int) -> None:
        """Tell a winner of the yearly award, once per run

        Args:
            item (UnlockedItem): one of the items just given to the winner
            year (int): year of the award
        """
        self._tell(
            item,
            NotificationType.COSMETIC_AWARDED,
            title=f"Você ficou no top 3 do Brasil em {year} e ganhou o conjunto Campeão!",
            body="Os itens já estão na sua personalização.",
            link=AWARDED_LINK,
        )

    def _tell(
        self, item: UnlockedItem, notification_type: NotificationType, **message: str
    ) -> None:
        """Put one notice in the bell, logging and going on when it cannot.

        Args:
            item (UnlockedItem): what was given
            notification_type (NotificationType): the kind of news
            **message: title, body and link of the notice
        """
        if item.user_id is None:
            return

        try:
            self._notifications_service.notify(
                user_id=item.user_id, notification_type=notification_type, **message
            )
        except Exception as exc:  # pylint: disable=broad-exception-caught
            logger.error("Could not notify user %s of %s: %s", item.user_id, item.slug, exc)
