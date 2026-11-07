"""
@module: image dimensions

Width and height of a jpeg, png or webp read from its header, without decoding it: a file of a
few kilobytes can unpack into gigabytes, so the size has to be known before the decoder runs.
"""

import struct
from typing import Optional

# Markers of a JPEG that start a frame (the size is in them); C4, C8 and CC are not frames.
JPEG_FRAMES = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}
# Markers with no length after them.
JPEG_STANDALONE = frozenset({0x01, *range(0xD0, 0xDA)})
MARKER_START_OF_SCAN = 0xDA


def read_dimensions(content: bytes) -> Optional[tuple[int, int]]:
    """Width and height of an image, from its first bytes.

    Args:
        content (bytes): jpeg, png or webp file
    Returns:
        Optional[tuple[int, int]]: (width, height), None when the header is not one of those
            formats or is cut short
    """
    try:
        if content[:8] == b"\x89PNG\r\n\x1a\n" and content[12:16] == b"IHDR":
            return struct.unpack(">II", content[16:24])

        if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
            return _webp(content)

        if content[:3] == b"\xff\xd8\xff":
            return _jpeg(content)
    except struct.error:
        # A header cut short: the slices are shorter than the format and `unpack` says so. There
        # is no `IndexError` to catch, a slice never raises one and the walk of the jpeg only
        # indexes inside the length it has checked.
        return None

    return None


def _webp(content: bytes) -> Optional[tuple[int, int]]:
    """Size of the first chunk of a webp: lossy (`VP8 `), lossless (`VP8L`) or extended (`VP8X`)."""
    chunk = content[12:16]

    if chunk == b"VP8 " and content[23:26] == b"\x9d\x01\x2a":
        width, height = struct.unpack("<HH", content[26:30])

        return width & 0x3FFF, height & 0x3FFF

    if chunk == b"VP8L" and content[20:21] == b"\x2f":
        bits = struct.unpack("<I", content[21:25])[0]

        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1

    if chunk == b"VP8X":
        return (
            int.from_bytes(content[24:27], "little") + 1,
            int.from_bytes(content[27:30], "little") + 1,
        )

    return None


def _jpeg(content: bytes) -> Optional[tuple[int, int]]:
    """Size in the first frame header of a jpeg, walking the segments from the start."""
    position = 2

    while position + 4 <= len(content):
        if content[position] != 0xFF:
            return None

        marker = content[position + 1]

        if marker == 0xFF:
            position += 1
        elif marker in JPEG_STANDALONE:
            position += 2
        elif marker in JPEG_FRAMES:
            height, width = struct.unpack(">HH", content[position + 5 : position + 9])

            return width, height
        elif marker == MARKER_START_OF_SCAN:
            return None
        elif marker == 0x00:
            # libjpeg reads FF 00 as padding and looks for the next FF; this walk would jump a
            # segment instead and could land on a frame header that is not the one it decodes.
            return None
        else:
            position += 2 + struct.unpack(">H", content[position + 2 : position + 4])[0]

    return None
