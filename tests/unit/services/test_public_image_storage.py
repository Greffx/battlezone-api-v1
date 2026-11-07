"""
@module: test_public_image_storage
"""

import struct
import threading
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock

import cv2
import numpy

from application.services.image_moderation_service import ImageModerationService
from application.services.public_image_storage import (
    ALLOWED_TYPES,
    locate_public_image,
    matches_signature,
    remove_public_images,
    save_public_image,
    store_public_image,
)
from utils.exceptions.common_exceptions import (
    ExternalServiceException,
    PayloadTooLargeException,
    UnprocessableException,
    UnsupportedMediaTypeException,
)

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"0" * 64
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"0" * 64


def picture(extension: str = ".png", width: int = 64, height: int = 64) -> bytes:
    """A plain grey picture, made here."""
    _, encoded = cv2.imencode(extension, numpy.full((height, width, 3), 128, numpy.uint8))

    return encoded.tobytes()


def moderation_saying(*detections: tuple) -> ImageModerationService:
    """The real moderation, with a model that finds the given (class, score) pairs."""
    detector = MagicMock()
    detector.detect.return_value = [
        {"class": name, "score": score, "box": [0, 0, 1, 1]} for name, score in detections
    ]

    return ImageModerationService(detector=detector)


class TestSignatures(TestCase):
    """The first bytes must be the ones of the declared type"""

    def test_each_type_accepts_its_own_bytes_only(self):
        self.assertTrue(matches_signature("image/png", PNG))
        self.assertTrue(matches_signature("image/jpeg", JPEG))
        self.assertTrue(matches_signature("image/webp", WEBP))
        self.assertFalse(matches_signature("image/png", JPEG))
        self.assertFalse(matches_signature("image/jpeg", WEBP))
        self.assertFalse(matches_signature("image/webp", b"RIFF\x00\x00\x00\x00WAVEfmt "))
        self.assertFalse(matches_signature("image/gif", b"GIF89a"))

    def test_the_whole_signature_counts_not_its_first_bytes(self):
        """FF D8 without the third byte is not a JPEG, 89 50 4E without the G is not a PNG"""
        self.assertTrue(matches_signature("image/jpeg", b"\xff\xd8\xff"))
        self.assertFalse(matches_signature("image/jpeg", b"\xff\xd8\x00"))
        self.assertFalse(matches_signature("image/jpeg", b"\xff\xd8"))
        self.assertTrue(matches_signature("image/png", b"\x89PNG"))
        self.assertFalse(matches_signature("image/png", b"\x89PN\x00"))
        self.assertFalse(matches_signature("image/png", b"\x89PN"))

    def test_text_is_not_an_image(self):
        for content_type in ("image/png", "image/jpeg", "image/webp"):
            with self.subTest(content_type):
                self.assertFalse(matches_signature(content_type, b"just some text"))

    def test_a_file_shorter_than_its_signature_is_not_an_image(self):
        self.assertFalse(matches_signature("image/webp", b"RIFF"))
        self.assertFalse(matches_signature("image/png", b""))



class TestSavePublicImage(TestCase):
    """The way the three uploads write a picture"""

    def setUp(self):
        self._temp = TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self._temp.cleanup)
        self.folder = Path(self._temp.name) / "pictures"
        self.moderation = moderation_saying()

    def _save(self, content: bytes, content_type: str, stem: str = "7") -> None:
        save_public_image(self.folder, stem, content, content_type, self.moderation, noun="picture")

    def test_a_picture_is_written_under_the_name_of_the_id_in_the_format_it_came(self):
        for content_type, extension in ALLOWED_TYPES.items():
            with self.subTest(content_type):
                self._save(picture("." + extension), content_type, stem="a" + extension)

                self.assertTrue((self.folder / f"a{extension}.{extension}").is_file())

    def test_what_is_written_is_the_picture_encoded_again_and_nothing_else(self):
        """EXIF with a position, a comment, and a page after the end of the image are not kept"""
        jpeg = picture(".jpg", 80, 60)
        payload = b"Exif\x00\x00GPSMARKER-LAT-LON"
        exif = b"\xff\xe1" + struct.pack(">H", 2 + len(payload)) + payload
        smuggled = jpeg[:2] + exif + jpeg[2:] + b"<html><script>alert(1)</script></html>"

        self._save(smuggled, "image/jpeg")

        stored = (self.folder / "7.jpg").read_bytes()
        self.assertNotIn(b"GPSMARKER", stored)
        self.assertNotIn(b"<html>", stored)
        self.assertEqual(cv2.imdecode(numpy.frombuffer(stored, numpy.uint8), 1).shape[:2], (60, 80))

    def test_a_png_loses_its_text_chunks_and_what_follows_the_end(self):
        png = picture(".png")
        end = png.rindex(b"IEND") - 4
        data = b"Note\x00secret!!"
        text = (
            struct.pack(">I", len(data)) + b"tEXt" + data + struct.pack(">I", zlib.crc32(b"tEXt" + data))
        )
        smuggled = png[:end] + text + png[end:] + b"<script>alert(1)</script>"

        self._save(smuggled, "image/png")

        stored = (self.folder / "7.png").read_bytes()
        self.assertNotIn(b"secret", stored)
        self.assertNotIn(b"<script>", stored)

    def test_the_picture_that_replaces_another_format_removes_it_after_the_new_one_is_there(self):
        self._save(picture(".png"), "image/png")
        self._save(picture(".webp"), "image/webp")

        self.assertEqual(sorted(path.name for path in self.folder.iterdir()), ["7.webp"])

    def test_nothing_is_ever_written_under_a_temporary_name_that_stays(self):
        self._save(picture(".png"), "image/png")

        self.assertEqual([path.name for path in self.folder.glob(".*")], [])

    def test_a_failure_while_writing_leaves_the_previous_picture_and_no_temporary_file(self):
        self._save(picture(".png"), "image/png")
        before = (self.folder / "7.png").read_bytes()

        with self.assertRaises(TypeError):
            store_public_image(self.folder, "7", "png", object())

        self.assertEqual((self.folder / "7.png").read_bytes(), before)
        self.assertEqual([path.name for path in self.folder.iterdir()], ["7.png"])

    def test_twelve_uploads_at_once_to_the_same_place_leave_one_file(self):
        failures = []

        def upload(index: int) -> None:
            try:
                extension = ("png", "jpg", "webp")[index % 3]
                self._save(picture("." + extension, 64 + index, 64), f"image/{'jpeg' if extension == 'jpg' else extension}")
            except Exception as exc:  # pylint: disable=broad-exception-caught
                failures.append(exc)

        threads = [threading.Thread(target=upload, args=(index,)) for index in range(12)]

        for thread in threads:
            thread.start()

        for thread in threads:
            thread.join()

        self.assertEqual(failures, [])
        remaining = sorted(path.name for path in self.folder.iterdir())
        self.assertEqual(len(remaining), 1, remaining)
        self.assertEqual(locate_public_image(self.folder, "7").name, remaining[0])

    def test_a_refused_picture_creates_no_folder_and_keeps_the_previous_one(self):
        refusals = [
            (PNG[:4] + b"0" * 10, "image/png", UnsupportedMediaTypeException),
            (picture(), "image/gif", UnsupportedMediaTypeException),
            (picture() + b"0" * (2 * 1024 * 1024), "image/png", PayloadTooLargeException),
        ]

        for content, content_type, error in refusals:
            with self.subTest(content_type, error=error.__name__):
                with self.assertRaises(error):
                    self._save(content, content_type)

                self.assertFalse(self.folder.exists())

        self.moderation = moderation_saying(("BUTTOCKS_EXPOSED", 0.9))
        with self.assertRaises(UnprocessableException):
            self._save(picture(), "image/png")

        self.assertFalse(self.folder.exists())

        failing = MagicMock()
        failing.detect.side_effect = RuntimeError("down")
        self.moderation = ImageModerationService(detector=failing)
        with self.assertRaises(ExternalServiceException):
            self._save(picture(), "image/png")

        self.assertFalse(self.folder.exists())

    def test_locate_and_remove_work_on_every_format(self):
        store_public_image(self.folder, "9", "webp", b"x")

        self.assertEqual(locate_public_image(self.folder, "9").name, "9.webp")
        self.assertIsNone(locate_public_image(self.folder, "10"))

        remove_public_images(self.folder, "9")

        self.assertIsNone(locate_public_image(self.folder, "9"))
