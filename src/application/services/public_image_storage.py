"""
@module: public image storage

What the three uploads of a picture (the photo of a player, the picture of a store, the art of a
tournament) have in common: the limits, the checks, the moderation and the way the file is written
and read.
"""

import logging
import os
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO, Callable, Iterator, Optional, TypeVar

from application.services.image_moderation_service import ImageModerationService
from utils.exceptions.common_exceptions import (
    PayloadTooLargeException,
    UnsupportedMediaTypeException,
)
from utils.image_dimensions import JPEG_SIGNATURE

logger = logging.getLogger(__name__)

T = TypeVar("T")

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
MEDIA_TYPES_BY_PRIORITY = tuple(MEDIA_TYPES.items())

MAX_BYTES = 2 * 1024 * 1024

# Two uploads of the same id in two formats at once would each remove the file of the other and
# leave none: the replace and the removal of an id are made one at a time, and the photo of a
# player holds the lock from the file to the row of the database (in this process; the processes
# of the server are told apart by the rename being atomic and by the lock of the row, not by this).
PLACE_LOCKS = [threading.RLock() for _ in range(64)]

# A reader on Windows holds the file open and the replace or the removal of it is refused for a
# moment (PermissionError); on Linux the loop never runs. It tries this many times, this long apart.
# Two seconds of patience: measured with 6 uploads and 4 readers in a tight loop on the same
# picture, 5 tries (0.1 s) left 20 to 50 of 90 uploads with a 500, and 50 tries left 1 in 2000.
IS_WINDOWS = os.name == "nt"
BUSY_ATTEMPTS = 100
BUSY_WAIT = 0.02
# A reader that meets the file replaced between finding it and opening it tries again, this often.
READ_ATTEMPTS = 3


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
        return content[:3] == JPEG_SIGNATURE

    if content_type == "image/png":
        return content[:4] == b"\x89PNG"

    if content_type == "image/webp":
        return content[:4] == b"RIFF" and content[8:12] == b"WEBP"

    return False


def prepare_public_image(
    content: bytes, content_type: str, moderation: ImageModerationService, noun: str
) -> tuple[str, bytes]:
    """Check an uploaded picture, moderate it and encode it again, before anything is written.

    The order is the size, then the type and the first bytes, then the decoding and the model.

    Args:
        content (bytes): file content, read up to `MAX_BYTES` + 1
        content_type (str): mime type sent by the client
        moderation (ImageModerationService): the moderation
        noun (str): what the picture is called in the messages ("photo", "picture", "art")
    Returns:
        tuple[str, bytes]: the extension and the file to write, with no metadata
    Raises:
        PayloadTooLargeException: the file is larger than the limit (`too_large`)
        UnsupportedMediaTypeException: the type is not accepted, the first bytes do not match it,
            or the picture does not decode (`invalid_format`), or it has too many pixels
            (`too_many_pixels`)
        UnprocessableException: the picture looks like adult content (`unsafe_image`)
        ExternalServiceException: the moderation is down (`moderation_unavailable`)
    """
    if len(content) > MAX_BYTES:
        raise PayloadTooLargeException(
            f"The {noun} must be 2 MB or smaller.", reason=TOO_LARGE_REASON
        )

    extension = ALLOWED_TYPES.get(content_type)

    # The type is the client's word: the first bytes are what the file really is.
    if not extension or not matches_signature(content_type, content):
        raise UnsupportedMediaTypeException(
            f"The {noun} must be a jpeg, png or webp image.", reason=INVALID_FORMAT_REASON
        )

    return extension, moderation.clean(content, content_type)


@contextmanager
def place_lock(folder: Path, stem: str) -> Iterator[None]:
    """Hold the lock of a place (a folder and an id), which may be held again by who holds it.

    Args:
        folder (Path): where the pictures of this kind are
        stem (str): the name of the file without the extension (the id)
    Yields:
        None: while the lock is held
    """
    with PLACE_LOCKS[hash((str(folder), stem)) % len(PLACE_LOCKS)]:
        yield


def when_busy(action: Callable[[], T]) -> T:
    """Run a file operation, again a few times if Windows says the file is in use.

    Args:
        action (Callable[[], T]): the operation
    Returns:
        T: what it returns
    Raises:
        PermissionError: the file stayed in use through the attempts (never on Linux)
    """
    for attempt in range(BUSY_ATTEMPTS):
        try:
            return action()
        except PermissionError:
            if not IS_WINDOWS or attempt == BUSY_ATTEMPTS - 1:
                raise

            time.sleep(BUSY_WAIT)

    raise AssertionError("unreachable")  # pragma: no cover


def open_busy(path: Path) -> BinaryIO:
    """Open a file for reading, again a few times if Windows says it is in use (`when_busy`).

    Args:
        path (Path): the file
    Returns:
        BinaryIO: the open file, which the caller must close
    Raises:
        FileNotFoundError: there is no such file
        PermissionError: the file stayed in use through the attempts (never on Linux)
    """
    return when_busy(lambda: open(path, "rb"))  # pylint: disable=consider-using-with


def store_public_image(
    folder: Path, stem: str, extension: str, content: bytes, *, remove_others: bool = True
) -> None:
    """Write a picture without a moment in which the place has none or two.

    The file is written under a name of its own and moved over the old one in a single step; the
    pictures of the other formats are removed after, so that a reader never finds the place empty
    and twelve uploads at once leave one file.

    Args:
        folder (Path): where the pictures of this kind are
        stem (str): the name of the file without the extension (the id)
        extension (str): `jpg`, `png` or `webp`
        content (bytes): the file
        remove_others (bool): False to leave the files of the other formats to the caller, who
            removes them when something else (a row of the database) points at the new one
    """
    folder.mkdir(parents=True, exist_ok=True)
    temporary = folder / f".{stem}.{uuid.uuid4().hex}.tmp"

    try:
        temporary.write_bytes(content)

        with place_lock(folder, stem):
            when_busy(lambda: os.replace(temporary, folder / f"{stem}.{extension}"))

            if remove_others:
                remove_public_images(folder, stem, keep=extension)
    finally:
        temporary.unlink(missing_ok=True)


def save_public_image(
    folder: Path,
    stem: str,
    content: bytes,
    content_type: str,
    moderation: ImageModerationService,
    *,
    noun: str,
) -> None:
    """Check, moderate and write a picture, replacing the previous one only when it all passes.

    Args:
        folder (Path): where the pictures of this kind are
        stem (str): the name of the file without the extension (the id)
        content (bytes): file content
        content_type (str): mime type sent by the client
        moderation (ImageModerationService): the moderation
        noun (str): what the picture is called in the messages
    Raises:
        PayloadTooLargeException: see `prepare_public_image`
        UnsupportedMediaTypeException: see `prepare_public_image`
        UnprocessableException: see `prepare_public_image`
        ExternalServiceException: see `prepare_public_image`
    """
    extension, cleaned = prepare_public_image(content, content_type, moderation, noun)
    store_public_image(folder, stem, extension, cleaned)


def locate_public_image(folder: Path, stem: str) -> Optional[Path]:
    """Find the picture file of an id, whatever format it was sent in.

    Args:
        folder (Path): where the pictures of this kind are
        stem (str): the name of the file without the extension (the id)
    Returns:
        Optional[Path]: the file, None when there is none
    """
    for extension in ALLOWED_TYPES.values():
        candidate = folder / f"{stem}.{extension}"

        if candidate.is_file():
            return candidate

    return None


def open_public_image(folder: Path, stem: str) -> Optional[tuple[BinaryIO, str]]:
    """Open the picture of an id: the handle and its media type.

    The file is opened here, in the handler, and not by a response that opens it after the handler
    returned: an upload that replaces the picture in between would leave it without a file. The
    opening is the test of existence (there is no `is_file` between the search and the opening),
    and the formats are tried in turn, the whole round again up to `READ_ATTEMPTS` times: a reader
    that looked at the jpeg before it was born and at the webp after it was removed finds the png
    the next round. A file in use (Windows) is tried again for a moment.

    Args:
        folder (Path): where the pictures of this kind are
        stem (str): the name of the file without the extension (the id)
    Returns:
        Optional[tuple[BinaryIO, str]]: the open file, which the caller must close, and the media
            type; None when there is none
    """
    for _ in range(READ_ATTEMPTS):
        for extension, media_type in MEDIA_TYPES_BY_PRIORITY:
            path = folder / f"{stem}.{extension}"

            try:
                handle = open_busy(path)
            except (FileNotFoundError, IsADirectoryError):
                continue
            except PermissionError:
                # Windows answers "denied" to the opening of a folder that has the name of the file
                if path.is_dir():
                    continue

                raise

            return handle, media_type

    return None


def remove_public_images(folder: Path, stem: str, keep: Optional[str] = None) -> None:
    """Delete the picture files of an id, except the one with the extension to keep.

    The caller holds the lock of the place (see `place_lock`).

    Args:
        folder (Path): where the pictures of this kind are
        stem (str): the name of the file without the extension (the id)
        keep (Optional[str]): extension to leave alone
    """
    for extension in ALLOWED_TYPES.values():
        if extension != keep:
            stale = folder / f"{stem}.{extension}"
            when_busy(lambda stale=stale: stale.unlink(missing_ok=True))
