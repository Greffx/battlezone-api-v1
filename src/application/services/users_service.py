"""
@module: user service class
"""
from typing import Optional

from application.domain.models.user import User
from infrastructure.repositories.users_repository import UserRepository


class UserService:
    """User service class"""

    def __init__(self, repo: Optional[UserRepository] = None):
        self._repo = repo or UserRepository()

    def create_user(self) -> User:
        """Create new user based on event request

        Args:
        Returns:
            User: New user
        Raises:
        """
        user = self._repo.create()
        return user

    def get(self, email: str) -> User | None: ...

    def update(self, user: User) -> User: ...

    def delete(self, id: str) -> None: ...

    def get_all(self) -> list[User]: ...
