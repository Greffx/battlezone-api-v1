"""
@module: company image service class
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


class CompanyImagesService:
    """Company image service class

    The picture of the store, kept exactly the way the art of a tournament is
    kept: on disk, named after the id, with no column and no row to go stale.

    It lives in a folder of its own next to the tournaments one rather than
    sharing it. The two sets of ids are unrelated — company 7 and tournament 7
    both exist — so one folder would mean the picture of a store overwriting
    the art of a tournament, and whichever was uploaded second winning.

    TODO: migrar para S3 junto com as imagens de torneio, pelo mesmo motivo e
    com o mesmo custo: nao existe coluna, so muda de onde o arquivo e lido.
    """

    def __init__(
        self,
        media_dir: Optional[str] = None,
        moderation: Optional[ImageModerationService] = None,
    ):
        self._folder = Path(media_dir or ApiConfig.media_dir()) / "companies"
        self._moderation = moderation or ImageModerationService()

    def save(self, company_id: int, content: bytes, content_type: str) -> None:
        """Store the picture of a store, replacing the previous one

        Args:
            company_id (int): store the picture belongs to
            content (bytes): file content
            content_type (str): mime type sent by the client
        Raises:
            PayloadTooLargeException: the file is larger than the limit (`too_large`)
            UnsupportedMediaTypeException: the type is not accepted, or the first bytes do
                not match it (`invalid_format`)
            UnprocessableException: the picture looks like adult content (`unsafe_image`)
            ExternalServiceException: the moderation is down (`moderation_unavailable`)
        """
        save_public_image(
            self._folder, str(company_id), content, content_type, self._moderation, noun="picture"
        )

        logger.info("Picture stored for company %s.", company_id)

    def find(self, company_id: int) -> Path:
        """Locate the picture of a store on disk

        Args:
            company_id (int): company id
        Returns:
            Path: file holding the picture
        Raises:
            NotFoundException: the store has no picture
        """
        picture = self.locate(company_id=company_id)

        if picture is None:
            raise NotFoundException("Company picture not found.")

        return picture

    def read(self, company_id: int) -> tuple[BinaryIO, str]:
        """Open the picture of a store: the file and its media type

        Args:
            company_id (int): company id
        Returns:
            tuple[BinaryIO, str]: the open file, which the caller closes, and its media type
        Raises:
            NotFoundException: the store has no picture
        """
        picture = open_public_image(self._folder, str(company_id))

        if picture is None:
            raise NotFoundException("Company picture not found.")

        return picture

    def exists(self, company_id: int) -> bool:
        """Whether a store has a picture on disk

        The wallet of a player lists several stores at once and has to say
        which ones have a picture. Letting the client find out by requesting
        every image and reading the 404s would be one failed request per store
        on a screen that is drawn on every visit.

        Args:
            company_id (int): company id
        Returns:
            bool: True when a picture is there
        """
        return self.locate(company_id=company_id) is not None

    def locate(self, company_id: int) -> Optional[Path]:
        """Find the picture file of a store, whatever format it was sent in

        Args:
            company_id (int): company id
        Returns:
            Optional[Path]: file holding the picture, or None when there is none
        """
        return locate_public_image(self._folder, str(company_id))
