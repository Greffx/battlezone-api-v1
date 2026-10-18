"""
@module: player repositories
"""

import logging
from typing import Optional

from application.domain.models.player import Player
from application.domain.models.user import User
from infrastructure.db.queries.player_queries import (
    CREATE_PLAYER,
    GET_PLAYER_BY_USER,
    PLAYER_EXISTS_BY_USER,
)
from utils.exceptions.common_exceptions import RepositoryException
from utils.sql_db_utils import DbUtils

logger = logging.getLogger(__name__)


class PlayersRepository:
    """Players repositories class"""

    def __init__(self, connection: Optional[DbUtils] = None):
        self._conn = connection or DbUtils.connect()

    def exists_by_user_id(self, user_id: int) -> bool:
        """Whether a user already has a player profile

        Args:
            user_id (int): user id
        Returns:
            bool: True when the user plays, False otherwise
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(PLAYER_EXISTS_BY_USER, {"user_id": user_id})
                return cur.fetchone() is not None
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(f"Error while searching player by user: {exc}") from exc

    def get_by_user_id(self, user_id: int) -> Optional[Player]:
        """Get the player profile of a user

        Args:
            user_id (int): user id
        Returns:
            Optional[Player]: player, or None when the user has no profile
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(GET_PLAYER_BY_USER, {"user_id": user_id})
                row = cur.fetchone()

                return Player.model_validate(row) if row else None
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(f"Error while searching player by user: {exc}") from exc

    def get_or_create_by_user(self, user: User) -> Player:
        """Get the player profile of a user, creating it on the first call

        Signing up for a tournament is what turns an account into a player, so
        there is no profile form: the contact data is copied from the account.

        Args:
            user (User): logged-in user
        Returns:
            Player: player profile of the user
        Raises:
            RepositoryException: when the query fails
        """
        existing = self.get_by_user_id(user_id=user.id)

        if existing:
            return existing

        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    CREATE_PLAYER,
                    {
                        "user_id": user.id,
                        "name": user.name,
                        "email": user.email,
                        "phone": user.phone,
                    },
                )
                player_id = cur.fetchone()["id"]
                self._conn.commit()

                logger.info("Player profile created for user %s.", user.id)

                return Player(
                    id=player_id,
                    user_id=user.id,
                    name=user.name,
                    email=user.email,
                    phone=user.phone,
                )
        except Exception as exc:
            self._conn.rollback()
            logger.error(exc)
            raise RepositoryException(f"Error while creating player: {exc}") from exc
