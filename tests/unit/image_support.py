"""
@module unit.image_support

Pictures made for the tests of the image code: a png, a webp and a jpeg that carry an EXIF with
an orientation, and the table of what each of the eight orientations must do to a picture.
"""

import functools
import struct
import threading
import zlib
from unittest.mock import patch

import cv2
import numpy

EXIF_TAG_ORIENTATION = 0x0112


def tiff_block(orientation: int, big_endian: bool = False, other_tag_first: bool = False) -> bytes:
    """The TIFF block of an EXIF with the orientation (and, if asked, another tag before it)."""
    order = ">" if big_endian else "<"
    entries = []

    if other_tag_first:
        entries.append(struct.pack(order + "HHIHH", 0x010F, 3, 1, 7, 0))

    entries.append(struct.pack(order + "HHIHH", EXIF_TAG_ORIENTATION, 3, 1, orientation, 0))
    header = (b"MM\x00*" if big_endian else b"II*\x00") + struct.pack(order + "I", 8)

    return header + struct.pack(order + "H", len(entries)) + b"".join(entries) + b"\x00\x00\x00\x00"


def chunk(kind: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    )


def png_with_exif(picture, block: bytes, after_the_image: bool = False) -> bytes:
    """A png of the picture with an `eXIf` chunk, after the header or just before the end."""
    png = cv2.imencode(".png", picture)[1].tobytes()
    exif = chunk(b"eXIf", block)

    if after_the_image:
        return png[:-12] + exif + png[-12:]

    return png[:33] + exif + png[33:]


def webp_with_exif(picture, block: bytes, prefix: bytes = b"") -> bytes:
    """A lossless webp of the picture in the extended format, with an `EXIF` chunk at the end."""
    encoded = cv2.imencode(".webp", picture, [cv2.IMWRITE_WEBP_QUALITY, 101])[1].tobytes()
    height, width = picture.shape[:2]
    alpha = 0x10 if picture.shape[2] == 4 else 0
    header = (
        b"VP8X"
        + struct.pack("<I", 10)
        + bytes([0x08 | alpha, 0, 0, 0])
        + (width - 1).to_bytes(3, "little")
        + (height - 1).to_bytes(3, "little")
    )
    data = prefix + block
    exif = b"EXIF" + struct.pack("<I", len(data)) + data + (b"\x00" if len(data) % 2 else b"")
    body = b"WEBP" + header + encoded[12:] + exif

    return b"RIFF" + struct.pack("<I", len(body)) + body


def jpeg_with_exif(picture, block: bytes) -> bytes:
    """A jpeg of the picture with an APP1 segment of EXIF right after the start of the image."""
    jpeg = cv2.imencode(".jpg", picture, [cv2.IMWRITE_JPEG_QUALITY, 100])[1].tobytes()
    payload = b"Exif\x00\x00" + block

    return jpeg[:2] + b"\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload + jpeg[2:]


def pattern(width: int = 3, height: int = 2, channels: int = 3):
    """A picture of which every pixel is different (for the small sizes the tests use), so that a
    turn or a mirror is seen."""
    index = numpy.arange(height * width).reshape(height, width)
    picture = numpy.zeros((height, width, channels), numpy.uint8)

    for channel in range(min(channels, 3)):
        picture[:, :, channel] = (10 * index + channel + 1) % 256

    if channels == 4:
        picture[:, :, 3] = 255 - (10 * index) % 256

    return picture


def upright(picture, orientation: int):
    """What the picture must look like after the EXIF orientation is applied, pixel by pixel,
    written out from the table of the standard and not with the calls the code under test uses."""
    height, width = picture.shape[:2]
    size = (height, width) if orientation in (1, 2, 3, 4) else (width, height)
    result = numpy.zeros(size + picture.shape[2:], numpy.uint8)

    for y in range(size[0]):
        for x in range(size[1]):
            source = {
                1: (y, x),
                2: (y, width - 1 - x),
                3: (height - 1 - y, width - 1 - x),
                4: (height - 1 - y, x),
                5: (x, y),
                6: (height - 1 - x, y),
                7: (height - 1 - x, width - 1 - y),
                8: (x, width - 1 - y),
            }[orientation]
            result[y, x] = picture[source]

    return result


class GuardedLock:
    """A lock of the same type as the one it wraps that refuses, at once, to be taken twice by the
    thread that holds it, if the wrapped lock is not a reentrant one.

    A plain lock where a reentrant one is needed would make the test wait forever on its own thread,
    and no `join(timeout=...)` can undo that. Here it becomes an `AssertionError` in the same line.
    """

    def __init__(self, inner):
        self._inner = inner
        self._owner = None
        self._depth = 0

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        """Take the lock; a second take by its owner on a plain lock fails the test."""
        mine = self._owner == threading.get_ident()

        if mine and not self._inner.acquire(blocking=False):
            raise AssertionError("a thread took a lock it already holds: it would wait forever")

        if not mine and not self._inner.acquire(blocking, timeout):
            return False

        self._owner = threading.get_ident()
        self._depth += 1

        return True

    def release(self) -> None:
        """Give the lock back."""
        self._depth -= 1

        if self._depth == 0:
            self._owner = None

        self._inner.release()

    def _is_owned(self) -> bool:
        return self._owner == threading.get_ident()

    def __enter__(self):
        self.acquire()

        return self

    def __exit__(self, *unused):
        self.release()


def fresh_place_locks(test) -> None:
    """Give the test locks of its own, of the same type as the ones of the image storage.

    A test that starts a thread and breaks the lock (a plain lock where a reentrant one is
    needed) leaves a thread stuck with a lock that every player shares: it would hang the tests
    that come next. With locks of its own that thread dies with the test, and the type is still
    the real one, so a change of the type is seen by the test (see `GuardedLock`).
    """
    from application.services import (  # pylint: disable=import-outside-toplevel
        public_image_storage,
    )

    test.enterContext(
        patch.object(
            public_image_storage,
            "PLACE_LOCKS",
            [GuardedLock(type(lock)()) for lock in public_image_storage.PLACE_LOCKS],
        )
    )


def fresh_moderation_places(test) -> None:
    """The same for the places of the moderation: `_slots` and `_admission` of the test are new,
    of the same type and the same size as the real ones."""
    from application.services.image_moderation_service import (  # pylint: disable=C0415
        MAX_CONCURRENT,
        MAX_WAITING,
        ImageModerationService,
    )

    for name, size in (("_slots", MAX_CONCURRENT), ("_admission", MAX_CONCURRENT + MAX_WAITING)):
        test.enterContext(
            patch.object(
                ImageModerationService, name, type(getattr(ImageModerationService, name))(size)
            )
        )


def webp_with_alpha(width: int, height: int, lossless: bool = False) -> bytes:
    """A webp whose left half is opaque and whose right half is see-through: a few kilobytes
    whatever the size, and the decoder gives it back with four channels."""
    picture = numpy.zeros((height, width, 4), numpy.uint8)
    picture[:, :, :3] = (200, 100, 50)
    picture[:, : width // 2, 3] = 255
    picture[:, width // 2 :, 3] = 100

    return cv2.imencode(".webp", picture, [cv2.IMWRITE_WEBP_QUALITY, 101 if lossless else 80])[
        1
    ].tobytes()


def animated_webp(still: bytes, width: int, height: int) -> bytes:
    """An animated webp (`VP8X`, `ANIM`, one `ANMF`) with the frame of a still one, whatever it
    is: lossy with transparency, lossless, or without."""
    frame = still[30:] if still[12:16] == b"VP8X" else still[12:]
    anmf = (
        (0).to_bytes(3, "little") * 2
        + (width - 1).to_bytes(3, "little")
        + (height - 1).to_bytes(3, "little")
        + (100).to_bytes(3, "little")
        + b"\x00"
        + frame
    )
    transparent = cv2.imdecode(numpy.frombuffer(still, numpy.uint8), -1).shape[2] == 4
    flags = 0x02 | (0x10 if transparent else 0)
    chunks = (
        b"VP8X"
        + struct.pack("<I", 10)
        + bytes([flags, 0, 0, 0])
        + (width - 1).to_bytes(3, "little")
        + (height - 1).to_bytes(3, "little")
        + b"ANIM"
        + struct.pack("<I", 6)
        + bytes(6)
        + b"ANMF"
        + struct.pack("<I", len(anmf))
        + anmf
        + (b"\x00" if len(anmf) % 2 else b"")
    )
    body = b"WEBP" + chunks

    return b"RIFF" + struct.pack("<I", len(body)) + body


def forged_jpeg(
    marker: int,
    width: int,
    height: int,
    components: int = 3,
    *,
    comment: bytes = b"",
    scans: tuple = (),
) -> bytes:
    """The start of a jpeg: only a frame header of the marker (0xC0 baseline, 0xC2 progressive,
    0xCA progressive with arithmetic coding) and the size, with the optional `COM` segment before
    it, and after it one empty scan (`SOS` and no coded data) for each count of components in
    `scans`.
    All that the size check reads of a file; it is not a picture the decoder would take."""
    segment = b"\xff\xfe" + struct.pack(">H", 2 + len(comment)) + comment if comment else b""
    frame = (
        bytes([0xFF, marker])
        + struct.pack(">HBHHB", 8 + 3 * components, 8, height, width, components)
        + bytes(3 * components)
    )
    coded = b"".join(
        b"\xff\xda" + struct.pack(">HB", 6 + 2 * count, count) + bytes(2 * count) + b"\x00\x3f\x00"
        for count in scans
    )

    return b"\xff\xd8" + segment + frame + coded + b"\xff\xd9"


@functools.lru_cache(maxsize=4)
def png_rows(width: int, height: int, depth: int = 8) -> bytes:
    """The image data of a png of RGBA in one colour, compressed row by row: a few hundred
    kilobytes whatever the size (kept, the big ones take seconds to make)."""
    row = bytes(1 + width * 4 * depth // 8)
    packer = zlib.compressobj(9)

    return b"".join(packer.compress(row) for _ in range(height)) + packer.flush()


def plain_png(
    width: int, height: int, depth: int = 8, before: bytes = b"", after: bytes = b""
) -> bytes:
    """A png of RGBA that a decoder takes, with the chunks `before` and `after` around its image
    data."""
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, depth, 6, 0, 0, 0))
        + before
        + chunk(b"IDAT", png_rows(width, height, depth))
        + after
        + chunk(b"IEND", b"")
    )


def frame_control(sequence: int, width: int, height: int) -> bytes:
    """The `fcTL` chunk of a frame of an APNG that covers the whole picture."""
    return chunk(b"fcTL", struct.pack(">IIIIIHHBB", sequence, width, height, 0, 0, 1, 10, 0, 0))


def animated_png(width: int, height: int, depth: int = 8, frames: int = 2) -> bytes:
    """An APNG of RGBA: `acTL`, the first frame in the `IDAT` and the next ones in `fdAT`."""
    after = b"".join(
        frame_control(2 * index - 1, width, height)
        + chunk(b"fdAT", struct.pack(">I", 2 * index) + png_rows(width, height, depth))
        for index in range(1, frames)
    )

    return plain_png(
        width,
        height,
        depth,
        before=chunk(b"acTL", struct.pack(">II", frames, 0)) + frame_control(0, width, height),
        after=after,
    )
