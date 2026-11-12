"""
@module: player avatar service class
"""

import logging
from pathlib import Path
from typing import BinaryIO, Optional

from application.domain.models.user import User
from application.services.image_moderation_service import ImageModerationService
from application.services.organizers_service import OrganizersService
from application.services.public_image_storage import (
    MEDIA_TYPES,
    READ_ATTEMPTS,
    open_busy,
    place_lock,
    prepare_public_image,
    remove_public_images,
    store_public_image,
)
from infrastructure.repositories.customization_repository import CustomizationRepository
from infrastructure.repositories.players_repository import PlayersRepository
from utils.config import ApiConfig
from utils.exceptions.common_exceptions import ForbiddenException, NotFoundException

logger = logging.getLogger(__name__)


class PlayerAvatarService:
    """Player avatar service class

    The photo lives on disk, in `MEDIA_DIR/players/{player_id}.{ext}`, and the player
    row of customization keeps only the extension, which is also how a player has
    no photo (NULL).

    TODO: trocar o disco local por S3 junto com as imagens de torneio e de loja.
    """

    def __init__(
        self,
        repo: Optional[CustomizationRepository] = None,
        players_repo: Optional[PlayersRepository] = None,
        organizers_service: Optional[OrganizersService] = None,
        media_dir: Optional[str] = None,
        moderation: Optional[ImageModerationService] = None,
    ):
        self._repo = repo or CustomizationRepository()
        self._players_repo = players_repo or PlayersRepository()
        self._organizers_service = organizers_service or OrganizersService()
        self._folder = Path(media_dir or ApiConfig.media_dir()) / "players"
        self._moderation = moderation or ImageModerationService()

    def save(self, user: User, content: bytes, content_type: str) -> None:
        """Store the photo of the logged-in player, replacing the previous one

        Args:
            user (User): logged-in user
            content (bytes): file content
            content_type (str): mime type sent by the client
        Raises:
            ForbiddenException: the account is an organizer
            PayloadTooLargeException: the file is larger than the limit (`too_large`)
            UnsupportedMediaTypeException: the type is not accepted, or the first bytes do
                not match it (`invalid_format`)
            UnprocessableException: the photo looks like adult content (`unsafe_image`)
            ExternalServiceException: the moderation is down (`moderation_unavailable`)
        """
        # Before the player is created or any file is written: a refused photo leaves nothing.
        extension, cleaned = prepare_public_image(
            content, content_type, self._moderation, "photo"
        )
        player = self._player(user, create=True)

        # The lock of the place is held from the file to the row and to the removal of the others:
        # two uploads of the same player in two formats at once would otherwise each remove the
        # file of the other, and the row would point at a file that is not there.
        with place_lock(self._folder, str(player.id)):
            store_public_image(
                self._folder, str(player.id), extension, cleaned, remove_others=False
            )

            try:
                # The same order as the purchase and the save of the profile: the row of the
                # player first, then the row of customization. The other way round, a new
                # player with the three at once would deadlock.
                self._repo.lock_player(player.id)
                self._repo.save_avatar_ext(player.id, extension)
                self._repo.commit()
            except Exception:
                self._repo.release()
                raise

            self._remove_stale(player.id)

        logger.info("Photo stored for player %s.", player.id)

    def delete(self, user: User) -> None:
        """Remove the photo of the logged-in player; nothing happens when there is none

        Args:
            user (User): logged-in user
        Raises:
            ForbiddenException: the account is an organizer
        """
        player = self._player(user, create=False)

        if player is None:
            return

        with place_lock(self._folder, str(player.id)):
            try:
                # Same lock order as the upload.
                self._repo.lock_player(player.id)
                self._repo.save_avatar_ext(player.id, None)
                self._repo.commit()
            except Exception:
                self._repo.release()
                raise

            self._remove_stale(player.id)

        logger.info("Photo removed for player %s.", player.id)

    def erase_for_user(self, user: User) -> None:
        """Delete the photo files of a user's player; nothing happens without a profile

        Used by the account deletion, after the row stopped pointing at a photo, so every
        file of the player is stale. Under the same lock of the place as an upload.

        Args:
            user (User): the user whose photo goes
        """
        player = self._players_repo.get_by_user_id(user_id=user.id)

        if player is None:
            return

        with place_lock(self._folder, str(player.id)):
            self._remove_stale(player.id)

    def read(self, player_id: int) -> tuple[BinaryIO, str]:
        """Open the photo of a player: the file and its media type

        The file is opened here and not by a response that opens it after the handler returned, so
        a new upload cannot take it from under the answer. If the file of the extension the row
        says is not there (an upload swapping it), the row is read again; a file in use (Windows)
        is tried again for a moment.

        Args:
            player_id (int): player id
        Returns:
            tuple[BinaryIO, str]: the open file, which the caller closes, and its media type
        Raises:
            NotFoundException: the player does not exist or has no photo
        """
        for _ in range(READ_ATTEMPTS):
            customization = self._repo.get_customization(player_id)

            if customization is None or customization.avatar_ext not in MEDIA_TYPES:
                break

            # The profile of a deleted account is gone, and so is its photo: the player is
            # read through the same join the public profile uses.
            if self._players_repo.get_by_id(player_id=player_id) is None:
                break

            try:
                path = self._folder / f"{player_id}.{customization.avatar_ext}"

                handle = open_busy(path)

                return handle, MEDIA_TYPES[customization.avatar_ext]
            except FileNotFoundError:
                continue

        raise NotFoundException("Photo not found.")

    def _remove_stale(self, player_id: int) -> None:
        """Remove the files of the formats the row does not point at.

        The extension is the one the row has after the commit, read under the lock of the row:
        the one this request wrote may be no longer the one the row points at, and with more than
        one process of the server the lock of the place does not reach the other ones.

        Args:
            player_id (int): player id
        """
        try:
            self._repo.lock_player(player_id)
            customization = self._repo.get_customization(player_id)
            current = customization.avatar_ext if customization else None
            remove_public_images(self._folder, str(player_id), keep=current)
        finally:
            self._repo.release()

    def _player(self, user: User, *, create: bool):
        """The player of the user.

        Args:
            user (User): logged-in user
            create (bool): whether to create the player when there is none
        Returns:
            Optional[Player]: the player, None when there is none and `create` is False
        Raises:
            ForbiddenException: the account is an organizer
        """
        if self._organizers_service.get_profile(user=user):
            raise ForbiddenException("An organizer account has no player profile.")

        if create:
            return self._players_repo.get_or_create_by_user(user=user)

        return self._players_repo.get_by_user_id(user_id=user.id)
