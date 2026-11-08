"""
@module: image response

The answer of the three public pictures (the photo of a player, the picture of a store, the art of
a tournament): the file is streamed from the handle the service opened, in blocks, so a slow
client holds one handle and 64 KB and not the whole file, and the file is never opened after the
handler returned (the upload that swaps it would take it from under the answer).
"""

import os
from typing import BinaryIO, Iterator, Optional

from fastapi import Response
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask

BLOCK_SIZE = 64 * 1024
CACHE_CONTROL = "no-cache"


def etag_of(status: os.stat_result) -> str:
    """The ETag of a file: its size and the time it was changed, in hex, between quotes.

    Args:
        status (os.stat_result): the `fstat` of the open file
    Returns:
        str: the tag
    """
    return f'"{status.st_size:x}-{status.st_mtime_ns:x}"'


def _blocks(handle: BinaryIO) -> Iterator[bytes]:
    """The file in blocks; the handle is closed when they end or when the iterator is dropped."""
    try:
        while block := handle.read(BLOCK_SIZE):
            yield block
    finally:
        handle.close()


def _matches(if_none_match: Optional[str], etag: str) -> bool:
    """Whether the `If-None-Match` of a request names the tag (a weak one counts too)."""
    if not if_none_match:
        return False

    tags = [tag.strip().removeprefix("W/") for tag in if_none_match.split(",")]

    return etag in tags


def image_response(
    handle: BinaryIO, media_type: str, if_none_match: Optional[str] = None
) -> Response:
    """The answer for an open picture: 304 without a body when the client already has this one,
    the file streamed otherwise. The handle is closed in either case.

    Args:
        handle (BinaryIO): the open file, which this function owns from now on
        media_type (str): `image/jpeg`, `image/png` or `image/webp`
        if_none_match (Optional[str]): the `If-None-Match` header of the request
    Returns:
        Response: 304 or the stream, with `Content-Length`, `ETag` and `Cache-Control: no-cache`
    """
    try:
        status = os.fstat(handle.fileno())
    except (OSError, ValueError):  # a closed or vanished file: the handle must not leak
        handle.close()
        raise

    etag = etag_of(status)
    headers = {"ETag": etag, "Cache-Control": CACHE_CONTROL}

    if _matches(if_none_match, etag):
        handle.close()

        return Response(status_code=304, headers=headers)

    return StreamingResponse(
        _blocks(handle),
        media_type=media_type,
        headers={**headers, "Content-Length": str(status.st_size)},
        background=BackgroundTask(handle.close),
    )
