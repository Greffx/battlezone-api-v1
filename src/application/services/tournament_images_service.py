"""
@module: tournament image service class
"""

import logging
from pathlib import Path
from typing import Optional

from application.services.image_moderation_service import ImageModerationService
from application.services.player_avatar_service import (
    INVALID_FORMAT_REASON,
    TOO_LARGE_REASON,
    matches_signature,
)
from utils.config import ApiConfig
from utils.exceptions.common_exceptions import (
    NotFoundException,
    PayloadTooLargeException,
    UnsupportedMediaTypeException,
)

logger = logging.getLogger(__name__)

# The extension comes from the content type, never from the uploaded name: a
# name is attacker controlled and could carry a path or overwrite another file.
ALLOWED_TYPES = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}

MAX_BYTES = 2 * 1024 * 1024


class TournamentImagesService:
    """Tournament image service class

    The art lives on disk, not in the database, and the file is named after
    the tournament id. There is nothing to store, so there is no column and
    no row to keep in sync.

    TODO: trocar o disco local por S3 quando a API passar de uma instância.
    Com duas máquinas atrás de um balanceador cada uma fica com metade das
    imagens, e trocar a instância leva os arquivos junto. A migração é barata
    justamente porque não existe coluna: só muda de onde o arquivo é lido.
    """

    def __init__(
        self,
        media_dir: Optional[str] = None,
        moderation: Optional[ImageModerationService] = None,
    ):
        self._folder = Path(media_dir or ApiConfig.media_dir()) / "tournaments"
        self._moderation = moderation or ImageModerationService()

    def save(self, tournament_id: int, content: bytes, content_type: str) -> None:
        """Store the art of a tournament, replacing the previous one

        Args:
            tournament_id (int): tournament the art belongs to
            content (bytes): file content
            content_type (str): mime type sent by the client
        Raises:
            PayloadTooLargeException: the file is larger than the limit (`too_large`)
            UnsupportedMediaTypeException: the type is not accepted, or the first bytes do
                not match it (`invalid_format`)
            UnprocessableException: the art looks like adult content (`unsafe_image`)
            ExternalServiceException: the moderation is down (`moderation_unavailable`)
        """
        if len(content) > MAX_BYTES:
            raise PayloadTooLargeException(
                "The art must be 2 MB or smaller.", reason=TOO_LARGE_REASON
            )

        extension = ALLOWED_TYPES.get(content_type)

        # The type is the client's word: the first bytes are what the file really is.
        if not extension or not matches_signature(content_type, content):
            raise UnsupportedMediaTypeException(
                "The art must be a jpeg, png or webp image.", reason=INVALID_FORMAT_REASON
            )

        self._moderation.check(content)

        self._folder.mkdir(parents=True, exist_ok=True)

        # Only one art per tournament: a new upload in another format would
        # otherwise leave the old file behind and make the lookup ambiguous.
        self._remove(tournament_id)

        destination = self._folder / f"{tournament_id}.{extension}"
        destination.write_bytes(content)

        logger.info("Art stored for tournament %s.", tournament_id)

    def find(self, tournament_id: int) -> Path:
        """Locate the art of a tournament on disk

        Args:
            tournament_id (int): tournament id
        Returns:
            Path: file holding the art
        Raises:
            NotFoundException: the tournament has no art
        """
        for extension in ALLOWED_TYPES.values():
            candidate = self._folder / f"{tournament_id}.{extension}"

            if candidate.is_file():
                return candidate

        raise NotFoundException("Tournament art not found.")

    def _remove(self, tournament_id: int) -> None:
        """Delete whichever art file the tournament has, if any.

        Args:
            tournament_id (int): tournament id
        """
        for extension in ALLOWED_TYPES.values():
            candidate = self._folder / f"{tournament_id}.{extension}"
            candidate.unlink(missing_ok=True)
