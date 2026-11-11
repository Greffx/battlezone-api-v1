"""
@module: test_image_moderation_limits

What the moderation of a picture holds the rest of the server to: the size of what it gives back,
the queue to get in, the orientation of the picture and the bits of a png.
"""

# pylint: disable=protected-access
# the decoder, the size check and the flatten of the service are tested on their own

import struct
import threading
import time
import zlib
from unittest import TestCase
from unittest.mock import MagicMock, patch

import cv2
import numpy

from application.services import image_moderation_service
from application.services.image_moderation_service import (
    MAX_CONCURRENT,
    MAX_PIXELS,
    MAX_PIXELS_PROGRESSIVE,
    MAX_STORED_BYTES,
    MAX_WAITING,
    SLOT_WAIT,
    ImageModerationService,
    TooManyPixels,
)
from tests.unit.image_support import (
    animated_png,
    animated_webp,
    chunk,
    forged_jpeg,
    fresh_moderation_places,
    jpeg_with_exif,
    pattern,
    plain_png,
    png_with_exif,
    tiff_block,
    upright,
    webp_with_alpha,
    webp_with_exif,
)
from utils.exceptions.common_exceptions import (
    ExternalServiceException,
    PayloadTooLargeException,
    UnprocessableException,
    UnsupportedMediaTypeException,
)
from utils.image_dimensions import read_bit_depth


# What the front shows for a picture with too many pixels, word for word: the front keeps a copy.
TOO_MANY_PIXELS_MESSAGE = (
    "The image has too many pixels: up to 25 megapixels and 8192 px on the longest side "
    "(16 megapixels in a progressive jpeg, 8 in a png of 16 bits a channel or a webp, "
    "5 in a webp with transparency)."
)


def detector_saying_nothing() -> MagicMock:
    """A model that finds nothing in any picture."""
    detector = MagicMock()
    detector.detect.return_value = []

    return detector


def service() -> ImageModerationService:
    """The moderation with a model that finds nothing."""
    return ImageModerationService(detector=detector_saying_nothing())


def free_places(semaphore) -> int:
    """How many places a semaphore has free, counted by taking them and giving them back."""
    taken = 0

    while semaphore.acquire(blocking=False):
        taken += 1

    for _ in range(taken):
        semaphore.release()

    return taken


def png_header(width: int, height: int, depth: int) -> bytes:
    """The first bytes of a png of the size and the bit depth: all the code reads of it."""
    return (
        b"\x89PNG\r\n\x1a\n"
        + struct.pack(">I", 13)
        + b"IHDR"
        + struct.pack(">II", width, height)
        + bytes([depth, 6, 0, 0, 0])
        + b"\x00" * 4
    )


def noise(width: int = 1000, height: int = 1000):
    """A picture of noise, which no encoder makes small."""
    return numpy.random.default_rng(5).integers(0, 255, (height, width, 3), dtype=numpy.uint8)


def equal_rows(side: int = 1500):
    """A picture of one row of noise repeated: a quick png encoder makes it large, a strong one
    makes it small."""
    row = numpy.random.default_rng(7).integers(0, 255, (1, side, 3), dtype=numpy.uint8)

    return numpy.repeat(row, side, axis=0).copy()


# The qualities each format tries, from the first to the last, written out here and not read from
# the service: a test that reads its own expectation from the code cannot see the code change.
JPEG_LADDER = (95, 85, 75, 60)
WEBP_LADDER = (90, 75, 60, 40)


def as_png(array, compression: int = 9) -> bytes:
    """The picture as a png file that is small to send."""
    return cv2.imencode(".png", array, [cv2.IMWRITE_PNG_COMPRESSION, compression])[1].tobytes()


def attempt_bytes(array, extension: str, flag, value) -> bytes:
    """What the encoder gives for one attempt: the default when the value is None."""
    parameters = [] if value is None else [flag, value]

    return cv2.imencode(extension, array, parameters)[1].tobytes()


class TestTheFileThatIsWrittenHasACeiling(TestCase):
    """A file of a few kilobytes can be written back as 100 MB: what is written is at most 4 MiB"""

    def test_a_file_past_four_mebibytes_is_too_heavy_whatever_the_quality(self):
        """Noise of 16 megapixels is 6.5 MiB as a jpeg in the lowest quality tried"""
        content = cv2.imencode(".jpg", noise(4000, 4000), [cv2.IMWRITE_JPEG_QUALITY, 95])[1]

        self.assertGreater(content.nbytes, MAX_STORED_BYTES)

        with self.assertRaises(PayloadTooLargeException) as caught:
            service().clean(content.tobytes(), "image/jpeg")

        self.assertEqual(caught.exception.reason, "too_heavy")

    def test_a_png_that_the_quickest_encoder_makes_larger_than_the_ceiling_is_written_small(self):
        picture = equal_rows()
        quick = attempt_bytes(picture, ".png", cv2.IMWRITE_PNG_COMPRESSION, None)
        strong = attempt_bytes(picture, ".png", cv2.IMWRITE_PNG_COMPRESSION, 6)

        self.assertGreater(len(quick), MAX_STORED_BYTES)

        cleaned = service().clean(as_png(picture), "image/png")

        self.assertEqual(cleaned, strong)
        self.assertLessEqual(len(cleaned), 100 * 1024)
        decoded = cv2.imdecode(numpy.frombuffer(cleaned, numpy.uint8), cv2.IMREAD_UNCHANGED)
        self.assertTrue(numpy.array_equal(decoded, picture))

    def _check_the_attempts(self, array, extension, content_type, flag, values):
        """With the ceiling at the size of each attempt the file is that attempt, with one byte
        less it is the next one, and past the last it is too heavy"""
        content = as_png(array)
        decoded = cv2.imdecode(numpy.frombuffer(content, numpy.uint8), cv2.IMREAD_UNCHANGED)
        files = [attempt_bytes(decoded, extension, flag, value) for value in values]

        self.assertEqual(sorted(files, key=len, reverse=True), files)
        self.assertEqual(len(set(map(len, files))), len(files))

        for position, expected in enumerate(files):
            with self.subTest(attempt=position, limit="equal"):
                with patch.object(image_moderation_service, "MAX_STORED_BYTES", len(expected)):
                    self.assertEqual(service().clean(content, content_type), expected)

            following = files[position + 1] if position + 1 < len(files) else None

            with self.subTest(attempt=position, limit="one byte less"):
                with patch.object(image_moderation_service, "MAX_STORED_BYTES", len(expected) - 1):
                    if following is None:
                        with self.assertRaises(PayloadTooLargeException) as caught:
                            service().clean(content, content_type)

                        self.assertEqual(caught.exception.status_code, 413)
                        self.assertEqual(caught.exception.reason, "too_heavy")
                        self.assertEqual(
                            caught.exception.error_message, "The image is too heavy once cleaned."
                        )
                    else:
                        self.assertEqual(service().clean(content, content_type), following)

    def test_a_jpeg_falls_to_a_lower_quality_until_it_fits(self):
        self._check_the_attempts(
            noise(), ".jpg", "image/jpeg", cv2.IMWRITE_JPEG_QUALITY, JPEG_LADDER
        )

    def test_a_webp_falls_to_a_lower_quality_until_it_fits(self):
        self._check_the_attempts(
            noise(), ".webp", "image/webp", cv2.IMWRITE_WEBP_QUALITY, WEBP_LADDER
        )

    def test_a_png_is_written_with_compression_6_and_is_too_heavy_if_that_is_big(self):
        self._check_the_attempts(
            equal_rows(800), ".png", "image/png", cv2.IMWRITE_PNG_COMPRESSION, (6,)
        )

    def test_the_quality_that_fits_the_first_time_is_the_only_one_tried(self):
        content = as_png(noise(100, 100))

        with patch("cv2.imencode", wraps=cv2.imencode) as encode:
            service().clean(content, "image/jpeg")

        self.assertEqual(encode.call_count, 1)
        self.assertEqual(encode.call_args.args[2], [cv2.IMWRITE_JPEG_QUALITY, 95])

    def test_a_png_is_encoded_once_with_compression_6_whatever_the_ceiling(self):
        """The 9 took 46 s on a png of noise of 1 bit and the 6 takes 2.6 s: only the 6 is tried"""
        content = as_png(noise(100, 100))

        for ceiling in (MAX_STORED_BYTES, 0):
            with self.subTest(ceiling=ceiling):
                with patch.object(image_moderation_service, "MAX_STORED_BYTES", ceiling):
                    with patch("cv2.imencode", wraps=cv2.imencode) as encode:
                        try:
                            service().clean(content, "image/png")
                        except PayloadTooLargeException:
                            self.assertEqual(ceiling, 0)

                self.assertEqual(
                    [call.args[2] for call in encode.call_args_list],
                    [[cv2.IMWRITE_PNG_COMPRESSION, 6]],
                )

    def test_when_not_even_the_last_attempt_fits_only_the_first_and_the_last_are_tried(self):
        content = as_png(noise(100, 100))

        for content_type, flag, values in (
            ("image/jpeg", cv2.IMWRITE_JPEG_QUALITY, JPEG_LADDER),
            ("image/webp", cv2.IMWRITE_WEBP_QUALITY, WEBP_LADDER),
        ):
            with self.subTest(content_type):
                with patch.object(image_moderation_service, "MAX_STORED_BYTES", 0):
                    with patch("cv2.imencode", wraps=cv2.imencode) as encode:
                        with self.assertRaises(PayloadTooLargeException) as caught:
                            service().clean(content, content_type)

                self.assertEqual(caught.exception.reason, "too_heavy")
                self.assertEqual(
                    [call.args[2] for call in encode.call_args_list],
                    [[flag, values[0]], [flag, values[-1]]],
                )

    def test_when_the_first_attempt_fits_it_is_the_only_one(self):
        content = as_png(noise(100, 100))

        for content_type, flag, value in (
            ("image/jpeg", cv2.IMWRITE_JPEG_QUALITY, 95),
            ("image/webp", cv2.IMWRITE_WEBP_QUALITY, 90),
        ):
            with self.subTest(content_type):
                with patch("cv2.imencode", wraps=cv2.imencode) as encode:
                    service().clean(content, content_type)

                self.assertEqual([call.args[2] for call in encode.call_args_list], [[flag, value]])

    def test_the_highest_quality_that_fits_is_the_one_written_not_the_last_that_does(self):
        """The first and the last are tried, then the ones between from the first: with only the
        third one and the last fitting, the third is the file"""
        content = as_png(noise(300, 300))
        decoded = cv2.imdecode(numpy.frombuffer(content, numpy.uint8), cv2.IMREAD_UNCHANGED)

        for content_type, extension, flag, values in (
            ("image/jpeg", ".jpg", cv2.IMWRITE_JPEG_QUALITY, JPEG_LADDER),
            ("image/webp", ".webp", cv2.IMWRITE_WEBP_QUALITY, WEBP_LADDER),
        ):
            files = [attempt_bytes(decoded, extension, flag, value) for value in values]

            with self.subTest(content_type):
                with patch.object(image_moderation_service, "MAX_STORED_BYTES", len(files[2])):
                    with patch("cv2.imencode", wraps=cv2.imencode) as encode:
                        cleaned = service().clean(content, content_type)

                self.assertEqual(cleaned, files[2])
                self.assertEqual(
                    [call.args[2] for call in encode.call_args_list],
                    [[flag, values[index]] for index in (0, 3, 1, 2)],
                )

    def test_when_only_the_last_attempt_fits_it_is_the_file_and_it_is_not_encoded_again(self):
        content = as_png(noise(300, 300))
        decoded = cv2.imdecode(numpy.frombuffer(content, numpy.uint8), cv2.IMREAD_UNCHANGED)

        for content_type, extension, flag, values in (
            ("image/jpeg", ".jpg", cv2.IMWRITE_JPEG_QUALITY, JPEG_LADDER),
            ("image/webp", ".webp", cv2.IMWRITE_WEBP_QUALITY, WEBP_LADDER),
        ):
            files = [attempt_bytes(decoded, extension, flag, value) for value in values]

            with self.subTest(content_type):
                with patch.object(image_moderation_service, "MAX_STORED_BYTES", len(files[3])):
                    with patch("cv2.imencode", wraps=cv2.imencode) as encode:
                        cleaned = service().clean(content, content_type)

                self.assertEqual(cleaned, files[3])
                self.assertEqual(
                    [call.args[2] for call in encode.call_args_list],
                    [[flag, values[index]] for index in (0, 3, 1, 2)],
                )

    def test_an_encoder_that_gives_nothing_is_a_picture_that_cannot_be_written(self):
        content = as_png(noise(100, 100))

        with patch("cv2.imencode", return_value=(False, None)):
            with self.assertRaises(UnsupportedMediaTypeException) as caught:
                service().clean(content, "image/jpeg")

        self.assertEqual(caught.exception.reason, "invalid_format")

    def test_a_picture_that_is_refused_is_not_encoded_at_all(self):
        detector = MagicMock()
        detector.detect.return_value = [
            {"class": "ANUS_EXPOSED", "score": 0.9, "box": [0, 0, 1, 1]}
        ]
        content = as_png(noise(50, 50))

        with patch("cv2.imencode") as encode:
            with self.assertRaises(UnprocessableException):
                ImageModerationService(detector=detector).clean(content, "image/png")

        encode.assert_not_called()


class TestTheCeilingOfTheFileIsFourMebibytes(TestCase):
    """The file written is at most 4 MiB, to the byte, whatever the format: a fake encoder gives a
    file of the size asked for, so no number is read from the code"""

    def _run(self, content_type: str, size: int):
        with patch("cv2.imencode", return_value=(True, numpy.zeros(size, numpy.uint8))):
            return ImageModerationService._encode(numpy.zeros((4, 4, 3), numpy.uint8), content_type)

    def test_a_file_of_exactly_four_mebibytes_is_written_in_each_format(self):
        for content_type in ("image/jpeg", "image/png", "image/webp"):
            with self.subTest(content_type):
                self.assertEqual(len(self._run(content_type, 4_194_304)), 4_194_304)

    def test_a_file_of_one_byte_more_is_too_heavy_in_each_format(self):
        for content_type in ("image/jpeg", "image/png", "image/webp"):
            with self.subTest(content_type):
                with self.assertRaises(PayloadTooLargeException) as caught:
                    self._run(content_type, 4_194_305)

                self.assertEqual(caught.exception.reason, "too_heavy")


class TestTheQueueToGetIn(TestCase):
    """At most MAX_CONCURRENT work and MAX_WAITING wait; the rest is turned away at once"""

    def test_the_numbers(self):
        self.assertEqual((MAX_CONCURRENT, MAX_WAITING, SLOT_WAIT), (1, 10, 15.0))
        self.assertEqual(free_places(ImageModerationService._admission), 11)
        self.assertEqual(free_places(ImageModerationService._slots), 1)

    def test_when_the_queue_is_full_the_picture_is_turned_away_without_waiting(self):
        admission, slots = MagicMock(), MagicMock()
        admission.acquire.return_value = False
        detector = detector_saying_nothing()

        with patch.object(ImageModerationService, "_admission", admission):
            with patch.object(ImageModerationService, "_slots", slots):
                with self.assertRaises(ExternalServiceException) as caught:
                    ImageModerationService(detector=detector).clean(
                        as_png(noise(50, 50)), "image/png"
                    )

        self.assertEqual(caught.exception.status_code, 503)
        self.assertEqual(caught.exception.reason, "moderation_unavailable")
        admission.acquire.assert_called_once_with(blocking=False)
        admission.release.assert_not_called()
        slots.acquire.assert_not_called()
        detector.detect.assert_not_called()

    def test_a_picture_that_waits_longer_than_the_limit_is_turned_away_and_gives_back_its_place(
        self,
    ):
        slots = MagicMock()
        slots.acquire.return_value = False
        admission = threading.BoundedSemaphore(3)

        with patch.object(ImageModerationService, "_admission", admission):
            with patch.object(ImageModerationService, "_slots", slots):
                with self.assertRaises(ExternalServiceException) as caught:
                    service().clean(as_png(noise(50, 50)), "image/png")

        self.assertEqual(caught.exception.reason, "moderation_unavailable")
        slots.acquire.assert_called_once_with(timeout=SLOT_WAIT)
        slots.release.assert_not_called()
        self.assertEqual(free_places(admission), 3)

    def test_both_places_come_back_after_a_work_and_after_each_kind_of_failure(self):
        admission, slots = threading.BoundedSemaphore(5), threading.BoundedSemaphore(2)
        failing = MagicMock()
        failing.detect.side_effect = RuntimeError("boom")
        good = as_png(noise(50, 50))

        with patch.object(ImageModerationService, "_admission", admission):
            with patch.object(ImageModerationService, "_slots", slots):
                service().clean(good, "image/png")

                with self.assertRaises(ExternalServiceException):
                    ImageModerationService(detector=failing).clean(good, "image/png")

                with self.assertRaises(UnsupportedMediaTypeException):
                    service().clean(png_header(10, 10, 8) + b"0" * 20, "image/png")

        self.assertEqual((free_places(admission), free_places(slots)), (5, 2))

    def test_a_third_picture_waits_for_a_place_and_a_picture_past_the_queue_is_turned_away(self):
        """One place and two in the queue: the first works, the second waits, the third is out"""
        admission, slots = threading.BoundedSemaphore(2), threading.BoundedSemaphore(1)
        inside, release = threading.Event(), threading.Event()
        outcomes = {}

        def hold(unused_picture):
            inside.set()
            release.wait(timeout=20)

            return []

        holder = MagicMock()
        holder.detect.side_effect = hold
        good = as_png(noise(50, 50))

        def run(name, moderation):
            try:
                moderation.clean(good, "image/png")
                outcomes[name] = "ok"
            except ExternalServiceException as error:
                outcomes[name] = error.reason

        with patch.object(ImageModerationService, "_admission", admission):
            with patch.object(ImageModerationService, "_slots", slots):
                with patch.object(image_moderation_service, "SLOT_WAIT", 20):
                    first = threading.Thread(
                        daemon=True,
                        target=run, args=("first", ImageModerationService(detector=holder))
                    )
                    first.start()
                    self.assertTrue(inside.wait(timeout=20))

                    second = threading.Thread(daemon=True, target=run, args=("second", service()))
                    second.start()

                    deadline = time.monotonic() + 20

                    while free_places(admission) != 0:
                        self.assertLess(time.monotonic(), deadline, "the second never waited")
                        threading.Event().wait(0.01)

                    third = threading.Thread(daemon=True, target=run, args=("third", service()))
                    third.start()
                    third.join(timeout=20)

                    self.assertFalse(
                        third.is_alive(), "the third waited instead of being turned away"
                    )
                    self.assertEqual(outcomes, {"third": "moderation_unavailable"})

                    release.set()
                    first.join(timeout=20)
                    self.assertFalse(first.is_alive())
                    second.join(timeout=20)
                    self.assertFalse(second.is_alive())

        self.assertEqual(
            outcomes, {"first": "ok", "second": "ok", "third": "moderation_unavailable"}
        )
        self.assertEqual((free_places(admission), free_places(slots)), (2, 1))

    def test_a_picture_that_waits_for_a_place_that_never_comes_free_is_turned_away(self):
        """Run in a thread: a wait with no limit would be a test that never ends, not a failure"""
        admission, slots = threading.BoundedSemaphore(2), threading.BoundedSemaphore(1)
        slots.acquire()  # pylint: disable=consider-using-with
        outcome = []

        def work():
            try:
                service().clean(as_png(noise(50, 50)), "image/png")
            except ExternalServiceException as error:
                outcome.append(error)

        thread = threading.Thread(daemon=True, target=work)

        try:
            with patch.object(ImageModerationService, "_admission", admission):
                with patch.object(ImageModerationService, "_slots", slots):
                    with patch.object(image_moderation_service, "SLOT_WAIT", 0.05):
                        thread.start()
                        thread.join(timeout=10)

                        self.assertFalse(thread.is_alive(), "the wait for a place has no limit")
        finally:
            slots.release()
            thread.join(timeout=20)

        self.assertEqual(outcome[0].reason, "moderation_unavailable")
        self.assertEqual(free_places(admission), 2)

    def test_the_size_is_refused_before_a_place_in_the_queue_is_taken(self):
        admission, slots = MagicMock(), MagicMock()

        with patch.object(ImageModerationService, "_admission", admission):
            with patch.object(ImageModerationService, "_slots", slots):
                with self.assertRaises(UnsupportedMediaTypeException):
                    service().clean(png_header(30000, 10, 8), "image/png")

        admission.acquire.assert_not_called()
        slots.acquire.assert_not_called()


class TestAPictureIsTurnedUpright(TestCase):
    """The EXIF orientation is applied to a jpeg by the decoder and to a png and a webp here"""

    def test_each_orientation_of_a_png_gives_the_picture_upright_pixel_by_pixel(self):
        for orientation in range(1, 9):
            with self.subTest(orientation=orientation):
                content = png_with_exif(pattern(), tiff_block(orientation))

                decoded = ImageModerationService._decode(content)

                self.assertTrue(numpy.array_equal(decoded, upright(pattern(), orientation)))

    def test_each_orientation_of_a_webp_gives_the_picture_upright_pixel_by_pixel(self):
        for orientation in range(1, 9):
            with self.subTest(orientation=orientation):
                content = webp_with_exif(pattern(), tiff_block(orientation))

                decoded = ImageModerationService._decode(content)

                self.assertTrue(numpy.array_equal(decoded, upright(pattern(), orientation)))

    def test_the_orientation_of_each_one_of_the_eight_is_the_one_of_the_standard(self):
        """Written out for a picture of two rows: the top left corner of each result"""
        picture = numpy.array([[[1], [2], [3]], [[4], [5], [6]]], numpy.uint8)

        # (shape of the result, first row of the result)
        expected = {
            1: ((2, 3), [1, 2, 3]),
            2: ((2, 3), [3, 2, 1]),
            3: ((2, 3), [6, 5, 4]),
            4: ((2, 3), [4, 5, 6]),
            5: ((3, 2), [1, 4]),
            6: ((3, 2), [4, 1]),
            7: ((3, 2), [6, 3]),
            8: ((3, 2), [3, 6]),
        }

        for orientation, (shape, first_row) in expected.items():
            with self.subTest(orientation=orientation):
                turned = ImageModerationService._upright(picture, orientation)

                self.assertEqual(turned.shape[:2], shape)
                self.assertEqual(turned[0, :, 0].tolist(), first_row)
                self.assertTrue(turned.flags["C_CONTIGUOUS"])

    def test_a_picture_that_is_upright_is_the_same_array(self):
        picture = pattern()

        self.assertIs(ImageModerationService._upright(picture, 1), picture)

    def test_the_picture_given_to_the_model_and_the_file_written_are_upright(self):
        detector = detector_saying_nothing()
        content = png_with_exif(pattern(40, 20), tiff_block(6))

        cleaned = ImageModerationService(detector=detector).clean(content, "image/png")

        (seen,), _ = detector.detect.call_args
        written = cv2.imdecode(numpy.frombuffer(cleaned, numpy.uint8), cv2.IMREAD_UNCHANGED)

        self.assertEqual(seen.shape, (40, 20, 3))
        self.assertEqual(written.shape, (40, 20, 3))

    def test_the_transparency_of_a_turned_png_is_kept(self):
        picture = pattern(4, 2, channels=4)
        picture[0, 0, 3] = 0
        content = png_with_exif(picture, tiff_block(6))

        cleaned = service().clean(content, "image/png")
        written = cv2.imdecode(numpy.frombuffer(cleaned, numpy.uint8), cv2.IMREAD_UNCHANGED)

        self.assertEqual(written.shape, (4, 2, 4))
        self.assertEqual(int(written[:, :, 3].min()), 0)
        self.assertTrue(numpy.array_equal(written, upright(picture, 6)))

    def test_a_png_and_a_webp_without_exif_are_not_turned(self):
        for content in (
            cv2.imencode(".png", pattern(40, 20))[1].tobytes(),
            cv2.imencode(".webp", pattern(40, 20), [cv2.IMWRITE_WEBP_QUALITY, 101])[1].tobytes(),
        ):
            self.assertEqual(ImageModerationService._decode(content).shape, (20, 40, 3))

    def test_a_jpeg_with_an_orientation_comes_out_upright_and_a_jpeg_without_one_does_not_move(
        self,
    ):
        picture = numpy.zeros((20, 40, 3), numpy.uint8)
        picture[:, :20] = (0, 0, 255)
        picture[:, 20:] = (255, 0, 0)

        for orientation in range(1, 9):
            with self.subTest(orientation=orientation):
                content = jpeg_with_exif(picture, tiff_block(orientation))

                decoded = ImageModerationService._decode(content)

                self.assertEqual(decoded.shape, (20, 40, 3) if orientation < 5 else (40, 20, 3))

        turned = ImageModerationService._decode(jpeg_with_exif(picture, tiff_block(6)))

        # turned a quarter clockwise, the red left half is the top half
        self.assertGreater(int(turned[5, 10, 2]), 200)
        self.assertGreater(int(turned[35, 10, 0]), 200)

    def test_a_jpeg_is_read_in_colour_and_a_png_and_a_webp_as_they_are(self):
        for content, flag in (
            (cv2.imencode(".jpg", pattern(40, 20))[1].tobytes(), cv2.IMREAD_COLOR),
            (cv2.imencode(".png", pattern(40, 20))[1].tobytes(), cv2.IMREAD_UNCHANGED),
            (cv2.imencode(".webp", pattern(40, 20))[1].tobytes(), cv2.IMREAD_UNCHANGED),
        ):
            with self.subTest(flag=flag):
                with patch("cv2.imdecode", wraps=cv2.imdecode) as decode:
                    ImageModerationService._decode(content)

                self.assertEqual(decode.call_args.args[1], flag)


class TestAPngOfSixteenBits(TestCase):
    """A png of 16 bits needs twice the memory of one of 8: it has less than half the pixels"""

    def test_a_png_of_sixteen_bits_past_eight_megapixels_is_refused_before_it_is_decoded(self):
        for width, height in (
            (5000, 5000),
            (4000, 3250),
            (5001, 2500),
            (4000, 2001),
            (2829, 2829),
            (3163, 3163),
        ):
            with self.subTest(size=(width, height)):
                with patch.object(ImageModerationService, "_decode") as decode:
                    with self.assertRaises(UnsupportedMediaTypeException) as caught:
                        service().clean(png_header(width, height, 16), "image/png")

                self.assertEqual(caught.exception.reason, "too_many_pixels")
                self.assertEqual(caught.exception.status_code, 415)
                decode.assert_not_called()

    def test_up_to_eight_megapixels_in_sixteen_bits_pass_the_header(self):
        for width, height in ((4000, 2000), (2828, 2828), (2000, 4000), (8192, 976)):
            with self.subTest(size=(width, height)):
                ImageModerationService._check_dimensions(png_header(width, height, 16))

    def test_the_same_size_in_eight_bits_passes_up_to_the_whole_limit(self):
        for width, height in ((4000, 3250), (5000, 5000), (5000, 2500)):
            with self.subTest(size=(width, height)):
                ImageModerationService._check_dimensions(png_header(width, height, 8))

        with self.assertRaises(UnsupportedMediaTypeException):
            ImageModerationService._check_dimensions(png_header(5001, 5000, 8))

    def test_a_jpeg_and_a_webp_have_always_eight_bits(self):
        for extension, size in ((".jpg", (4000, 5000)), (".webp", (2828, 2828))):
            content = cv2.imencode(extension, numpy.full((*size, 3), 128, numpy.uint8))[1]

            with self.subTest(extension):
                self.assertEqual(read_bit_depth(content.tobytes()), 8)
                ImageModerationService._check_dimensions(content.tobytes())

    def test_what_the_decoder_made_is_held_to_the_same_limit(self):
        """The header said little; the decoder made 8 megapixels and a row of 16 bits (or 10)"""
        too_big = numpy.zeros((2001, 4000), numpy.uint16)
        fits = numpy.zeros((2000, 4000), numpy.uint16)

        with patch("cv2.imdecode", return_value=too_big):
            with self.assertRaises(TooManyPixels):
                ImageModerationService._decode(b"\x89PNG0000")

        with patch("cv2.imdecode", return_value=fits):
            decoded = ImageModerationService._decode(b"\x89PNG0000")

        self.assertEqual(decoded.dtype, numpy.uint8)
        self.assertEqual(decoded.shape, (2000, 4000, 3))

    def test_thirteen_megapixels_of_eight_bits_are_not_too_many(self):
        with patch("cv2.imdecode", return_value=numpy.zeros((3250, 4000), numpy.uint8)):
            decoded = ImageModerationService._decode(b"\x89PNG0000")

        self.assertEqual(decoded.shape, (3250, 4000, 3))

    def test_a_png_of_sixteen_bits_that_is_small_is_taken_and_comes_out_in_eight(self):
        picture = numpy.full((8, 8, 4), 40000, numpy.uint16)
        picture[0, 0, 3] = 0
        content = cv2.imencode(".png", picture)[1].tobytes()

        cleaned = service().clean(content, "image/png")
        written = cv2.imdecode(numpy.frombuffer(cleaned, numpy.uint8), cv2.IMREAD_UNCHANGED)

        self.assertEqual(written.dtype, numpy.uint8)
        self.assertEqual(written.shape, (8, 8, 4))


def plain_webp(width: int, height: int) -> bytes:
    """A webp of one grey, a few kilobytes whatever its size."""
    flat = numpy.full((height, width, 3), 128, numpy.uint8)

    return cv2.imencode(".webp", flat, [cv2.IMWRITE_WEBP_QUALITY, 50])[1].tobytes()


class TestAWebpHasLessThanAThirdOfTheLimitOfPixels(TestCase):
    """The encoder of a webp takes about 24.5 bytes a pixel: past 8 megapixels a webp alone would
    take more than the 200 MB of a png of 25 megapixels, which the sum of the memory counts on"""

    def test_a_webp_past_eight_megapixels_is_refused_before_it_is_decoded(self):
        for width, height in (
            (2829, 2829),
            (3162, 3162),
            (3163, 3163),
            (3536, 3536),
            (4800, 4800),
            (5000, 5000),
            (4000, 2001),
        ):
            with self.subTest(size=(width, height)):
                with patch.object(ImageModerationService, "_decode") as decode:
                    with self.assertRaises(UnsupportedMediaTypeException) as caught:
                        service().clean(plain_webp(width, height), "image/webp")

                self.assertEqual(caught.exception.reason, "too_many_pixels")
                self.assertEqual(caught.exception.status_code, 415)
                decode.assert_not_called()

    def test_a_webp_up_to_eight_megapixels_passes_the_header(self):
        for width, height in ((2828, 2828), (4000, 2000), (8192, 976)):
            with self.subTest(size=(width, height)):
                ImageModerationService._check_dimensions(plain_webp(width, height))

    def test_a_jpeg_of_20_megapixels_and_a_png_of_25_keep_the_whole_limit(self):
        ImageModerationService._check_dimensions(
            cv2.imencode(".jpg", numpy.full((4000, 5000, 3), 128, numpy.uint8))[1].tobytes()
        )
        ImageModerationService._check_dimensions(png_header(5000, 5000, 8))

    def test_the_message_names_the_webp(self):
        with self.assertRaises(UnsupportedMediaTypeException) as caught:
            service().clean(plain_webp(4800, 4800), "image/webp")

        self.assertEqual(caught.exception.error_message, TOO_MANY_PIXELS_MESSAGE)

    def test_what_the_decoder_made_of_a_webp_is_held_to_the_same_limit(self):
        """The header of the file said little; the decoder made 8 megapixels and a row"""
        content = plain_webp(16, 16)

        with patch("cv2.imdecode", return_value=numpy.zeros((2829, 2829), numpy.uint8)):
            with self.assertRaises(TooManyPixels):
                ImageModerationService._decode(content)

        with patch("cv2.imdecode", return_value=numpy.zeros((2828, 2828), numpy.uint8)):
            self.assertEqual(ImageModerationService._decode(content).shape, (2828, 2828, 3))

    def test_what_the_decoder_made_of_a_jpeg_and_a_png_of_8_bits_keeps_the_whole_limit(self):
        for content in (b"\xff\xd8\xff0000", b"\x89PNG0000"):
            with patch("cv2.imdecode", return_value=numpy.zeros((3536, 3536), numpy.uint8)):
                self.assertEqual(ImageModerationService._decode(content).shape, (3536, 3536, 3))


class TestOnlyOnePictureIsWorkedOnAtATime(TestCase):
    """The memory of the server is closed by the structure: one picture, whatever its format, is
    between the decoder and the end of the encoder in the whole process"""

    def setUp(self):
        fresh_moderation_places(self)

    def test_six_pictures_of_the_three_formats_are_never_inside_together(self):
        lock = threading.Lock()
        window = [0]
        now = {"detector": 0, "encoder": 0}
        most = {"window": 0, "detector": 0, "encoder": 0}
        real_decode = ImageModerationService._decode
        real_encode = ImageModerationService._encode

        def enter(name):
            with lock:
                now[name] += 1
                most[name] = max(most[name], now[name])

        def leave(name):
            with lock:
                now[name] -= 1

        def decode(content):
            with lock:
                window[0] += 1
                most["window"] = max(most["window"], window[0])

            return real_decode(content)

        def encode(picture, content_type):
            try:
                return real_encode(picture, content_type)
            finally:
                with lock:
                    window[0] -= 1

        def detect(unused_picture):
            enter("detector")
            time.sleep(0.05)
            leave("detector")

            return []

        def imencode(*_):
            enter("encoder")
            time.sleep(0.05)
            leave("encoder")

            return True, numpy.zeros(4, numpy.uint8)

        detector = MagicMock()
        detector.detect.side_effect = detect
        picture = pattern(40, 20)
        files = [
            (cv2.imencode(extension, picture)[1].tobytes(), content_type)
            for extension, content_type in (
                (".jpg", "image/jpeg"),
                (".png", "image/png"),
                (".webp", "image/webp"),
            )
        ] * 2
        errors = []

        def work(content, content_type):
            try:
                ImageModerationService(detector=detector).clean(content, content_type)
            except Exception as error:  # pylint: disable=broad-exception-caught
                errors.append(error)

        threads = [threading.Thread(daemon=True, target=work, args=file) for file in files]

        with patch.object(ImageModerationService, "_decode", staticmethod(decode)):
            with patch.object(ImageModerationService, "_encode", staticmethod(encode)):
                with patch("cv2.imencode", side_effect=imencode):
                    for thread in threads:
                        thread.start()

                    for thread in threads:
                        thread.join(timeout=20)
                        self.assertFalse(thread.is_alive())

        self.assertEqual(errors, [])
        self.assertEqual(detector.detect.call_count, 6)
        self.assertEqual(most, {"window": 1, "detector": 1, "encoder": 1})

    def test_the_place_is_free_again_after_each_kind_of_end(self):
        content = cv2.imencode(".webp", pattern(40, 20))[1].tobytes()
        failing = MagicMock()
        failing.detect.side_effect = RuntimeError("boom")
        unsafe = MagicMock()
        unsafe.detect.return_value = [{"class": "ANUS_EXPOSED", "score": 0.9}]

        with patch.object(image_moderation_service, "MAX_STORED_BYTES", 0):
            with self.assertRaises(PayloadTooLargeException):
                service().clean(content, "image/webp")

        with self.assertRaises(UnprocessableException):
            ImageModerationService(detector=unsafe).clean(content, "image/webp")

        with self.assertRaises(ExternalServiceException):
            ImageModerationService(detector=failing).clean(content, "image/webp")

        self.assertEqual(free_places(ImageModerationService._slots), 1)
        self.assertEqual(free_places(ImageModerationService._admission), 11)
        self.assertTrue(service().clean(content, "image/webp").startswith(b"RIFF"))


class TestTheTransparencyIsLaidOverWhiteTheWayItIsMeant(TestCase):
    """The rows laid over white in bands, the almost opaque picture and the rounding"""

    @staticmethod
    def _direct(picture):
        """The same composition in one go, on the whole picture"""
        wide = picture.astype(numpy.uint16)
        alpha = wide[:, :, 3:4]

        return ((wide[:, :, :3] * alpha + 255 * (255 - alpha) + 127) // 255).astype(numpy.uint8)

    def test_a_picture_of_more_rows_than_a_band_and_not_a_multiple_of_it_is_whole(self):
        rows = image_moderation_service.FLATTEN_BAND * 2 + 88
        picture = numpy.random.default_rng(11).integers(0, 255, (rows, 7, 4), dtype=numpy.uint8)

        flat = ImageModerationService._over_white(picture)

        self.assertEqual(rows, 600)
        self.assertEqual(image_moderation_service.FLATTEN_BAND, 256)
        self.assertTrue(numpy.array_equal(flat, self._direct(picture)))

    def test_a_picture_of_exactly_one_band_and_one_of_one_row_more_are_whole(self):
        for rows in (255, 256, 257, 512, 513):
            picture = numpy.random.default_rng(rows).integers(
                0, 255, (rows, 3, 4), dtype=numpy.uint8
            )

            with self.subTest(rows=rows):
                self.assertTrue(
                    numpy.array_equal(
                        ImageModerationService._over_white(picture), self._direct(picture)
                    )
                )

    def test_the_rounding_goes_to_the_nearest_and_not_down(self):
        """A pixel of colour 1 and half opacity is 128 over white (127.5 rounded), not 127"""
        picture = numpy.array([[[1, 1, 1, 128]]], numpy.uint8)

        self.assertEqual(ImageModerationService._over_white(picture).tolist(), [[[128, 128, 128]]])

        picture = numpy.array([[[0, 0, 0, 128]]], numpy.uint8)

        self.assertEqual(ImageModerationService._over_white(picture).tolist(), [[[127, 127, 127]]])

    def test_the_opaque_and_the_invisible_pixel_are_themselves_and_white(self):
        picture = numpy.array([[[10, 20, 30, 255], [10, 20, 30, 0]]], numpy.uint8)

        self.assertEqual(
            ImageModerationService._over_white(picture).tolist(), [[[10, 20, 30], [255, 255, 255]]]
        )

    def test_a_picture_with_the_least_alpha_254_keeps_its_transparency(self):
        for alpha, channels in ((255, 3), (254, 4), (0, 4)):
            picture = numpy.full((20, 20, 4), 90, numpy.uint8)
            picture[:, :, 3] = alpha
            picture[5, 5, 3] = 255

            with self.subTest(alpha=alpha):
                content = cv2.imencode(".png", picture)[1].tobytes()

                self.assertEqual(ImageModerationService._decode(content).shape, (20, 20, channels))

    def test_a_png_with_an_alpha_of_254_comes_out_with_four_channels(self):
        picture = numpy.full((16, 16, 4), 90, numpy.uint8)
        picture[:, :, 3] = 254
        content = cv2.imencode(".png", picture)[1].tobytes()

        written = cv2.imdecode(
            numpy.frombuffer(service().clean(content, "image/png"), numpy.uint8),
            cv2.IMREAD_UNCHANGED,
        )

        self.assertEqual(written.shape, (16, 16, 4))
        self.assertEqual(int(written[:, :, 3].min()), 254)


class TestTheLadderOfQualitiesIsTriedInOrder(TestCase):
    """The attempts of each format, by what the encoder is asked for: the first, the last, then
    the ones between from the first. The fake encoder gives a file of `value * 1000` bytes, so a
    higher quality is a bigger file, and the ceiling decides which of them fit."""

    def _run(self, content_type: str, ceiling: int):
        """The qualities asked for, in order, and the file written (None if too heavy)."""
        asked = []

        def imencode(extension, unused_picture, parameters):
            asked.append((extension, parameters[0], parameters[1]))

            return True, numpy.zeros(parameters[1] * 1000, numpy.uint8)

        with patch.object(image_moderation_service, "MAX_STORED_BYTES", ceiling):
            with patch("cv2.imencode", side_effect=imencode):
                try:
                    written = ImageModerationService._encode(
                        numpy.zeros((4, 4, 3), numpy.uint8), content_type
                    )
                except PayloadTooLargeException as error:
                    self.assertEqual(error.reason, "too_heavy")

                    return asked, None

        return asked, len(written) // 1000

    def _check(self, content_type, extension, flag, cases):
        for ceiling, expected_asked, expected_file in cases:
            with self.subTest(ceiling=ceiling):
                asked, written = self._run(content_type, ceiling)

                self.assertEqual(asked, [(extension, flag, value) for value in expected_asked])
                self.assertEqual(written, expected_file)

    def test_the_jpeg_ladder(self):
        self._check(
            "image/jpeg",
            ".jpg",
            cv2.IMWRITE_JPEG_QUALITY,
            [
                (95_000, [95], 95),
                (94_999, [95, 60, 85], 85),
                (84_999, [95, 60, 85, 75], 75),
                (74_999, [95, 60, 85, 75], 60),
                (60_000, [95, 60, 85, 75], 60),
                (59_999, [95, 60], None),
            ],
        )

    def test_the_webp_ladder(self):
        self._check(
            "image/webp",
            ".webp",
            cv2.IMWRITE_WEBP_QUALITY,
            [
                (90_000, [90], 90),
                (89_999, [90, 40, 75], 75),
                (74_999, [90, 40, 75, 60], 60),
                (59_999, [90, 40, 75, 60], 40),
                (40_000, [90, 40, 75, 60], 40),
                (39_999, [90, 40], None),
            ],
        )

    def test_the_png_has_one_attempt_and_it_is_the_compression_6(self):
        self._check(
            "image/png",
            ".png",
            cv2.IMWRITE_PNG_COMPRESSION,
            [(6_000, [6], 6), (5_999, [6], None)],
        )


def one_bit_noise_png(width: int, height: int) -> bytes:
    """A png of 1 bit grey that is noise: about width * height / 8 bytes, with no dependency."""
    rows = numpy.random.default_rng(3).integers(0, 256, (height, width // 8 + 1), dtype=numpy.uint8)
    rows[:, 0] = 0  # the filter of every row: none

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 1, 0, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows.tobytes(), 1))
        + chunk(b"IEND", b"")
    )


class TestAPngOfNoiseIsNotHeldForAMinute(TestCase):
    """The compression 9 took 46 s on this file of 2 MB, in the one place that works on pictures"""

    def test_a_png_of_noise_of_one_bit_ends_in_seconds_with_a_file_that_fits_or_too_heavy(self):
        content = one_bit_noise_png(4000, 3900)
        self.assertLess(len(content), 2 * 1024 * 1024)

        started = time.process_time()

        try:
            cleaned = service().clean(content, "image/png")
        except PayloadTooLargeException as error:
            self.assertEqual(error.reason, "too_heavy")
        else:
            self.assertLessEqual(len(cleaned), MAX_STORED_BYTES)

        self.assertLess(time.process_time() - started, 20)


class TestAWebpIsToldByItsRiffHeader(TestCase):
    """`WEBP` at the bytes 8 to 12 is a webp only with `RIFF` at the start of the file"""

    @staticmethod
    def _jpeg_with_a_comment_saying_webp() -> bytes:
        jpeg = cv2.imencode(".jpg", numpy.full((4000, 5000, 3), 128, numpy.uint8))[1].tobytes()

        return jpeg[:2] + b"\xff\xfe\x00\x08xxWEBP" + jpeg[2:]

    def test_a_jpeg_of_20_megapixels_whose_comment_says_webp_keeps_the_whole_limit(self):
        content = self._jpeg_with_a_comment_saying_webp()

        self.assertEqual(content[8:12], b"WEBP")
        self.assertEqual(ImageModerationService._pixel_limit(content), MAX_PIXELS)
        ImageModerationService._check_dimensions(content)

    def test_a_webp_still_has_the_limit_of_the_heavy_formats(self):
        self.assertEqual(
            ImageModerationService._pixel_limit(plain_webp(16, 16)),
            ImageModerationService._pixel_limit(png_header(10, 10, 16)),
        )
        self.assertLess(
            ImageModerationService._pixel_limit(plain_webp(16, 16)),
            ImageModerationService._pixel_limit(png_header(10, 10, 8)),
        )


def progressive_jpeg(width: int, height: int) -> bytes:
    """A progressive jpeg of one grey: a few kilobytes whatever its size."""
    flat = numpy.full((height, width, 3), 128, numpy.uint8)

    return cv2.imencode(".jpg", flat, [cv2.IMWRITE_JPEG_PROGRESSIVE, 1])[1].tobytes()


def baseline_jpeg(width: int, height: int) -> bytes:
    """A jpeg of one grey, not progressive."""
    return cv2.imencode(".jpg", numpy.full((height, width, 3), 128, numpy.uint8))[1].tobytes()


def refused_before_the_decoder(
    test, content: bytes, content_type: str, reason: str = "too_many_pixels"
) -> UnsupportedMediaTypeException:
    """The file is a 415 of the reason and neither the decoder nor the model was reached."""
    detector = detector_saying_nothing()

    with patch.object(ImageModerationService, "_decode") as decode:
        with test.assertRaises(UnsupportedMediaTypeException) as caught:
            ImageModerationService(detector=detector).clean(content, content_type)

    test.assertEqual(caught.exception.reason, reason)
    test.assertEqual(caught.exception.status_code, 415)
    decode.assert_not_called()
    detector.detect.assert_not_called()

    return caught.exception


class TestAProgressiveJpegHasSixteenMegapixels(TestCase):
    """The decoder of a progressive jpeg keeps the coefficients of the whole picture: 9 to 12 bytes
    a pixel, and 16 megapixels are the 200 MB of the account. The baseline one keeps its 25"""

    def test_4000_by_4000_passes_and_4001_by_4000_is_refused_before_the_decoder(self):
        ImageModerationService._check_dimensions(progressive_jpeg(4000, 4000))
        refused_before_the_decoder(self, progressive_jpeg(4001, 4000), "image/jpeg")
        refused_before_the_decoder(self, progressive_jpeg(4000, 4001), "image/jpeg")

    def test_the_limit_is_in_the_pixels_and_not_in_the_sides(self):
        for width, height in ((8192, 1953), (2000, 8000), (5000, 3200)):
            with self.subTest(size=(width, height)):
                ImageModerationService._check_dimensions(forged_jpeg(0xC2, width, height))

        for width, height in ((8192, 1954), (2001, 8000), (5000, 3201)):
            with self.subTest(size=(width, height)):
                refused_before_the_decoder(self, forged_jpeg(0xC2, width, height), "image/jpeg")

    def test_a_progressive_jpeg_of_four_components_has_the_same_ceiling(self):
        ImageModerationService._check_dimensions(forged_jpeg(0xC2, 4000, 4000, components=4))
        refused_before_the_decoder(self, forged_jpeg(0xC2, 4001, 4000, components=4), "image/jpeg")

    def test_a_progressive_jpeg_with_arithmetic_coding_has_the_same_ceiling(self):
        ImageModerationService._check_dimensions(forged_jpeg(0xCA, 4000, 4000))
        refused_before_the_decoder(self, forged_jpeg(0xCA, 4001, 4000), "image/jpeg")

    def test_a_baseline_jpeg_keeps_the_whole_limit(self):
        for width, height in ((5000, 5000), (5000, 4000), (6000, 4000)):
            with self.subTest(size=(width, height)):
                ImageModerationService._check_dimensions(baseline_jpeg(width, height))

        for marker in (0xC0, 0xC1):
            ImageModerationService._check_dimensions(forged_jpeg(marker, 5000, 5000))
            ImageModerationService._check_dimensions(forged_jpeg(marker, 5000, 5000, components=4))

        refused_before_the_decoder(self, baseline_jpeg(5001, 5000), "image/jpeg")

    def test_the_phone_photo_of_12_megapixels_passes_in_both_kinds(self):
        for progressive in (False, True):
            maker = progressive_jpeg if progressive else baseline_jpeg

            with self.subTest(progressive=progressive):
                self.assertEqual(service().clean(maker(4000, 3000), "image/jpeg")[:2], b"\xff\xd8")

    def test_the_bytes_of_a_frame_inside_a_comment_do_not_make_a_jpeg_progressive(self):
        """`FF C2` in the body of a `COM` segment of the right length is a comment, not a frame"""
        content = baseline_jpeg(300, 200)
        comment = b"\xff\xfe" + struct.pack(">H", 8) + b"\xff\xc2\xff\xca\x00\x00"

        walked = content[:2] + comment + content[2:]

        self.assertEqual(ImageModerationService._pixel_limit(walked), MAX_PIXELS)
        self.assertEqual(
            ImageModerationService._pixel_limit(
                forged_jpeg(0xC0, 5000, 4000, comment=b"\xff\xc2\xff\xca")
            ),
            MAX_PIXELS,
        )
        self.assertEqual(
            ImageModerationService._pixel_limit(
                forged_jpeg(0xC2, 4000, 4000, comment=b"\xff\xc0")
            ),
            MAX_PIXELS_PROGRESSIVE,
        )

    def test_what_the_decoder_made_is_held_to_the_same_ceiling(self):
        content = progressive_jpeg(16, 16)

        with patch("cv2.imdecode", return_value=numpy.zeros((4001, 4000, 3), numpy.uint8)):
            with self.assertRaises(TooManyPixels):
                ImageModerationService._decode(content)

        with patch("cv2.imdecode", return_value=numpy.zeros((4000, 4000, 3), numpy.uint8)):
            self.assertEqual(ImageModerationService._decode(content).shape, (4000, 4000, 3))


class TestAWebpWithTransparencyHasFiveMegapixels(TestCase):
    """The alpha of a webp is written without loss: 36 to 40 bytes a pixel in the encoder, so 5
    megapixels are the 200 MB of the account. It is the decoder that says whether there is alpha"""

    def _refused_after_the_decoder(self, content: bytes) -> None:
        """A 415 `too_many_pixels` that the decoder gave, with no model and no encoder after it"""
        detector = detector_saying_nothing()

        with patch("cv2.imencode") as encode:
            with self.assertRaises(UnsupportedMediaTypeException) as caught:
                ImageModerationService(detector=detector).clean(content, "image/webp")

        self.assertEqual(caught.exception.reason, "too_many_pixels")
        self.assertEqual(caught.exception.status_code, 415)
        self.assertEqual(caught.exception.error_message, TOO_MANY_PIXELS_MESSAGE)
        detector.detect.assert_not_called()
        encode.assert_not_called()

    def test_2236_by_2236_passes_and_2237_by_2237_is_a_415_without_the_detector_or_the_encoder(
        self,
    ):
        passes = webp_with_alpha(2236, 2236)
        detector = detector_saying_nothing()

        cleaned = ImageModerationService(detector=detector).clean(passes, "image/webp")
        written = cv2.imdecode(numpy.frombuffer(cleaned, numpy.uint8), cv2.IMREAD_UNCHANGED)

        self.assertEqual(written.shape, (2236, 2236, 4))
        detector.detect.assert_called_once()
        self._refused_after_the_decoder(webp_with_alpha(2237, 2237))

    def test_the_edge_is_the_pixels_and_not_the_sides(self):
        """2500 x 2000 are exactly 5,000,000: they pass; one row more does not"""
        self.assertEqual(
            ImageModerationService._decode(webp_with_alpha(2500, 2000)).shape, (2000, 2500, 4)
        )
        self._refused_after_the_decoder(webp_with_alpha(2500, 2001))
        self._refused_after_the_decoder(webp_with_alpha(2001, 2500))

    def test_the_same_size_without_transparency_passes(self):
        for width, height in ((2828, 2828), (4000, 2000)):
            plain = cv2.imencode(
                ".webp",
                numpy.full((height, width, 3), 128, numpy.uint8),
                [cv2.IMWRITE_WEBP_QUALITY, 50],
            )[1].tobytes()

            with self.subTest(size=(width, height)):
                self.assertEqual(ImageModerationService._decode(plain).shape, (height, width, 3))

    def test_an_alpha_that_is_all_opaque_is_not_alpha(self):
        picture = numpy.full((2828, 2828, 4), 255, numpy.uint8)
        picture[:, :, :3] = (10, 20, 30)
        content = cv2.imencode(".webp", picture, [cv2.IMWRITE_WEBP_QUALITY, 90])[1].tobytes()

        self.assertEqual(ImageModerationService._decode(content).shape, (2828, 2828, 3))

    def test_what_the_decoder_made_counts_and_not_the_flag_of_the_header(self):
        """The flag of alpha in the `VP8X` is a hint: with it cleared the decoder gives three
        channels, and that cheap picture passes; the size has no say on the flag"""
        content = bytearray(webp_with_alpha(2828, 2828))

        self.assertEqual(content[12:16], b"VP8X")
        content[20] &= ~0x10

        self.assertEqual(ImageModerationService._decode(bytes(content)).shape, (2828, 2828, 3))

    def test_a_lossless_webp_with_transparency_has_the_same_ceiling(self):
        self.assertEqual(
            ImageModerationService._decode(webp_with_alpha(2236, 2236, lossless=True)).shape,
            (2236, 2236, 4),
        )
        self._refused_after_the_decoder(webp_with_alpha(2828, 2828, lossless=True))

    def test_an_animated_webp_with_transparency_has_the_same_ceiling(self):
        for lossless in (False, True):
            with self.subTest(lossless=lossless):
                still = webp_with_alpha(2236, 2236, lossless)
                self.assertEqual(
                    ImageModerationService._decode(animated_webp(still, 2236, 2236)).shape,
                    (2236, 2236, 4),
                )
                big = webp_with_alpha(2828, 2828, lossless)
                self._refused_after_the_decoder(animated_webp(big, 2828, 2828))

    def test_only_a_webp_has_the_ceiling_of_transparency(self):
        """A png with transparency keeps the 25 megapixels; the check is on what the decoder gave"""
        picture = numpy.zeros((2828, 2828, 4), numpy.uint8)
        picture[:, :1414, 3] = 255
        picture[:, 1414:, 3] = 7

        with patch("cv2.imdecode", return_value=picture):
            self.assertEqual(ImageModerationService._decode(b"\x89PNG0000").shape, (2828, 2828, 4))

        with patch("cv2.imdecode", return_value=picture):
            with self.assertRaises(TooManyPixels):
                ImageModerationService._decode(b"RIFF\x00\x00\x00\x00WEBP0000")

    def test_the_opaque_alpha_is_dropped_before_the_ceiling_is_asked(self):
        webp = b"RIFF\x00\x00\x00\x00WEBP0000"

        with patch("cv2.imdecode", return_value=numpy.zeros((2237, 2237, 4), numpy.uint8)):
            with self.assertRaises(TooManyPixels):
                ImageModerationService._decode(webp)

        with patch("cv2.imdecode", return_value=numpy.full((2237, 2237, 4), 255, numpy.uint8)):
            self.assertEqual(ImageModerationService._decode(webp).shape, (2237, 2237, 3))


# The refusals of `invalid_format` that are new in the 11th amendment, word for word: the front
# shows its own sentence for the reason, these are the ones of the API.
ANIMATED_PNG_MESSAGE = "The image is an animated png, which is not accepted; send a still one."
TOO_MANY_SCANS_MESSAGE = "The image has too many scans."


class TestAnAnimatedPngIsRefused(TestCase):
    """An APNG costs 16 bytes a pixel and the file written loses the animation: it is a 415
    `invalid_format` before the decoder, whatever its size and frames"""

    def test_an_apng_of_25_megapixels_and_one_of_16_bits_are_refused_before_the_decoder(self):
        for content in (animated_png(5000, 5000), animated_png(2828, 2828, depth=16)):
            with self.subTest(size=len(content)):
                refusal = refused_before_the_decoder(self, content, "image/png", "invalid_format")

                self.assertEqual(refusal.error_message, ANIMATED_PNG_MESSAGE)

    def test_an_apng_of_one_frame_is_refused_too(self):
        refusal = refused_before_the_decoder(
            self, animated_png(20, 10, frames=1), "image/png", "invalid_format"
        )

        self.assertEqual(refusal.error_message, ANIMATED_PNG_MESSAGE)

    def test_the_same_pngs_still_pass(self):
        ImageModerationService._check_dimensions(plain_png(5000, 5000))
        ImageModerationService._check_dimensions(plain_png(2828, 2828, depth=16))

    def test_an_acTL_after_the_image_data_or_inside_a_text_is_a_still_png(self):
        control = chunk(b"acTL", struct.pack(">II", 2, 0))
        text = chunk(b"tEXt", b"Comment\x00" + control)

        for content in (plain_png(20, 10, after=control), plain_png(20, 10, before=text)):
            with self.subTest(content=content[33:41]):
                self.assertEqual(service().clean(content, "image/png")[:8], b"\x89PNG\r\n\x1a\n")


class TestAJpegInSeparateScansHasSixteenMegapixels(TestCase):
    """A baseline jpeg whose first scan has fewer components than the frame is decoded keeping the
    coefficients of the whole picture, as a progressive one: the same 16 megapixels"""

    def test_4000_by_4000_passes_and_4001_by_4000_is_refused_before_the_decoder(self):
        for marker in (0xC0, 0xC1):
            for components in (3, 4):
                scans = (1,) * components

                with self.subTest(marker=hex(marker), components=components):
                    ImageModerationService._check_dimensions(
                        forged_jpeg(marker, 4000, 4000, components, scans=scans)
                    )
                    refused_before_the_decoder(
                        self, forged_jpeg(marker, 4001, 4000, components, scans=scans), "image/jpeg"
                    )

    def test_the_components_in_the_first_scan_keep_the_whole_limit(self):
        for components, scans in ((3, (3,)), (4, (4,)), (1, (1,)), (3, (3, 1, 1))):
            for width, height in ((5000, 5000), (5000, 4000)):
                with self.subTest(components=components, scans=scans, size=(width, height)):
                    content = forged_jpeg(0xC0, width, height, components, scans=scans)

                    self.assertEqual(ImageModerationService._pixel_limit(content), MAX_PIXELS)
                    ImageModerationService._check_dimensions(content)

    def test_the_scans_of_a_thumbnail_in_the_exif_of_a_photo_of_24_megapixels_do_not_count(self):
        thumbnail = forged_jpeg(0xC0, 160, 120, 3, scans=(1, 1, 1))
        app1 = b"\xff\xe1" + struct.pack(">H", 2 + len(thumbnail)) + thumbnail
        photo = forged_jpeg(0xC0, 6000, 4000, 3, scans=(3,))

        ImageModerationService._check_dimensions(photo[:2] + app1 + photo[2:])


def scan(components: int = 1, data: bytes = b"") -> bytes:
    """One scan of a jpeg: its `SOS` segment and the coded data after it."""
    return (
        b"\xff\xda"
        + struct.pack(">HB", 6 + 2 * components, components)
        + bytes(2 * components)
        + b"\x00\x3f\x00"
        + data
    )


def jpeg_of_scans(count: int, data: bytes = b"") -> bytes:
    """A progressive jpeg of 4000 by 4000 with `count` scans."""
    return forged_jpeg(0xC2, 4000, 4000)[:-2] + scan(data=data) * count + b"\xff\xd9"


class TestAJpegHasAtMostOneHundredScans(TestCase):
    """The decoder goes over the picture once a scan: 70 thousand scans in 2 MiB held the only
    place for more than 100 s. Past 100 the file is a 415 before the decoder"""

    def test_100_scans_reach_the_decoder_and_101_are_refused_before_it(self):
        with patch.object(
            ImageModerationService, "_decode", return_value=numpy.zeros((16, 16, 3), numpy.uint8)
        ) as decode:
            service().clean(jpeg_of_scans(100), "image/jpeg")

        decode.assert_called_once()

        refusal = refused_before_the_decoder(
            self, jpeg_of_scans(101), "image/jpeg", "invalid_format"
        )

        self.assertEqual(refusal.error_message, TOO_MANY_SCANS_MESSAGE)

    def test_the_101st_scan_past_64_kibibytes_is_refused(self):
        content = jpeg_of_scans(101, bytes(650))

        self.assertGreater(content.rindex(b"\xff\xda"), 64 * 1024)
        refusal = refused_before_the_decoder(self, content, "image/jpeg", "invalid_format")

        self.assertEqual(refusal.error_message, TOO_MANY_SCANS_MESSAGE)

    def test_100_scans_of_the_same_size_reach_the_decoder(self):
        with patch.object(
            ImageModerationService, "_decode", return_value=numpy.zeros((16, 16, 3), numpy.uint8)
        ) as decode:
            service().clean(jpeg_of_scans(100, bytes(650)), "image/jpeg")

        decode.assert_called_once()

    def test_a_file_of_2_mebibytes_of_scans_is_refused_in_less_than_half_a_second(self):
        for count, data in ((70_936, bytes(19)), (10_000, b"")):
            content = jpeg_of_scans(count, data)

            with self.subTest(count=count):
                self.assertLessEqual(len(content), 2 * 1024 * 1024)
                started = time.process_time()
                refused_before_the_decoder(self, content, "image/jpeg", "invalid_format")
                self.assertLess(time.process_time() - started, 0.5)

        self.assertGreater(len(jpeg_of_scans(70_936, bytes(19))), 2_000_000)

    def test_a_progressive_photo_and_a_baseline_one_with_a_thumbnail_pass(self):
        progressive = progressive_jpeg(1200, 900)
        with_thumbnail = jpeg_with_exif(pattern(64, 48), tiff_block(1) + baseline_jpeg(16, 16))

        self.assertGreaterEqual(progressive.count(b"\xff\xda"), 5)
        self.assertEqual(with_thumbnail.count(b"\xff\xda"), 2)

        for content in (progressive, with_thumbnail):
            with self.subTest(scans=content.count(b"\xff\xda")):
                self.assertEqual(service().clean(content, "image/jpeg")[:2], b"\xff\xd8")

    def test_the_bytes_of_a_scan_in_a_png_or_a_webp_do_not_count(self):
        png = plain_png(20, 10, before=chunk(b"tEXt", b"Comment\x00" + b"\xff\xda" * 101))
        webp = webp_with_exif(pattern(), tiff_block(1) + b"\xff\xda" * 101)

        for content in (png, webp):
            with self.subTest(content=content[:4]):
                self.assertGreater(content.count(b"\xff\xda"), 100)
                ImageModerationService._check_dimensions(content)
