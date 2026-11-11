"""
@module: tournament image service class
"""

import logging
from pathlib import Path
from typing import BinaryIO, Optional

from application.services.image_moderation_service import ImageModerationService
from application.services.public_image_storage import (
    locate_public_image,
    open_public_image,
    save_public_image,
)
from utils.config import ApiConfig
from utils.exceptions.common_exceptions import NotFoundException

logger = logging.getLogger(__name__)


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
        save_public_image(
            self._folder, str(tournament_id), content, content_type, self._moderation, noun="art"
        )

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
        art = locate_public_image(self._folder, str(tournament_id))

        if art is None:
            raise NotFoundException("Tournament art not found.")

        return art

    def read(self, tournament_id: int) -> tuple[BinaryIO, str]:
        """Open the art of a tournament: the file and its media type

        Args:
            tournament_id (int): tournament id
        Returns:
            tuple[BinaryIO, str]: the open file, which the caller closes, and its media type
        Raises:
            NotFoundException: the tournament has no art
        """
        art = open_public_image(self._folder, str(tournament_id))

        if art is None:
            raise NotFoundException("Tournament art not found.")

        return art
