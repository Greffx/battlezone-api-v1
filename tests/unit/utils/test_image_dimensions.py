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
        content = encoded(".webp", 300, 200, cv2.IMWRITE_WEBP_QUALITY, 80)

        self.assertEqual(content[12:16], b"VP8 ")
        self.assertEqual(read_dimensions(content), (300, 200))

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

    def test_a_png_cut_short_has_no_size_and_is_not_an_error(self):
        content = encoded(".png", 300, 200)

        for size in (0, 8, 12, 16, 20, 23):
            with self.subTest(size=size):
                self.assertIsNone(read_dimensions(content[:size]))

    def test_a_jpeg_with_a_table_before_the_frame_is_read_past_it(self):
        """DHT is a marker with a length, not a frame: the size is in the frame after it"""
        content = encoded(".jpg", 700, 300)
        table = b"\xff\xc4\x00\x05\x00\x00\x00"

        self.assertEqual(read_dimensions(content[:2] + table + content[2:]), (700, 300))

    def test_a_jpeg_wrapped_in_padding_has_no_size_and_the_false_frame_is_not_taken(self):
        """FF 00 is padding to libjpeg, which goes on to the real frame; a walk that jumped the
        wrapped segment would land on the false frame of 16x16 behind the picture"""
        real = bytearray(encoded(".jpg", 256, 256))
        frame = real.index(b"\xff\xc0")
        real[frame + 5 : frame + 9] = struct.pack(">HH", 12000, 12000)
        false_frame = b"\xff\xc0\x00\x0b\x08\x00\x10\x00\x10\x01\x01\x11\x00"
        wrapped = b"\xff\xd8\xff\x00" + struct.pack(">H", len(real)) + bytes(real[2:]) + false_frame

        self.assertEqual(read_dimensions(bytes(real)), (12000, 12000))
        self.assertIsNone(read_dimensions(wrapped))

    def test_a_byte_that_is_not_a_marker_between_segments_has_no_size(self):
        """libjpeg skips a stray byte and decodes the real 3000x3000 picture behind it; a reader
        that stopped at the false frame of 16x16 after it would call it small"""
        real = bytearray(encoded(".jpg", 256, 256))
        frame = real.index(b"\xff\xc0")
        real[frame + 5 : frame + 9] = struct.pack(">HH", 3000, 3000)
        stray_and_false_frame = b"\x00\xc0\x00\x0b\x08\x00\x10\x00\x10\x01\x01\x11\x00"
        content = bytes(real[:2]) + b"\xff\xe0\x00\x02" + stray_and_false_frame + bytes(real[2:])

        self.assertEqual(read_dimensions(bytes(real)), (3000, 3000))
        self.assertIsNone(read_dimensions(content))

    def test_fill_bytes_before_a_marker_are_skipped(self):
        """FF FF is fill to libjpeg: a photo with it is read, not refused"""
        content = encoded(".jpg", 700, 300)

        self.assertEqual(read_dimensions(content[:2] + b"\xff\xff\xff" + content[2:]), (700, 300))

    def test_an_empty_comment_before_the_frame_is_read_around(self):
        content = encoded(".jpg", 700, 300)
        comment = b"\xff\xfe\x00\x02"

        self.assertEqual(read_dimensions(content[:2] + comment + content[2:]), (700, 300))

    def test_a_lossy_webp_takes_14_bits_for_each_side(self):
        """The two high bits of each field are a scale, not part of the size"""
        content = bytearray(encoded(".webp", 300, 200, cv2.IMWRITE_WEBP_QUALITY, 80))
        content[26:30] = struct.pack("<HH", 300 | 0xC000, 200 | 0x8000)

        self.assertEqual(read_dimensions(bytes(content)), (300, 200))

    def test_a_lossy_webp_without_the_start_code_has_no_size(self):
        content = bytearray(encoded(".webp", 300, 200, cv2.IMWRITE_WEBP_QUALITY, 80))
        content[23:26] = b"\x9d\x01\x2b"

        self.assertIsNone(read_dimensions(bytes(content)))

    def test_a_lossless_webp_takes_14_bits_for_each_side(self):
        content = bytearray(encoded(".webp", 300, 200, cv2.IMWRITE_WEBP_QUALITY, 101))
        bits = struct.unpack("<I", content[21:25])[0] | 0xF0000000
        content[21:25] = struct.pack("<I", bits)

        self.assertEqual(read_dimensions(bytes(content)), (300, 200))

    def test_a_lossless_webp_without_its_signature_has_no_size(self):
        content = bytearray(encoded(".webp", 300, 200, cv2.IMWRITE_WEBP_QUALITY, 101))
        content[20] = 0x2E

        self.assertIsNone(read_dimensions(bytes(content)))

    def test_a_jpeg_made_only_of_markers_ends(self):
        self.assertIsNone(read_dimensions(b"\xff\xd8\xff\xff\xff\xff\xff\xff\xff\xff"))
