"""
@module: player avatar service class
"""

import logging
from pathlib import Path
from typing import Optional

from application.domain.models.user import User
from application.services.image_moderation_service import ImageModerationService
from application.services.organizers_service import OrganizersService
from infrastructure.repositories.customization_repository import CustomizationRepository
from infrastructure.repositories.players_repository import PlayersRepository
from utils.config import ApiConfig
from utils.exceptions.common_exceptions import (
    ForbiddenException,
    NotFoundException,
    PayloadTooLargeException,
    UnsupportedMediaTypeException,
)

logger = logging.getLogger(__name__)

TOO_LARGE_REASON = "too_large"
INVALID_FORMAT_REASON = "invalid_format"

# The extension comes from the content type, never from the uploaded name: a name is
# attacker controlled and could carry a path or overwrite another file.
ALLOWED_TYPES = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}

MEDIA_TYPES = {extension: content_type for content_type, extension in ALLOWED_TYPES.items()}

MAX_BYTES = 2 * 1024 * 1024


def matches_signature(content_type: str, content: bytes) -> bool:
    """Whether the first bytes of a file are the ones of the type it declares.

    JPEG starts with FF D8 FF, PNG with 89 50 4E 47 and WEBP is `RIFF....WEBP`.

    Args:
        content_type (str): mime type sent by the client
        content (bytes): file content
    Returns:
        bool: True when the bytes agree with the type
    """
    if content_type == "image/jpeg":
        return content[:3] == b"\xff\xd8\xff"

    if content_type == "image/png":
        return content[:4] == b"\x89PNG"

    if content_type == "image/webp":
        return content[:4] == b"RIFF" and content[8:12] == b"WEBP"

    return False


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
        if len(content) > MAX_BYTES:
            raise PayloadTooLargeException(
                "The photo must be 2 MB or smaller.", reason=TOO_LARGE_REASON
            )

        extension = ALLOWED_TYPES.get(content_type)

        if not extension or not matches_signature(content_type, content):
            raise UnsupportedMediaTypeException(
                "The photo must be a jpeg, png or webp image.", reason=INVALID_FORMAT_REASON
            )

        # Before the player is created or any file is written: a refused photo leaves nothing.
        self._moderation.check(content)

        player = self._player(user, create=True)

        self._folder.mkdir(parents=True, exist_ok=True)
        (self._folder / f"{player.id}.{extension}").write_bytes(content)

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

        # Only one photo per player: a new upload in another format would otherwise
        # leave the old file behind. Removed after the row points at the new one.
        self._remove(player.id, keep=extension)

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

        try:
            # Same lock order as the upload.
            self._repo.lock_player(player.id)
            self._repo.save_avatar_ext(player.id, None)
            self._repo.commit()
        except Exception:
            self._repo.release()
            raise

        self._remove(player.id)

        logger.info("Photo removed for player %s.", player.id)

    def find(self, player_id: int) -> tuple[Path, str]:
        """Locate the photo of a player on disk

        Args:
            player_id (int): player id
        Returns:
            tuple[Path, str]: the file and its media type
        Raises:
            NotFoundException: the player does not exist or has no photo
        """
        customization = self._repo.get_customization(player_id)

        if customization is None or customization.avatar_ext not in MEDIA_TYPES:
            raise NotFoundException("Photo not found.")

        path = self._folder / f"{player_id}.{customization.avatar_ext}"

        if not path.is_file():
            raise NotFoundException("Photo not found.")

        return path, MEDIA_TYPES[customization.avatar_ext]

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

    def _remove(self, player_id: int, *, keep: Optional[str] = None) -> None:
        """Delete the photo files of a player, except the one with the extension to keep.

        Args:
            player_id (int): player id
            keep (Optional[str]): extension to leave alone
        """
        for extension in ALLOWED_TYPES.values():
            if extension != keep:
                (self._folder / f"{player_id}.{extension}").unlink(missing_ok=True)
