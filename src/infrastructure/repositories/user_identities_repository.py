"""
@module: user identities repository
"""

import logging
from typing import Optional

from psycopg2 import errors

from application.domain.models.social_profile import SocialProfile
from application.domain.models.user import User
from infrastructure.db.queries.player_queries import CREATE_PLAYER
from infrastructure.db.queries.user_identity_queries import (
    CONFIRM_SOCIAL_USER,
    CONSUME_LOGIN_CODE,
    CREATE_LOGIN_CODE,
    CREATE_USER_IDENTITY,
    DELETE_EXPIRED_LOGIN_CODES,
    GET_USER_BY_IDENTITY,
)
from infrastructure.db.queries.user_queries import CREATE_USER
from utils.exceptions.common_exceptions import DuplicateRecordException, RepositoryException
from utils.sql_db_utils import DbUtils

logger = logging.getLogger(__name__)


class UserIdentitiesRepository:
    """Accounts reached through Google or Discord, and the codes that log them in"""

    def __init__(self, connection: Optional[DbUtils] = None):
        self._conn = connection or DbUtils.connect()

    def get_user_by_identity(self, profile: SocialProfile) -> Optional[User]:
        """Get the user already linked to a provider account, deleted or not

        Args:
            profile (SocialProfile): provider and subject are what is searched
        Returns:
            Optional[User]: the linked user
        Raises:
            RepositoryException: custom exception while searching
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    GET_USER_BY_IDENTITY,
                    {"provider": profile.provider.value, "subject": profile.subject},
                )
                row = cur.fetchone()
                return User.model_validate(row) if row else None
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(f"Error while searching identity: {exc}") from exc

    def link(self, user: User, profile: SocialProfile) -> None:
        """Link a provider account to an existing user

        The provider vouched for the email, so an account still waiting for
        its confirmation link becomes confirmed in the same transaction, with
        the unknown password hash prepared by the service. A concurrent email
        confirmation keeps its password instead.

        Args:
            user (User): the existing user
            profile (SocialProfile): the provider account
        Raises:
            DuplicateRecordException: the provider account or the provider is already linked
            RepositoryException: custom exception while writing
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(CREATE_USER_IDENTITY, self._identity_params(user.id, profile))
                if not user.status:
                    cur.execute(CONFIRM_SOCIAL_USER, {"id": user.id, "password": user.password})
                self._conn.commit()
        except errors.UniqueViolation as exc:
            self._conn.rollback()
            raise DuplicateRecordException(f"Identity already linked: {exc}") from exc
        except Exception as exc:
            self._conn.rollback()
            logger.error(exc)
            raise RepositoryException(f"Error while linking identity: {exc}") from exc

    def create_account(
        self, user: User, profile: SocialProfile, *, with_player_profile: bool
    ) -> User:
        """Create the account, its player profile when asked, and the link, as one

        Args:
            user (User): new user, already confirmed and with an unknown password
            profile (SocialProfile): the provider account
            with_player_profile (bool): also create the player profile
        Returns:
            User: the user as stored
        Raises:
            DuplicateRecordException: the email or the provider account already exists
            RepositoryException: custom exception while writing
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    CREATE_USER,
                    {
                        "name": user.name,
                        "email": user.email,
                        "password": user.password,
                        "phone": user.phone,
                        "status": user.status,
                    },
                )
                created = User.model_validate(cur.fetchone())

                if with_player_profile:
                    cur.execute(
                        CREATE_PLAYER,
                        {
                            "user_id": created.id,
                            "name": created.name,
                            "email": created.email,
                            "phone": created.phone,
                        },
                    )

                cur.execute(CREATE_USER_IDENTITY, self._identity_params(created.id, profile))
                self._conn.commit()

                return created
        except errors.UniqueViolation as exc:
            self._conn.rollback()
            raise DuplicateRecordException(f"Account already exists: {exc}") from exc
        except Exception as exc:
            self._conn.rollback()
            logger.error(exc)
            raise RepositoryException(f"Error while creating social account: {exc}") from exc

    def create_login_code(self, code_hash: str, user_id: int, ttl_seconds: int) -> None:
        """Store the hash of a one-time login code

        Args:
            code_hash (str): sha256 of the code
            user_id (int): who the code logs in
            ttl_seconds (int): how long the code lives
        Raises:
            RepositoryException: custom exception while writing
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    CREATE_LOGIN_CODE,
                    {"code_hash": code_hash, "user_id": user_id, "ttl_seconds": ttl_seconds},
                )
                self._conn.commit()
        except Exception as exc:
            self._conn.rollback()
            logger.error(exc)
            raise RepositoryException(f"Error while storing login code: {exc}") from exc

    def consume_login_code(self, code_hash: str) -> Optional[tuple[int, str]]:
        """Spend a login code, once, and sweep the expired ones

        Args:
            code_hash (str): sha256 of the code
        Returns:
            Optional[tuple[int, str]]: id and email of the account, None when the code is
                unknown, expired, already used, or of a deleted account
        Raises:
            RepositoryException: custom exception while writing
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(DELETE_EXPIRED_LOGIN_CODES)
                cur.execute(CONSUME_LOGIN_CODE, {"code_hash": code_hash})
                row = cur.fetchone()
                self._conn.commit()
                return (row["user_id"], row["email"]) if row else None
        except Exception as exc:
            self._conn.rollback()
            logger.error(exc)
            raise RepositoryException(f"Error while spending login code: {exc}") from exc

    @staticmethod
    def _identity_params(user_id: int, profile: SocialProfile) -> dict:
        """Parameters of CREATE_USER_IDENTITY

        Args:
            user_id (int): owner
            profile (SocialProfile): the provider account
        Returns:
            dict: named parameters
        """
        return {
            "user_id": user_id,
            "provider": profile.provider.value,
            "subject": profile.subject,
            "email": profile.email,
        }
