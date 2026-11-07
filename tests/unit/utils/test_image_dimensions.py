"""
@module: test_image_dimensions
"""

import struct
from unittest import TestCase

import cv2
import numpy

from utils.image_dimensions import read_dimensions


def encoded(extension: str, width: int, height: int, *params: int) -> bytes:
    """A plain picture of the size, encoded by OpenCV."""
    _, content = cv2.imencode(extension, numpy.full((height, width, 3), 128, numpy.uint8), params)

    return content.tobytes()


class TestReadDimensions(TestCase):
    """The size comes from the header, for each of the three formats"""

    def test_png(self):
        self.assertEqual(read_dimensions(encoded(".png", 300, 200)), (300, 200))

    def test_png_bigger_than_the_decoder_would_take(self):
        self.assertEqual(read_dimensions(encoded(".png", 32000, 2000)), (32000, 2000))

    def test_jpeg(self):
        self.assertEqual(read_dimensions(encoded(".jpg", 300, 200)), (300, 200))

    def test_progressive_jpeg_and_jpeg_with_a_quality(self):
        self.assertEqual(
            read_dimensions(encoded(".jpg", 123, 77, cv2.IMWRITE_JPEG_PROGRESSIVE, 1)), (123, 77)
        )
        self.assertEqual(
            read_dimensions(encoded(".jpg", 123, 77, cv2.IMWRITE_JPEG_QUALITY, 30)), (123, 77)
        )

    def test_jpeg_with_a_segment_before_the_frame(self):
        """An APP segment (EXIF, thumbnail) is skipped by its length, its own size is not read"""
        content = encoded(".jpg", 300, 200)
        exif = b"\xff\xe1" + struct.pack(">H", 2 + 6) + b"Exif\x00\x00"

        self.assertEqual(read_dimensions(content[:2] + exif + content[2:]), (300, 200))

    def test_lossy_webp(self):
        self.assertEqual(read_dimensions(encoded(".webp", 300, 200)), (300, 200))

    def test_lossless_webp(self):
        content = encoded(".webp", 300, 200, cv2.IMWRITE_WEBP_QUALITY, 101)

        self.assertEqual(content[12:16], b"VP8L")
        self.assertEqual(read_dimensions(content), (300, 200))

    def test_extended_webp(self):
        content = (
            b"RIFF\x00\x00\x00\x00WEBPVP8X\x0a\x00\x00\x00"
            + b"\x00\x00\x00\x00"
            + (9999).to_bytes(3, "little")
            + (7).to_bytes(3, "little")
        )

        self.assertEqual(read_dimensions(content), (10000, 8))

    def test_what_is_not_an_image_has_no_size(self):
        for content in (
            b"",
            b"<html></html>",
            b"GIF89a" + b"0" * 64,
            b"\x89PNG\r\n\x1a\n",
            b"\x89PNG\r\n\x1a\n" + b"0" * 64,
            b"\xff\xd8\xff",
            b"\xff\xd8\xff\xe0\x00",
            b"\xff\xd8\xff\xe0\x00\x04\x00\x00\xff\xda",
            b"RIFF\x00\x00\x00\x00WEBP",
            b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"0" * 4,
            b"RIFF\x00\x00\x00\x00WEBPXXXX" + b"0" * 32,
        ):
            with self.subTest(content=content[:24]):
                self.assertIsNone(read_dimensions(content))

    def test_a_jpeg_made_only_of_markers_ends(self):
        self.assertIsNone(read_dimensions(b"\xff\xd8\xff\xff\xff\xff\xff\xff\xff\xff"))
