"""
@module: organizer service class
"""

import logging
from typing import Optional

from application.domain.enums.roles import Roles
from application.domain.models.organizer import Organizer
from application.domain.models.user import User
from infrastructure.repositories.organizers_repository import OrganizersRepository
from infrastructure.repositories.players_repository import PlayersRepository
from utils.exceptions.common_exceptions import (
    ConflictException,
    ForbiddenException,
)

logger = logging.getLogger(__name__)


class OrganizersService:
    """Organizer service class"""

    def __init__(
        self,
        repo: Optional[OrganizersRepository] = None,
        players_repo: Optional[PlayersRepository] = None,
    ):
        self._repo = repo or OrganizersRepository()
        self._players_repo = players_repo or PlayersRepository()

    def create_profile(
        self,
        user: User,
        *,
        name: Optional[str] = None,
        email: Optional[str] = None,
        phone: Optional[str] = None,
    ) -> Organizer:
        """Create the organizer profile of a user
        Contact fields left out fall back to the data already on the user account.

        Args:
            user (User): logged-in user object
            name (Optional[str]): display name of the organizer
            email (Optional[str]): contact email
            phone (Optional[str]): contact phone
        Returns:
            Organizer: created organizer
        Raises:
            ConflictException: the user already has an organizer profile, or
                already plays, since the two profiles are mutually exclusive
        """
        if self._repo.get_by_user_id(user_id=user.id):
            raise ConflictException("This user already has an organizer profile.")

        if self._players_repo.exists_by_user_id(user_id=user.id):
            raise ConflictException("A player account cannot become an organizer.")

        #TODO: como só tem o organizer, tem que ver como vai ser as roles e criação dos lojistas.
        organizer = Organizer(
            user_id=user.id,
            name=name or user.name,
            email=email or user.email,
            phone=phone or user.phone,
            role=Roles.OWNER
        )

        logger.info("Creating organizer profile.")
        return self._repo.create(organizer=organizer)

    def get_profile(self, user: User) -> Optional[Organizer]:
        """Get the organizer profile of a user

        Args:
            user (User): logged-in user
        Returns:
            Optional[Organizer]: organizer, or None when the user has no profile
        """
        return self._repo.get_by_user_id(user_id=user.id)

    def require_profile(self, user: User) -> Organizer:
        """Get the organizer profile of a user, refusing when there is none

        Args:
            user (User): logged-in user
        Returns:
            Organizer: organizer profile
        Raises:
            ForbiddenException: the user is not an organizer
        """
        organizer = self.get_profile(user=user)

        if not organizer:
            raise ForbiddenException("This account is not an organizer.")

        return organizer

    def update_profile(
        self,
        user: User,
        name: Optional[str] = None,
        email: Optional[str] = None,
        phone: Optional[str] = None,
    ) -> Organizer:
        """Update the contact data of the organizer profile

        Args:
            user (User): logged-in user object
            name (Optional[str]): new display name
            email (Optional[str]): new contact email
            phone (Optional[str]): new contact phone
        Returns:
            Organizer: organizer as stored
        Raises:
            ForbiddenException: the user is not an organizer
        """
        organizer = self.require_profile(user=user)

        organizer.name = name or organizer.name
        organizer.email = email or organizer.email
        organizer.phone = phone if phone is not None else organizer.phone

        logger.info("Updating organizer profile.")
        return self._repo.update(organizer=organizer)
