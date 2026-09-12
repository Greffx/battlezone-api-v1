"""
@module: organizer service class
"""

import logging
from typing import Optional

from application.domain.enums.planos import Plano
from application.domain.models.organizer import Organizer
from application.domain.models.user import User
from infrastructure.repositories.organizers_repository import OrganizersRepository
from utils.exceptions.common_exceptions import (
    ConflictException,
    ForbiddenException,
)

logger = logging.getLogger(__name__)


class OrganizersService:
    """Organizer service class"""

    def __init__(self, repo: Optional[OrganizersRepository] = None):
        self._repo = repo or OrganizersRepository()

    def create_profile(
        self,
        user: User,
        *,
        name: Optional[str] = None,
        email: Optional[str] = None,
        phone: Optional[str] = None,
        plan: Plano = Plano.NORMAL,
    ) -> Organizer:
        """Create the organizer profile of a user

        Fields left out fall back to the data already on the user account.

        Args:
            user (User): logged in user
            name (Optional[str]): display name of the organizer
            email (Optional[str]): contact email
            phone (Optional[str]): contact phone
            plan (Plano): subscription plan, defaults to the free tier
        Returns:
            Organizer: created organizer
        Raises:
            ConflictException: the user already has an organizer profile
        """
        if self._repo.get_by_user_id(user_id=user.id):
            raise ConflictException("Este usuário já tem um perfil de organizador.")

        organizer = Organizer(
            user_id=user.id,
            name=name or user.name,
            email=email or user.email,
            phone=phone or user.phone,
            plan=plan,
        )

        logger.info("Creating organizer profile.")
        return self._repo.create(organizer=organizer)

    def get_profile(self, user: User) -> Optional[Organizer]:
        """Get the organizer profile of a user

        Args:
            user (User): logged in user
        Returns:
            Optional[Organizer]: organizer, or None when the user has no profile
        """
        return self._repo.get_by_user_id(user_id=user.id)

    def require_profile(self, user: User) -> Organizer:
        """Get the organizer profile of a user, refusing when there is none

        Args:
            user (User): logged in user
        Returns:
            Organizer: organizer profile
        Raises:
            ForbiddenException: the user is not an organizer
        """
        organizer = self.get_profile(user=user)

        if not organizer:
            raise ForbiddenException("Esta conta não é de um organizador.")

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
            user (User): logged in user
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

    def change_plan(self, user: User, plan: Plano) -> Organizer:
        """Change the subscription plan of the organizer

        Args:
            user (User): logged in user
            plan (Plano): new plan
        Returns:
            Organizer: organizer as stored
        Raises:
            ForbiddenException: the user is not an organizer
        """
        organizer = self.require_profile(user=user)

        logger.info("Changing organizer plan to %s.", plan.value)
        return self._repo.update_plan(organizer_id=organizer.id, plan=plan)
