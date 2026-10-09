"""
@module: user repositories
"""

import logging
from typing import Optional

from application.domain.models.user import User
from infrastructure.db.queries.user_queries import (
    CREATE_USER,
    GET_USER_BY_EMAIL,
    LOGICAL_DELETE_USER,
    GET_ALL_USERS,
    ACTIVATE_USER,
    GET_USER_BY_USERNAME,
    EMAIL_EXISTS,
)
from utils.exceptions.common_exceptions import RepositoryException
from utils.sql_db_utils import DbUtils

logger = logging.getLogger(__name__)


class UsersRepository:
    """Users repositories class"""

    def __init__(self, connection: Optional[DbUtils] = None):
        self._conn =  connection or DbUtils.connect()

    def create(self, user: User) -> User:
        """Create a new user based on model

        Args:
            user (User): new user
        Returns:
            User: new user
        Raises:
            RepositoryException: custom exception while creating user and something goes wrong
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

                row = cur.fetchone()
                self._conn.commit()

                logger.debug("User created successfully on repo.")
                return User.model_validate(row)
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(f"Error while creating user: {exc}") from exc

    def get_by_email(self, email: str) -> Optional[User]:
        """get user by email

        Args:
            email (str): email
        Returns:
            Optional[User]: user
        Raises:
            RepositoryException: custom exception while getting user and something goes wrong
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(GET_USER_BY_EMAIL, {"email": email})
                row = cur.fetchone()
                return User.model_validate(row) if row else None
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(
                f"Error while searching user by email: {exc}"
            ) from exc

    def activate_user(self, user: User):
        """Activate user after verification

        Raises:
            RepositoryException: custom exception while activating user
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(ACTIVATE_USER, {"id": user.id})
                self._conn.commit()
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(f"Error while activating user: {exc}") from exc

    def delete(self, user_id: int) -> bool:
        """Logical deletes a user

        Args:
            user_id (int): user id
        Raises:
            RepositoryException: custom exception while deleting user
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(LOGICAL_DELETE_USER, {"id": user_id})
                self._conn.commit()
                return cur.rowcount == 1
        except Exception as exc:
            self._conn.rollback()
            logger.error(exc)
            raise RepositoryException(f"Error while deleting user: {exc}") from exc

    def get_all(self) -> list[User]:
        """get all users

        Returns:
            list[User]: all users
        Raises:
              RepositoryException: custom exception while getting all users
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(GET_ALL_USERS)
                rows = cur.fetchall()
                return [User(**row) for row in rows]
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(f"Error while getting all users: {exc}") from exc

    def get_by_username(self, username: str) -> Optional[User]:
        """Get user by username

        Args:
            username (str): user username
        Returns:
            Optional[User]: User
        Raises:
            RepositoryException: custom exception while getting user by username
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(GET_USER_BY_USERNAME, {"username": username})
                row = cur.fetchone()
                return User.model_validate(row) if row else None
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(
                f"Error while searching user by email: {exc}"
            ) from exc

    def email_exists(self, email: str) -> bool:
        """Whether the email is taken, including deleted accounts"""
        try:
            with self._conn.cursor() as cur:
                cur.execute(EMAIL_EXISTS, {"email": email})
                return cur.fetchone() is not None
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(f"Error while checking email: {exc}") from exc
