"""
@module: test_public_image_storage
"""

import os
import struct
import threading
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch

import cv2
import numpy

from application.services import public_image_storage
from application.services.image_moderation_service import ImageModerationService
from application.services.public_image_storage import (
    ALLOWED_TYPES,
    BUSY_ATTEMPTS,
    PLACE_LOCKS,
    READ_ATTEMPTS,
    read_public_image,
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


def lock_is_held():
    """Whether this thread holds one of the locks of the places"""
    return any(lock._is_owned() for lock in PLACE_LOCKS)  # pylint: disable=protected-access


class TestAtomicWrite(TestCase):
    """The new picture arrives in one step, and the old one is never missing in between"""

    def setUp(self):
        self._temp = TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self._temp.cleanup)
        self.folder = Path(self._temp.name) / "pictures"
        self.folder.mkdir()
        (self.folder / "7.png").write_bytes(b"OLD")
        (self.folder / "7.jpg").write_bytes(b"OTHER")

    def test_when_the_new_file_replaces_the_old_one_the_old_is_there_the_new_is_complete_beside_it(self):
        seen = {}
        real_replace = os.replace

        def spy(source, destination):
            seen["old"] = (self.folder / "7.png").read_bytes()
            seen["other_format_still_there"] = (self.folder / "7.jpg").exists()
            seen["temporary"] = [path.name for path in self.folder.glob(".7.*.tmp")]
            seen["complete"] = Path(source).read_bytes()
            seen["locked"] = lock_is_held()
            real_replace(source, destination)

        with patch.object(public_image_storage.os, "replace", spy):
            store_public_image(self.folder, "7", "png", b"NEW")

        self.assertEqual(seen["old"], b"OLD")
        self.assertTrue(seen["other_format_still_there"])
        self.assertEqual(len(seen["temporary"]), 1)
        self.assertEqual(seen["complete"], b"NEW")
        self.assertTrue(seen["locked"])
        self.assertEqual(sorted(path.name for path in self.folder.iterdir()), ["7.png"])
        self.assertEqual((self.folder / "7.png").read_bytes(), b"NEW")

    def test_when_the_replace_fails_the_old_picture_is_whole_and_no_temporary_file_is_left(self):
        with patch.object(public_image_storage.os, "replace", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                store_public_image(self.folder, "7", "png", b"NEW")

        self.assertEqual((self.folder / "7.png").read_bytes(), b"OLD")
        self.assertEqual((self.folder / "7.jpg").read_bytes(), b"OTHER")
        self.assertEqual(sorted(path.name for path in self.folder.iterdir()), ["7.jpg", "7.png"])

    def test_the_other_formats_are_removed_after_the_new_file_is_in_place_and_under_the_lock(self):
        order = []
        real_replace = os.replace
        real_remove = public_image_storage.remove_public_images

        def replace(source, destination):
            order.append(("replace", lock_is_held()))
            real_replace(source, destination)

        def remove(folder, stem, keep=None):
            order.append(("remove", lock_is_held(), (self.folder / "7.png").read_bytes()))
            real_remove(folder, stem, keep=keep)

        with patch.object(public_image_storage.os, "replace", replace):
            with patch.object(public_image_storage, "remove_public_images", remove):
                store_public_image(self.folder, "7", "png", b"NEW")

        self.assertEqual(order, [("replace", True), ("remove", True, b"NEW")])

    def test_the_removal_is_left_to_the_caller_when_asked_and_nothing_else_is_touched(self):
        store_public_image(self.folder, "7", "png", b"NEW", remove_others=False)

        self.assertEqual(sorted(path.name for path in self.folder.iterdir()), ["7.jpg", "7.png"])

    def test_a_file_in_use_is_tried_again_on_windows_and_not_on_linux(self):
        calls = []

        def busy_twice(*_):
            calls.append(1)

            if len(calls) < 3:
                raise PermissionError("in use")

        with patch.object(public_image_storage, "IS_WINDOWS", True):
            with patch.object(public_image_storage.time, "sleep") as sleep:
                with patch.object(public_image_storage.os, "replace", busy_twice):
                    store_public_image(self.folder, "9", "png", b"NEW")

        self.assertEqual(len(calls), 3)
        self.assertEqual(sleep.call_count, 2)

        calls.clear()

        with patch.object(public_image_storage, "IS_WINDOWS", False):
            with patch.object(public_image_storage.os, "replace", side_effect=PermissionError):
                with self.assertRaises(PermissionError):
                    store_public_image(self.folder, "9", "png", b"NEW")

    def test_a_file_that_stays_in_use_is_tried_five_times_and_then_the_error_comes(self):
        attempts = []

        def always_busy(*_):
            attempts.append(1)
            raise PermissionError("in use")

        with patch.object(public_image_storage, "IS_WINDOWS", True):
            with patch.object(public_image_storage.time, "sleep"):
                with patch.object(public_image_storage.os, "replace", always_busy):
                    with self.assertRaises(PermissionError):
                        store_public_image(self.folder, "9", "png", b"NEW")

        self.assertEqual(len(attempts), BUSY_ATTEMPTS)
        self.assertEqual(BUSY_ATTEMPTS, 5)

    def test_the_removal_of_a_file_in_use_is_tried_again_too(self):
        real_unlink = Path.unlink
        failures = []

        def unlink(path, missing_ok=False):
            if path.name == "7.jpg" and not failures:
                failures.append(1)
                raise PermissionError("in use")

            return real_unlink(path, missing_ok=missing_ok)

        with patch.object(public_image_storage, "IS_WINDOWS", True):
            with patch.object(public_image_storage.time, "sleep"):
                with patch.object(Path, "unlink", unlink):
                    store_public_image(self.folder, "7", "png", b"NEW")

        self.assertFalse((self.folder / "7.jpg").exists())

    def test_the_replace_and_the_removal_of_twelve_uploads_are_each_made_under_the_lock(self):
        held = []
        real_replace = os.replace
        real_remove = public_image_storage.remove_public_images

        def replace(source, destination):
            held.append(lock_is_held())
            real_replace(source, destination)

        def remove(folder, stem, keep=None):
            held.append(lock_is_held())
            real_remove(folder, stem, keep=keep)

        def upload(index):
            extension = ("png", "jpg", "webp")[index % 3]
            store_public_image(self.folder, "7", extension, b"x" * (index + 1))

        with patch.object(public_image_storage.os, "replace", replace):
            with patch.object(public_image_storage, "remove_public_images", remove):
                threads = [threading.Thread(target=upload, args=(index,)) for index in range(12)]

                for thread in threads:
                    thread.start()

                for thread in threads:
                    thread.join()

        self.assertEqual(len(held), 24)
        self.assertTrue(all(held))
        self.assertEqual(len(list(self.folder.iterdir())), 1)

    def test_a_folder_that_does_not_exist_with_parents_that_do_not_either_is_made(self):
        deep = Path(self._temp.name) / "media" / "players"

        store_public_image(deep, "1", "png", b"x")

        self.assertEqual((deep / "1.png").read_bytes(), b"x")


class TestReadPublicImage(TestCase):
    """The bytes are read in the handler, from the file that is there at that moment"""

    def setUp(self):
        self._temp = TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self._temp.cleanup)
        self.folder = Path(self._temp.name)

    def test_the_bytes_and_the_media_type_of_each_format(self):
        for extension, media_type in (("jpg", "image/jpeg"), ("png", "image/png"), ("webp", "image/webp")):
            with self.subTest(extension):
                (self.folder / f"{extension}.{extension}").write_bytes(extension.encode())

                self.assertEqual(
                    read_public_image(self.folder, extension), (extension.encode(), media_type)
                )

    def test_there_is_nothing_to_read_when_there_is_no_picture(self):
        self.assertIsNone(read_public_image(self.folder, "7"))

    def test_a_folder_with_the_name_of_the_file_is_not_a_picture(self):
        (self.folder / "7.png").mkdir()

        self.assertIsNone(locate_public_image(self.folder, "7"))
        self.assertIsNone(read_public_image(self.folder, "7"))

    def test_a_file_swapped_between_the_search_and_the_opening_is_searched_again(self):
        (self.folder / "7.png").write_bytes(b"PNG")
        real_read = Path.read_bytes
        calls = []

        def read(path):
            calls.append(path.name)

            if path.name == "7.png":
                path.unlink()
                (self.folder / "7.jpg").write_bytes(b"JPG")

            return real_read(path)

        with patch.object(Path, "read_bytes", read):
            self.assertEqual(read_public_image(self.folder, "7"), (b"JPG", "image/jpeg"))

        self.assertEqual(calls, ["7.png", "7.jpg"])

    def test_a_file_that_keeps_disappearing_is_given_up_after_three_tries(self):
        (self.folder / "7.png").write_bytes(b"PNG")
        calls = []

        def vanish(path):
            calls.append(1)
            raise FileNotFoundError(path)

        with patch.object(Path, "read_bytes", vanish):
            self.assertIsNone(read_public_image(self.folder, "7"))

        self.assertEqual(len(calls), READ_ATTEMPTS)
        self.assertEqual(READ_ATTEMPTS, 3)


class TestWhatIsWritten(TestCase):
    """The file on the disk is the picture encoded in the format of its name"""

    def setUp(self):
        self._temp = TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self._temp.cleanup)
        self.folder = Path(self._temp.name) / "pictures"
        self.moderation = moderation_saying()

    def _noise(self, extension):
        noise = numpy.random.default_rng(3).integers(0, 255, (180, 240, 3), dtype=numpy.uint8)
        _, encoded = cv2.imencode(extension, noise)

        return encoded.tobytes(), noise

    def test_each_name_holds_the_bytes_of_its_own_format(self):
        for content_type, extension, signature in (
            ("image/jpeg", "jpg", b"\xff\xd8\xff"),
            ("image/png", "png", b"\x89PNG"),
            ("image/webp", "webp", b"RIFF"),
        ):
            with self.subTest(extension):
                content, _ = self._noise("." + extension)

                save_public_image(self.folder, "1", content, content_type, self.moderation, noun="picture")

                self.assertEqual((self.folder / f"1.{extension}").read_bytes()[:4][: len(signature)], signature)

    def test_the_quality_of_the_jpeg_and_of_the_webp_is_the_one_chosen(self):
        """The same pixels written with the quality 95 and 90: the same file, byte for byte"""
        content, noise = self._noise(".png")
        decoded = cv2.imdecode(numpy.frombuffer(content, numpy.uint8), cv2.IMREAD_UNCHANGED)

        for content_type, extension, flag, quality in (
            ("image/jpeg", ".jpg", cv2.IMWRITE_JPEG_QUALITY, 95),
            ("image/webp", ".webp", cv2.IMWRITE_WEBP_QUALITY, 90),
        ):
            with self.subTest(extension):
                cleaned = self.moderation.clean(content, content_type)
                expected = cv2.imencode(extension, decoded, [flag, quality])[1].tobytes()

                self.assertEqual(cleaned, expected)

                # and not the quality next to it
                for other in (quality - 45, 100):
                    worse = cv2.imencode(extension, decoded, [flag, other])[1].tobytes()
                    self.assertNotEqual(cleaned, worse)

    def test_the_png_is_written_with_no_parameter_of_its_own(self):
        content, _ = self._noise(".png")
        decoded = cv2.imdecode(numpy.frombuffer(content, numpy.uint8), cv2.IMREAD_UNCHANGED)

        self.assertEqual(
            self.moderation.clean(content, "image/png"), cv2.imencode(".png", decoded)[1].tobytes()
        )
