"""
@module: user repository
"""

from logging import Logger

from application.domain.models.user import User
from infrastructure.db.queries.user_queries import (
    CREATE_USER,
    GET_USER_BY_EMAIL,
    UPDATE_USER,
    LOGICAL_DELETE_USER,
    GET_ALL_USERS,
)
from utils.exceptions.common_exceptions import RepositoryException
from utils.sql_db_utils import DbUtils

logger = Logger(__name__)


class UserRepository:
    """User repository class"""

    def __init__(self):
        self.conn = DbUtils.connect()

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
            with self.conn.cursor() as cur:
                cur.execute(
                    CREATE_USER,
                    {
                        "nome": user.name,
                        "email": user.email,
                        "senha": user.password,
                        "role": user.role,
                        "telefone": user.phone,
                        "status": user.status,
                    },
                )

                logger.debug(f"User {user.id} created successfully")

                row = cur.fetchone()
                self.conn.commit()

                return User(**row)
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(f"Error while creating user: {exc}") from exc

    def get_by_email(self, email: str) -> User | None:
        with self.conn.cursor() as cur:
            cur.execute(GET_USER_BY_EMAIL, (email,))
            row = cur.fetchone()
            return User(**row) if row else None

    def update(self, user: User) -> User:
        with self.conn.cursor() as cur:
            cur.execute(UPDATE_USER, (user.nome, user.senha, user.email))
            row = cur.fetchone()
            self.conn.commit()
            return User(**row)

    def delete(self) -> None:
        with self.conn.cursor() as cur:
            cur.execute(LOGICAL_DELETE_USER)
            self.conn.commit()

    def get_all(self) -> list[User]:
        with self.conn.cursor() as cur:
            cur.execute(GET_ALL_USERS)
            rows = cur.fetchall()
            return [User(**row) for row in rows]
