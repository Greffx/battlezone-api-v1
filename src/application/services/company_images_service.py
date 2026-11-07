"""
@module: company image service class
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
        if len(content) > MAX_BYTES:
            raise PayloadTooLargeException(
                "The picture must be 2 MB or smaller.", reason=TOO_LARGE_REASON
            )

        extension = ALLOWED_TYPES.get(content_type)

        # The type is the client's word: the first bytes are what the file really is.
        if not extension or not matches_signature(content_type, content):
            raise UnsupportedMediaTypeException(
                "The picture must be a jpeg, png or webp image.", reason=INVALID_FORMAT_REASON
            )

        self._moderation.check(content)

        self._folder.mkdir(parents=True, exist_ok=True)

        # Only one picture per store: a new upload in another format would
        # otherwise leave the old file behind and make the lookup ambiguous.
        self._remove(company_id)

        destination = self._folder / f"{company_id}.{extension}"
        destination.write_bytes(content)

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
        for extension in ALLOWED_TYPES.values():
            candidate = self._folder / f"{company_id}.{extension}"

            if candidate.is_file():
                return candidate

        return None

    def _remove(self, company_id: int) -> None:
        """Delete whichever picture file the store has, if any.

        Args:
            company_id (int): company id
        """
        for extension in ALLOWED_TYPES.values():
            candidate = self._folder / f"{company_id}.{extension}"
            candidate.unlink(missing_ok=True)
