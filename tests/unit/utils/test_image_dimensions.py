"""
@module: test_image_dimensions
"""

import struct
from unittest import TestCase

import cv2
import numpy

from tests.unit.image_support import (
    animated_png,
    chunk,
    forged_jpeg,
    jpeg_with_exif,
    pattern,
    plain_png,
    png_with_exif,
    tiff_block,
    webp_with_exif,
)
from utils.image_dimensions import (
    is_animated_png,
    keeps_whole_picture,
    read_bit_depth,
    read_dimensions,
    read_orientation,
)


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


class TestReadBitDepth(TestCase):
    """Bits of each channel of a png, from the header"""

    def test_a_png_of_eight_bits_and_one_of_sixteen(self):
        eight = cv2.imencode(".png", numpy.zeros((4, 4, 3), numpy.uint8))[1].tobytes()
        sixteen = cv2.imencode(".png", numpy.zeros((4, 4, 3), numpy.uint16))[1].tobytes()

        self.assertEqual(read_bit_depth(eight), 8)
        self.assertEqual(read_bit_depth(sixteen), 16)

    def test_the_depth_is_the_byte_after_the_size_in_the_header(self):
        header = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", 5, 5)

        for depth in (1, 2, 4, 8, 16):
            self.assertEqual(read_bit_depth(header + bytes([depth, 2, 0, 0, 0])), depth)

    def test_a_jpeg_a_webp_and_what_is_not_a_picture_are_eight(self):
        self.assertEqual(read_bit_depth(encoded(".jpg", 20, 10)), 8)
        self.assertEqual(read_bit_depth(encoded(".webp", 20, 10)), 8)
        self.assertEqual(read_bit_depth(b""), 8)
        self.assertEqual(read_bit_depth(b"text" * 20), 8)

    def test_a_header_cut_before_the_depth_is_eight(self):
        sixteen = cv2.imencode(".png", numpy.zeros((4, 4, 3), numpy.uint16))[1].tobytes()

        self.assertEqual(read_bit_depth(sixteen[:24]), 8)
        self.assertEqual(read_bit_depth(sixteen[:25]), 16)

    def test_a_png_signature_without_the_header_chunk_is_eight(self):
        self.assertEqual(read_bit_depth(b"\x89PNG\r\n\x1a\n" + b"\x00" * 40), 8)

    def test_a_jpeg_and_a_webp_are_eight_even_with_the_png_header_text_where_a_png_has_it(self):
        """`IHDR` at byte 12 and a 16 at byte 24 mean a png of 16 bits only after the signature"""
        tail = b"IHDR" + b"\x00" * 8 + bytes([16])

        self.assertEqual(read_bit_depth(b"\xff\xd8\xff" + b"\x00" * 9 + tail), 8)
        self.assertEqual(read_bit_depth(b"RIFF\x00\x00\x00\x00WEBP" + tail), 8)
        self.assertEqual(read_bit_depth(b"\x89PNG\r\n\x1a\n" + b"\x00" * 4 + tail), 16)


class TestReadOrientation(TestCase):
    """The orientation of the EXIF of a png and of a webp, found by walking the chunks"""

    def test_each_of_the_eight_orientations_in_a_png_and_in_a_webp(self):
        for orientation in range(1, 9):
            with self.subTest(orientation=orientation):
                block = tiff_block(orientation)

                self.assertEqual(read_orientation(png_with_exif(pattern(), block)), orientation)
                self.assertEqual(read_orientation(webp_with_exif(pattern(), block)), orientation)

    def test_the_block_in_either_byte_order(self):
        for big_endian in (False, True):
            with self.subTest(big_endian=big_endian):
                block = tiff_block(6, big_endian=big_endian)

                self.assertEqual(read_orientation(png_with_exif(pattern(), block)), 6)
                self.assertEqual(read_orientation(webp_with_exif(pattern(), block)), 6)

    def test_the_orientation_after_another_tag_of_the_same_directory(self):
        block = tiff_block(8, other_tag_first=True)

        self.assertEqual(read_orientation(png_with_exif(pattern(), block)), 8)

    def test_the_chunk_after_the_image_data_is_found_too(self):
        self.assertEqual(
            read_orientation(png_with_exif(pattern(), tiff_block(3), after_the_image=True)), 3
        )

    def test_a_chunk_after_the_end_of_the_image_is_not_read(self):
        """What comes after `IEND` is not part of the picture: no orientation is taken from it"""
        plain = cv2.imencode(".png", pattern())[1].tobytes()
        trailing = chunk(b"eXIf", tiff_block(6))

        self.assertEqual(read_orientation(plain + trailing), 1)

    def test_a_webp_exif_that_starts_with_the_exif_prefix_is_found(self):
        self.assertEqual(
            read_orientation(webp_with_exif(pattern(), tiff_block(6), prefix=b"Exif\x00\x00")), 6
        )

    def test_a_picture_with_no_exif_is_upright(self):
        self.assertEqual(read_orientation(encoded(".png", 20, 10)), 1)
        self.assertEqual(read_orientation(encoded(".webp", 20, 10)), 1)

    def test_a_jpeg_is_upright_here_because_the_decoder_turns_it_by_itself(self):
        self.assertEqual(
            read_orientation(
                jpeg_with_exif(numpy.full((20, 40, 3), 128, numpy.uint8), tiff_block(6))
            ),
            1,
        )

    def test_a_value_that_is_not_an_orientation_is_upright(self):
        for value in (0, 9, 255):
            with self.subTest(value=value):
                self.assertEqual(read_orientation(png_with_exif(pattern(), tiff_block(value))), 1)

    def test_the_text_exif_inside_another_chunk_is_not_a_chunk(self):
        """The chunks are walked, the file is not searched: a comment that says eXIf is a comment"""
        png = cv2.imencode(".png", pattern())[1].tobytes()
        comment = chunk(b"tEXt", b"key\x00eXIf" + tiff_block(6))

        self.assertIn(b"eXIf", comment)
        self.assertEqual(read_orientation(png[:33] + comment + png[33:]), 1)

    def test_a_block_that_is_not_tiff_or_is_cut_short_is_upright(self):
        for block in (
            b"",
            b"XX*\x00\x08\x00\x00\x00",
            tiff_block(6)[:6],
            tiff_block(6)[:12],
            b"II*\x00\xff\xff\xff\x7f",
        ):
            with self.subTest(block=block[:8]):
                self.assertEqual(read_orientation(png_with_exif(pattern(), block)), 1)
                self.assertEqual(read_orientation(webp_with_exif(pattern(), block)), 1)

    def test_what_is_not_a_picture_is_upright(self):
        self.assertEqual(read_orientation(b""), 1)
        self.assertEqual(read_orientation(b"\x89PNG\r\n\x1a\n"), 1)
        self.assertEqual(read_orientation(b"RIFF\x04\x00\x00\x00WEBP"), 1)
        self.assertEqual(read_orientation(b"hello world" * 10), 1)

    def test_a_webp_chunk_of_odd_size_has_a_byte_of_padding_before_the_next_one(self):
        """RIFF pads a chunk of odd size to even: the EXIF after an `ICCP` of 3 bytes is found"""

        def webp(chunks):
            body = b"WEBP"

            for kind, data in chunks:
                body += kind + struct.pack("<I", len(data)) + data + b"\x00" * (len(data) & 1)

            return b"RIFF" + struct.pack("<I", len(body)) + body

        extended = (b"VP8X", b"\x08\x00\x00\x00" + b"\x00" * 6)

        for kind, size in ((b"ICCP", 3), (b"ICCP", 4), (b"VP8 ", 11), (b"VP8 ", 12)):
            with self.subTest(kind=kind, size=size):
                content = webp([extended, (kind, b"\x00" * size), (b"EXIF", tiff_block(6))])

                self.assertEqual(read_orientation(content), 6)

    def test_a_png_whose_chunks_are_cut_ends_the_walk(self):
        png = png_with_exif(pattern(), tiff_block(6))

        self.assertEqual(read_orientation(png[:40]), 1)


class TestIsProgressiveJpeg(TestCase):
    """A progressive jpeg is the one whose first frame header is a `SOF2` or a `SOF10`"""

    def test_a_progressive_jpeg_is_and_a_baseline_one_is_not(self):
        progressive = encoded(".jpg", 40, 30, cv2.IMWRITE_JPEG_PROGRESSIVE, 1)
        baseline = encoded(".jpg", 40, 30, cv2.IMWRITE_JPEG_PROGRESSIVE, 0)

        self.assertTrue(keeps_whole_picture(progressive))
        self.assertFalse(keeps_whole_picture(encoded(".jpg", 40, 30)))
        self.assertFalse(keeps_whole_picture(baseline))

    def test_each_frame_marker_is_told_apart(self):
        for marker, progressive in (
            (0xC0, False),
            (0xC1, False),
            (0xC2, True),
            (0xC3, False),
            (0xC5, False),
            (0xC9, False),
            (0xCA, True),
            (0xCB, False),
        ):
            for components in (1, 3, 4):
                with self.subTest(marker=hex(marker), components=components):
                    self.assertEqual(
                        keeps_whole_picture(forged_jpeg(marker, 4001, 4000, components)),
                        progressive,
                    )

    def test_the_size_is_still_read_from_a_progressive_frame(self):
        self.assertEqual(read_dimensions(forged_jpeg(0xC2, 4001, 4000)), (4001, 4000))
        self.assertEqual(read_dimensions(forged_jpeg(0xCA, 4001, 4000, components=4)), (4001, 4000))

    def test_the_frame_bytes_inside_a_segment_are_not_a_frame(self):
        content = forged_jpeg(0xC0, 300, 200, comment=b"\xff\xc2\xff\xca")

        self.assertFalse(keeps_whole_picture(content))
        self.assertEqual(read_dimensions(content), (300, 200))
        self.assertTrue(
            keeps_whole_picture(forged_jpeg(0xC2, 300, 200, comment=b"\xff\xc0\xff\xc2"))
        )

    def test_a_progressive_frame_after_the_start_of_the_scan_is_not_read(self):
        content = b"\xff\xd8\xff\xda\x00\x02" + forged_jpeg(0xC2, 300, 200)[2:]

        self.assertFalse(keeps_whole_picture(content))

    def test_a_file_that_does_not_start_as_a_jpeg_is_not_one_whatever_it_has_inside(self):
        """The signature is asked first: a frame header at the place of a jpeg's is not enough"""
        content = b"\x00\x00" + forged_jpeg(0xC2, 300, 200)[2:]

        self.assertEqual(content[2:4], b"\xff\xc2")
        self.assertFalse(keeps_whole_picture(content))
        self.assertTrue(keeps_whole_picture(forged_jpeg(0xC2, 300, 200)))

    def test_the_other_formats_and_a_header_cut_short_are_not(self):
        for content in (
            encoded(".png", 20, 10),
            encoded(".webp", 20, 10),
            b"",
            b"\xff\xd8\xff",
            b"text" * 20,
            forged_jpeg(0xC2, 4001, 4000)[:6],
            forged_jpeg(0xC2, 4001, 4000)[:8],
        ):
            with self.subTest(content=content[:12]):
                self.assertFalse(keeps_whole_picture(content))


class TestKeepsWholePictureInSeparateScans(TestCase):
    """A baseline jpeg whose first scan has fewer components than the frame is decoded as a
    progressive one is: the coefficients of the whole picture are kept (the rule of libjpeg)"""

    def test_one_scan_for_each_component_keeps_the_whole_picture(self):
        for marker in (0xC0, 0xC1):
            for components in (3, 4):
                with self.subTest(marker=hex(marker), components=components):
                    separate = forged_jpeg(marker, 4001, 4000, components, scans=(1,) * components)

                    self.assertTrue(keeps_whole_picture(separate))
                    self.assertEqual(read_dimensions(separate), (4001, 4000))

        self.assertTrue(keeps_whole_picture(forged_jpeg(0xC0, 4000, 4000, 3, scans=(2, 1))))

    def test_all_the_components_in_the_first_scan_do_not(self):
        for components in (1, 3, 4):
            with self.subTest(components=components):
                interleaved = forged_jpeg(0xC0, 5000, 5000, components, scans=(components,))

                self.assertFalse(keeps_whole_picture(interleaved))

        self.assertFalse(keeps_whole_picture(encoded(".jpg", 40, 30)))

    def test_only_the_first_scan_counts(self):
        self.assertFalse(keeps_whole_picture(forged_jpeg(0xC0, 5000, 5000, 3, scans=(3, 1, 1))))
        self.assertTrue(keeps_whole_picture(forged_jpeg(0xC0, 5000, 5000, 3, scans=(1, 3))))

    def test_a_first_scan_with_more_components_than_the_frame_does_not(self):
        """A broken file, the decoder refuses it; it is not a class of its own"""
        self.assertFalse(keeps_whole_picture(forged_jpeg(0xC0, 5000, 5000, 1, scans=(3,))))

    def test_a_progressive_frame_keeps_it_whatever_its_scans(self):
        for scans in ((), (3,), (1, 1, 1)):
            with self.subTest(scans=scans):
                self.assertTrue(keeps_whole_picture(forged_jpeg(0xC2, 4000, 4000, scans=scans)))

    def test_a_baseline_file_that_ends_before_the_count_of_its_first_scan_does_not(self):
        start = forged_jpeg(0xC0, 4001, 4000, 3)[:-2]

        self.assertFalse(keeps_whole_picture(start))
        self.assertFalse(keeps_whole_picture(start + b"\xff\xda\x00\x08"))
        self.assertTrue(keeps_whole_picture(start + b"\xff\xda\x00\x08\x01"))
        self.assertFalse(keeps_whole_picture(start[:13]))

    def test_the_scans_of_a_thumbnail_inside_the_exif_are_not_read(self):
        thumbnail = forged_jpeg(0xC0, 160, 120, 3, scans=(1, 1, 1))
        app1 = b"\xff\xe1" + struct.pack(">H", 2 + len(thumbnail)) + thumbnail
        photo = forged_jpeg(0xC0, 6000, 4000, 3, scans=(3,))

        self.assertTrue(keeps_whole_picture(thumbnail))
        self.assertFalse(keeps_whole_picture(photo[:2] + app1 + photo[2:]))
        self.assertEqual(read_dimensions(photo[:2] + app1 + photo[2:]), (6000, 4000))


class TestIsAnimatedPng(TestCase):
    """An APNG is a png with an `acTL` chunk before its image data"""

    @staticmethod
    def _header() -> bytes:
        return plain_png(20, 10)[:33]

    def test_an_apng_of_two_frames_and_of_one_is(self):
        self.assertTrue(is_animated_png(animated_png(20, 10)))
        self.assertTrue(is_animated_png(animated_png(20, 10, depth=16)))
        self.assertTrue(is_animated_png(animated_png(20, 10, frames=1)))

    def test_the_acTL_alone_before_the_image_data_is_enough(self):
        control = chunk(b"acTL", struct.pack(">II", 1, 0))

        self.assertTrue(is_animated_png(plain_png(20, 10, before=control)))

    def test_a_frame_control_without_the_acTL_is_not(self):
        frame = chunk(b"fcTL", bytes(26))

        self.assertFalse(is_animated_png(plain_png(20, 10, before=frame)))

    def test_a_still_png_is_not(self):
        self.assertFalse(is_animated_png(plain_png(20, 10)))
        self.assertFalse(is_animated_png(encoded(".png", 20, 10)))

    def test_an_acTL_after_the_image_data_or_after_the_end_is_not_read(self):
        control = chunk(b"acTL", struct.pack(">II", 2, 0))

        self.assertFalse(is_animated_png(plain_png(20, 10, after=control)))
        self.assertFalse(is_animated_png(plain_png(20, 10) + control))
        self.assertFalse(is_animated_png(self._header() + chunk(b"IEND", b"") + control))

    def test_the_text_acTL_inside_another_chunk_is_not_a_chunk(self):
        text = chunk(b"tEXt", b"Comment\x00" + chunk(b"acTL", bytes(8)))
        data = self._header() + chunk(b"IDAT", chunk(b"acTL", bytes(8))) + chunk(b"IEND", b"")

        self.assertFalse(is_animated_png(plain_png(20, 10, before=text)))
        self.assertFalse(is_animated_png(data))

    def test_the_walk_ends_where_the_file_does(self):
        """The `acTL` counts once its 8 bytes of header are there; a chunk cut before it ends"""
        named = self._header() + struct.pack(">I", 8) + b"acTL"

        self.assertTrue(is_animated_png(named))
        self.assertFalse(is_animated_png(named[:-1]))
        self.assertFalse(is_animated_png(self._header() + struct.pack(">I", 99) + b"tEXt" + named))

    def test_the_other_formats_are_not(self):
        jpeg = forged_jpeg(0xC0, 20, 10, comment=chunk(b"acTL", bytes(8)))

        for content in (jpeg, encoded(".webp", 20, 10), b"", b"acTL" * 8):
            with self.subTest(content=content[:12]):
                self.assertFalse(is_animated_png(content))
