"""
@module: flagged content service class
"""

import logging
from pathlib import Path
from typing import Iterator, Optional

from application.domain.models.flagged_item import FlaggedItem
from application.domain.moderation.offensive_names import find_offense
from application.services.image_moderation_service import (
    INVALID_FORMAT_REASON,
    ImageModerationService,
)
from application.services.public_image_storage import ALLOWED_TYPES
from infrastructure.repositories.flagged_content_repository import FlaggedContentRepository
from utils.config import ApiConfig
from utils.exceptions.common_exceptions import UnsupportedMediaTypeException

logger = logging.getLogger(__name__)

# The reason of a picture that could not be read from the disk (a permission, a file in the way).
UNREADABLE_REASON = "unreadable"

# The folder of each kind of picture under the media folder, as the upload services name them.
IMAGE_FOLDERS = {
    "player_image": "players",
    "company_image": "companies",
    "tournament_image": "tournaments",
}


class FlaggedContentService:
    """Flagged content service class

    Lists what is already stored and the filters of today would refuse. It only reads: nothing
    is changed, deleted or announced, the decision is the owner's.
    """

    def __init__(
        self,
        repo: Optional[FlaggedContentRepository] = None,
        moderation: Optional[ImageModerationService] = None,
        media_dir: Optional[str] = None,
    ):
        self._repo = repo or FlaggedContentRepository()
        self._moderation = moderation or ImageModerationService()
        self._media = Path(media_dir or ApiConfig.media_dir())

    def list_flagged_names(self) -> Iterator[FlaggedItem]:
        """The stored names that carry an offensive term

        Yields:
            FlaggedItem: one per name, with the category of the term as the reason
        """
        for row in self._repo.list_public_names():
            offense = find_offense(row["name"] or "")

            if offense:
                yield FlaggedItem(
                    kind=row["kind"], ref=row["id"], value=row["name"], reason=offense.category
                )

    def list_flagged_images(self) -> Iterator[FlaggedItem]:
        """The stored pictures that look like adult content, or that are not an image

        Yields:
            FlaggedItem: one per picture, with the class and score of the detection as the
                reason, or `invalid_format` for a file that does not decode
        Raises:
            ExternalServiceException: when the model cannot be loaded
        """
        extensions = {f".{extension}" for extension in ALLOWED_TYPES.values()}

        for kind, folder in IMAGE_FOLDERS.items():
            for path in sorted((self._media / folder).glob("*")):
                if path.suffix not in extensions or not path.stem.isdigit():
                    continue

                reason = self._reason(path)

                if reason:
                    yield FlaggedItem(
                        kind=kind, ref=int(path.stem), value=f"{folder}/{path.name}", reason=reason
                    )

    def _reason(self, path: Path) -> Optional[str]:
        """Why a stored picture would be refused today

        Args:
            path (Path): the file
        Returns:
            Optional[str]: `CLASS score`, `invalid_format`, `unreadable`, or None when it is fine
        """
        try:
            unsafe = self._moderation.find_unsafe(path.read_bytes())
        except UnsupportedMediaTypeException:
            return INVALID_FORMAT_REASON
        except OSError as exc:
            # A file that cannot be read (a permission, a file in the way) is listed, not fatal.
            logger.warning("Picture %s could not be read: %s", path, exc)

            return UNREADABLE_REASON

        if unsafe is None:
            return None

        name, score = unsafe["class"], unsafe["score"]

        return f"{name} {score:.2f}"
