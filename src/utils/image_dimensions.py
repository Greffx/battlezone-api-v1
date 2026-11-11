"""
@module: image dimensions

Width and height of a jpeg, png or webp read from its header, without decoding it: a file of a
few kilobytes can unpack into gigabytes, so the size has to be known before the decoder runs. The
bit depth of a png and the orientation of the EXIF of a png and a webp are read the same way.
"""

import struct
from typing import Iterator, Optional

# Markers of a JPEG that start a frame (the size is in them); C4, C8 and CC are not frames.
JPEG_FRAMES = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}
# Markers with no length after them.
JPEG_STANDALONE = frozenset({0x01, *range(0xD0, 0xDA)})
MARKER_START_OF_SCAN = 0xDA
# The frames of a progressive jpeg (SOF2, and SOF10 with arithmetic coding): the decoder keeps the
# coefficients of the whole picture before it makes the pixels.
JPEG_PROGRESSIVE_FRAMES = frozenset({0xC2, 0xCA})

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
JPEG_SIGNATURE = b"\xff\xd8\xff"
# The tag of the orientation in the EXIF, and the orientations there are (1 is upright).
EXIF_ORIENTATION_TAG = 0x0112
ORIENTATIONS = range(1, 9)
UPRIGHT = 1
EXIF_PREFIX = b"Exif\x00\x00"


def read_dimensions(content: bytes) -> Optional[tuple[int, int]]:
    """Width and height of an image, from its first bytes.

    Args:
        content (bytes): jpeg, png or webp file
    Returns:
        Optional[tuple[int, int]]: (width, height), None when the header is not one of those
            formats or is cut short
    """
    try:
        if content[:8] == PNG_SIGNATURE and content[12:16] == b"IHDR":
            return struct.unpack(">II", content[16:24])

        if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
            return _webp(content)

        if content[:3] == JPEG_SIGNATURE:
            return _jpeg(content)
    except struct.error:
        # A header cut short: the slices are shorter than the format and `unpack` says so. There
        # is no `IndexError` to catch, a slice never raises one and the walk of the jpeg only
        # indexes inside the length it has checked.
        return None

    return None


def keeps_whole_picture(content: bytes) -> bool:
    """Whether the decoder keeps the coefficients of the whole picture of a jpeg before it makes
    the pixels: a progressive frame (`SOF2`, `SOF10`), or a first scan with fewer components than
    the frame (the components come in separate scans), which is the rule of libjpeg. The frame and
    the scan are found by walking the segments (the bytes `FF C2` or `FF DA` inside a comment or a
    thumbnail are not one).

    Args:
        content (bytes): jpeg, png or webp file
    Returns:
        bool: True for those jpegs; False for the other jpegs, for one that ends before its first
            scan (unless the frame is progressive), for the other formats and for a header cut
            short
    """
    if content[:3] != JPEG_SIGNATURE:
        return False

    # The marker and the count of components of the first frame (none and 0 before it).
    frame, components = None, 0

    try:
        for marker, position in _jpeg_segments(content):
            if marker in JPEG_FRAMES and frame is None:
                frame, components = marker, content[position + 9]
            elif marker == MARKER_START_OF_SCAN:
                return frame in JPEG_PROGRESSIVE_FRAMES or content[position + 4] < components
    except IndexError:
        # The walk reads 4 bytes of each segment; the count of components is past them.
        return False

    return frame in JPEG_PROGRESSIVE_FRAMES


def is_animated_png(content: bytes) -> bool:
    """Whether a png is an animated one: an `acTL` chunk before the first `IDAT`, found by walking
    the chunks by their length (the text `acTL` inside the data of another chunk is not one).

    Args:
        content (bytes): jpeg, png or webp file
    Returns:
        bool: True for a png with an `acTL` of any number of frames; False for a still png, an
            `acTL` after the image data, the other formats and a chunk header cut short
    """
    if content[:8] != PNG_SIGNATURE:
        return False

    position = 8

    while position + 8 <= len(content):
        length, kind = struct.unpack(">I4s", content[position : position + 8])

        if kind == b"acTL":
            return True

        if kind in (b"IDAT", b"IEND"):
            return False

        position += 12 + length

    return False


def read_bit_depth(content: bytes) -> int:
    """Bits of each channel of a png, from its header; 8 for the other formats (a jpeg and a
    webp have no more than that).

    Args:
        content (bytes): jpeg, png or webp file
    Returns:
        int: the bit depth of the `IHDR` of a png, 8 when it is not one or the header is cut short
    """
    if content[:8] == PNG_SIGNATURE and content[12:16] == b"IHDR" and len(content) > 24:
        return content[24]

    return 8


def read_orientation(content: bytes) -> int:
    """Orientation of the EXIF of a png (chunk `eXIf`) or of a webp (chunk `EXIF`), found by
    walking the chunks and not by searching for the text.

    Args:
        content (bytes): jpeg, png or webp file
    Returns:
        int: 1 to 8, as the EXIF numbers them; 1 (upright) when there is none, it is not valid or
            the file is a jpeg (the decoder turns a jpeg by itself)
    """
    try:
        if content[:8] == PNG_SIGNATURE:
            return _png_orientation(content)

        if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
            return _webp_orientation(content)
    except struct.error:
        return UPRIGHT

    return UPRIGHT


def _png_orientation(content: bytes) -> int:
    """The orientation in the `eXIf` chunk of a png, walking the chunks up to the end."""
    position = 8

    while position + 8 <= len(content):
        length, kind = struct.unpack(">I4s", content[position : position + 8])

        if kind == b"eXIf":
            return _tiff_orientation(content[position + 8 : position + 8 + length])

        if kind == b"IEND":
            break

        position += 12 + length

    return UPRIGHT


def _webp_orientation(content: bytes) -> int:
    """The orientation in the `EXIF` chunk of a webp, walking the chunks up to the end."""
    position = 12

    while position + 8 <= len(content):
        kind, length = struct.unpack("<4sI", content[position : position + 8])

        if kind == b"EXIF":
            data = content[position + 8 : position + 8 + length]

            if data.startswith(EXIF_PREFIX):
                data = data[len(EXIF_PREFIX) :]

            return _tiff_orientation(data)

        position += 8 + length + (length & 1)

    return UPRIGHT


def _tiff_orientation(data: bytes) -> int:
    """The orientation in the first directory of a TIFF block (the body of the EXIF)."""
    if data[:4] == b"II*\x00":
        order = "<"
    elif data[:4] == b"MM\x00*":
        order = ">"
    else:
        return UPRIGHT

    offset = struct.unpack(order + "I", data[4:8])[0]
    count = struct.unpack(order + "H", data[offset : offset + 2])[0]

    for entry in range(count):
        start = offset + 2 + 12 * entry
        tag, _, _, value = struct.unpack(order + "HHIH", data[start : start + 10])

        if tag == EXIF_ORIENTATION_TAG:
            return value if value in ORIENTATIONS else UPRIGHT

    return UPRIGHT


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
    """Size in the first frame header of a jpeg."""
    frame = _jpeg_frame(content)

    return None if frame is None else frame[1:]


def _jpeg_frame(content: bytes) -> Optional[tuple[int, int, int]]:
    """Marker, width and height of the first frame header of a jpeg (none after the first scan)."""
    for marker, position in _jpeg_segments(content):
        if marker in JPEG_FRAMES:
            height, width = struct.unpack(">HH", content[position + 5 : position + 9])

            return marker, width, height

    return None


def _jpeg_segments(content: bytes) -> Iterator[tuple[int, int]]:
    """Marker and position of each segment of a jpeg that has a length, walking from the start up
    to the first scan, which is the last one given: what follows it is the coded picture."""
    position = 2

    while position + 4 <= len(content):
        if content[position] != 0xFF:
            return

        marker = content[position + 1]

        if marker == 0xFF:
            position += 1
        elif marker in JPEG_STANDALONE:
            position += 2
        elif marker == 0x00:
            # libjpeg reads FF 00 as padding and looks for the next FF; this walk would jump a
            # segment instead and could land on a frame header that is not the one it decodes.
            return
        else:
            yield marker, position

            if marker == MARKER_START_OF_SCAN:
                return

            position += 2 + struct.unpack(">H", content[position + 2 : position + 4])[0]
