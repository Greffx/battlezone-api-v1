"""
@module: tournament image service class
"""

import logging
from pathlib import Path
from typing import Optional

from utils.config import ApiConfig
from utils.exceptions.common_exceptions import NotFoundException, TournamentException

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

    def __init__(self, media_dir: Optional[str] = None):
        self._folder = Path(media_dir or ApiConfig.media_dir()) / "tournaments"

    def save(self, tournament_id: int, content: bytes, content_type: str) -> None:
        """Store the art of a tournament, replacing the previous one

        Args:
            tournament_id (int): tournament the art belongs to
            content (bytes): file content
            content_type (str): mime type sent by the client
        Raises:
            TournamentException: the type is not an accepted image, or the
                file is larger than the limit
        """
        extension = ALLOWED_TYPES.get(content_type)

        if not extension:
            accepted = ", ".join(sorted(ALLOWED_TYPES))
            raise TournamentException(f"The art must be one of {accepted}.")

        if len(content) > MAX_BYTES:
            raise TournamentException("The art must be 2 MB or smaller.")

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
