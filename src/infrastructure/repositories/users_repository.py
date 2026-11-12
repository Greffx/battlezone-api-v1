"""
@module: user repositories
"""

import logging
from typing import Optional

from application.domain.models.user import User
# The signup writes the player profile on the very cursor that writes the
# account, so the statement that creates a player is read from where it
# already lives instead of being copied into user_queries.
from infrastructure.db.queries.customization_queries import ANONYMIZE_PLAYER_CUSTOMIZATION
from infrastructure.db.queries.player_queries import ANONYMIZE_PLAYER_OF_USER, CREATE_PLAYER
from infrastructure.db.queries.user_identity_queries import DELETE_USER_IDENTITIES
from infrastructure.db.queries.user_queries import (
    CREATE_USER,
    GET_USER_BY_EMAIL,
    GET_USER_BY_EMAIL_ANY_STATE,
    LOGICAL_DELETE_USER,
    ACTIVATE_USER,
    ANONYMIZE_USER,
    GET_USER_BY_USERNAME,
    EMAIL_EXISTS,
    RESET_USER_PASSWORD,
)
from utils.exceptions.common_exceptions import RepositoryException
from utils.sql_db_utils import DbUtils

logger = logging.getLogger(__name__)


class UsersRepository:
    """Users repositories class"""

    def __init__(self, connection: Optional[DbUtils] = None):
        self._conn =  connection or DbUtils.connect()

    def create(self, user: User, *, with_player_profile: bool = False) -> User:
        """Create a new user, and its player profile when asked for one

        Both rows are written on the same cursor and committed once. An
        account that chose "player" on the signup screen and ended up without
        a player row would be a half-created account: the profile is what
        every registration, every ranking and every achievement hangs off,
        and nothing would tell such an account apart from one created before
        the signup asked the question. Giving up on the whole transaction
        instead leaves no user at all, which the client can simply retry.

        The profile carries only the contact data copied from the account, so
        the score, the wins and the coin balance are left to the column
        defaults and the profile is born on zero.

        Args:
            user (User): new user
            with_player_profile (bool): also create the player profile of this
                account, in the same transaction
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
                created = User.model_validate(row)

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
                    logger.info("Player profile created for user %s.", created.id)

                self._conn.commit()

                logger.debug("User created successfully on repo.")
                return created
        except Exception as exc:
            # Nothing of the two writes is kept, so the account is never left
            # without the profile it signed up for.
            self._conn.rollback()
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

    def reset_password(self, user_id: int, old_password: str, new_password: str) -> bool:
        """Replace the password hash and mark the email as confirmed

        Only writes when the stored hash is still `old_password`, so a reset
        link used twice at the same time changes the password once.

        Args:
            user_id (int): user id
            old_password (str): hash the reset link was minted for
            new_password (str): new hash
        Returns:
            bool: True when the password was replaced
        Raises:
            RepositoryException: custom exception while updating the password
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    RESET_USER_PASSWORD,
                    {
                        "id": user_id,
                        "old_password": old_password,
                        "new_password": new_password,
                    },
                )
                changed = cur.fetchone() is not None
                self._conn.commit()
                return changed
        except Exception as exc:
            self._conn.rollback()
            logger.error(exc)
            raise RepositoryException(f"Error while resetting password: {exc}") from exc

    def delete(self, user_id: int) -> bool:
        """Delete a user: mark the account and anonymize who it was

        The account is marked deleted, then the personal data of the account,
        of its player profile and of its social logins is wiped, all on the
        same cursor and with a single commit. The rows stay (the registrations,
        the points and the payments hang off their ids) but nothing in them
        says who the person was. Not undoable.

        When no live account matches (already deleted, or no such id) nothing
        else is written.

        Args:
            user_id (int): user id
        Returns:
            bool: True if the account was deleted now, False if there was nothing to delete
        Raises:
            RepositoryException: custom exception while deleting user
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(LOGICAL_DELETE_USER, {"id": user_id})

                if cur.rowcount != 1:
                    self._conn.rollback()
                    return False

                cur.execute(ANONYMIZE_USER, {"id": user_id})
                cur.execute(ANONYMIZE_PLAYER_OF_USER, {"user_id": user_id})
                cur.execute(ANONYMIZE_PLAYER_CUSTOMIZATION, {"user_id": user_id})
                cur.execute(DELETE_USER_IDENTITIES, {"user_id": user_id})
                self._conn.commit()
                return True
        except Exception as exc:
            self._conn.rollback()
            logger.error(exc)
            raise RepositoryException(f"Error while deleting user: {exc}") from exc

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

    def find_by_email_any_state(self, email: str) -> Optional[User]:
        """Get the owner of an email, ignoring case and including deleted accounts

        Args:
            email (str): email
        Returns:
            Optional[User]: the live account, else the deleted one, else None
        Raises:
            RepositoryException: custom exception while searching
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(GET_USER_BY_EMAIL_ANY_STATE, {"email": email})
                row = cur.fetchone()
                return User.model_validate(row) if row else None
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(f"Error while searching user by email: {exc}") from exc
