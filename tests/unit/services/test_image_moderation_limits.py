"""
@module: test_image_moderation_limits

What the moderation of a picture holds the rest of the server to: the size of what it gives back,
the queue to get in, the orientation of the picture and the bits of a png.
"""

# pylint: disable=protected-access
# the decoder, the size check and the flatten of the service are tested on their own

import struct
import threading
from unittest import TestCase
from unittest.mock import MagicMock, patch

import cv2
import numpy

from application.services import image_moderation_service
from application.services.image_moderation_service import (
    ENCODERS,
    JPEG_QUALITIES,
    MAX_CONCURRENT,
    MAX_PIXELS,
    MAX_PIXELS_16_BIT,
    MAX_STORED_BYTES,
    MAX_WAITING,
    PNG_COMPRESSIONS,
    SLOT_WAIT,
    WEBP_QUALITIES,
    ImageModerationService,
    TooManyPixels,
)
from tests.unit.image_support import (
    jpeg_with_exif,
    pattern,
    png_with_exif,
    tiff_block,
    upright,
    webp_with_exif,
)
from utils.exceptions.common_exceptions import (
    ExternalServiceException,
    PayloadTooLargeException,
    UnprocessableException,
    UnsupportedMediaTypeException,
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


def as_png(array, compression: int = 9) -> bytes:
    """The picture as a png file that is small to send."""
    return cv2.imencode(".png", array, [cv2.IMWRITE_PNG_COMPRESSION, compression])[1].tobytes()


def attempt_bytes(array, extension: str, flag, value) -> bytes:
    """What the encoder gives for one attempt: the default when the value is None."""
    parameters = [] if value is None else [flag, value]

    return cv2.imencode(extension, array, parameters)[1].tobytes()


class TestTheFileThatIsWrittenHasACeiling(TestCase):
    """A file of a few kilobytes can be written back as 100 MB: what is written is at most 4 MiB"""

    def test_the_ceiling_and_the_attempts_of_each_format(self):
        self.assertEqual(MAX_STORED_BYTES, 4 * 1024 * 1024)
        self.assertEqual(JPEG_QUALITIES, (95, 85, 75, 60))
        self.assertEqual(WEBP_QUALITIES, (90, 75, 60, 40))
        self.assertEqual(PNG_COMPRESSIONS, (None, 9))
        self.assertEqual(
            ENCODERS,
            {
                "image/jpeg": (".jpg", "IMWRITE_JPEG_QUALITY", JPEG_QUALITIES),
                "image/png": (".png", "IMWRITE_PNG_COMPRESSION", PNG_COMPRESSIONS),
                "image/webp": (".webp", "IMWRITE_WEBP_QUALITY", WEBP_QUALITIES),
            },
        )

    def test_a_png_that_the_quick_encoder_makes_larger_than_the_ceiling_is_written_small(self):
        picture = equal_rows()
        quick = attempt_bytes(picture, ".png", cv2.IMWRITE_PNG_COMPRESSION, None)
        strong = attempt_bytes(picture, ".png", cv2.IMWRITE_PNG_COMPRESSION, 9)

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
            noise(), ".jpg", "image/jpeg", cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITIES
        )

    def test_a_webp_falls_to_a_lower_quality_until_it_fits(self):
        self._check_the_attempts(
            noise(), ".webp", "image/webp", cv2.IMWRITE_WEBP_QUALITY, WEBP_QUALITIES
        )

    def test_a_png_falls_to_the_strong_compression_and_then_is_too_heavy(self):
        self._check_the_attempts(
            equal_rows(800), ".png", "image/png", cv2.IMWRITE_PNG_COMPRESSION, PNG_COMPRESSIONS
        )

    def test_the_quality_that_fits_the_first_time_is_the_only_one_tried(self):
        content = as_png(noise(100, 100))

        with patch("cv2.imencode", wraps=cv2.imencode) as encode:
            service().clean(content, "image/jpeg")

        self.assertEqual(encode.call_count, 1)
        self.assertEqual(encode.call_args.args[2], [cv2.IMWRITE_JPEG_QUALITY, 95])

    def test_the_last_quality_is_the_one_asked_when_all_the_others_were_too_big(self):
        content = as_png(noise(100, 100))

        with patch.object(image_moderation_service, "MAX_STORED_BYTES", 0):
            with patch("cv2.imencode", wraps=cv2.imencode) as encode:
                with self.assertRaises(PayloadTooLargeException):
                    service().clean(content, "image/webp")

        self.assertEqual(
            [call.args[2] for call in encode.call_args_list],
            [[cv2.IMWRITE_WEBP_QUALITY, value] for value in WEBP_QUALITIES],
        )

    def test_a_png_is_tried_with_the_default_and_then_with_the_strongest_compression(self):
        content = as_png(noise(100, 100))

        with patch.object(image_moderation_service, "MAX_STORED_BYTES", 0):
            with patch("cv2.imencode", wraps=cv2.imencode) as encode:
                with self.assertRaises(PayloadTooLargeException):
                    service().clean(content, "image/png")

        self.assertEqual(
            [call.args[2] for call in encode.call_args_list],
            [[], [cv2.IMWRITE_PNG_COMPRESSION, 9]],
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


class TestTheQueueToGetIn(TestCase):
    """At most MAX_CONCURRENT work and MAX_WAITING wait; the rest is turned away at once"""

    def test_the_numbers(self):
        self.assertEqual((MAX_CONCURRENT, MAX_WAITING, SLOT_WAIT), (2, 10, 15.0))
        self.assertEqual(free_places(ImageModerationService._admission), 12)
        self.assertEqual(free_places(ImageModerationService._slots), 2)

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
                        target=run, args=("first", ImageModerationService(detector=holder))
                    )
                    first.start()
                    self.assertTrue(inside.wait(timeout=20))

                    second = threading.Thread(target=run, args=("second", service()))
                    second.start()

                    while free_places(admission) != 0:
                        threading.Event().wait(0.01)

                    third = threading.Thread(target=run, args=("third", service()))
                    third.start()
                    third.join(timeout=20)

                    self.assertFalse(
                        third.is_alive(), "the third waited instead of being turned away"
                    )
                    self.assertEqual(outcomes, {"third": "moderation_unavailable"})

                    release.set()
                    first.join()
                    second.join()

        self.assertEqual(
            outcomes, {"first": "ok", "second": "ok", "third": "moderation_unavailable"}
        )
        self.assertEqual((free_places(admission), free_places(slots)), (2, 1))

    def test_a_picture_that_waits_for_a_place_that_never_comes_free_is_turned_away(self):
        admission, slots = threading.BoundedSemaphore(2), threading.BoundedSemaphore(1)
        slots.acquire()  # pylint: disable=consider-using-with

        with patch.object(ImageModerationService, "_admission", admission):
            with patch.object(ImageModerationService, "_slots", slots):
                with patch.object(image_moderation_service, "SLOT_WAIT", 0.05):
                    with self.assertRaises(ExternalServiceException) as caught:
                        service().clean(as_png(noise(50, 50)), "image/png")

        self.assertEqual(caught.exception.reason, "moderation_unavailable")
        self.assertEqual(free_places(admission), 2)
        slots.release()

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
    """A png of 16 bits needs twice the memory of one of 8: it has half the pixels"""

    def test_the_limit_is_half_of_the_pixels(self):
        self.assertEqual(MAX_PIXELS_16_BIT, MAX_PIXELS // 2)
        self.assertEqual(MAX_PIXELS_16_BIT, 12_500_000)

    def test_a_png_of_sixteen_bits_past_half_the_pixels_is_refused_before_it_is_decoded(self):
        for width, height in ((5000, 5000), (4000, 3250), (5001, 2500)):
            with self.subTest(size=(width, height)):
                with patch.object(ImageModerationService, "_decode") as decode:
                    with self.assertRaises(UnsupportedMediaTypeException) as caught:
                        service().clean(png_header(width, height, 16), "image/png")

                self.assertEqual(caught.exception.reason, "too_many_pixels")
                self.assertEqual(caught.exception.status_code, 415)
                decode.assert_not_called()

    def test_twelve_megapixels_and_the_half_of_the_limit_in_sixteen_bits_pass_the_header(self):
        for width, height in ((4000, 3000), (5000, 2500)):
            with self.subTest(size=(width, height)):
                ImageModerationService._check_dimensions(png_header(width, height, 16))

    def test_the_same_size_in_eight_bits_passes_up_to_the_whole_limit(self):
        for width, height in ((4000, 3250), (5000, 5000), (5000, 2500)):
            with self.subTest(size=(width, height)):
                ImageModerationService._check_dimensions(png_header(width, height, 8))

        with self.assertRaises(UnsupportedMediaTypeException):
            ImageModerationService._check_dimensions(png_header(5001, 5000, 8))

    def test_a_jpeg_and_a_webp_have_always_eight_bits(self):
        for extension in (".jpg", ".webp"):
            content = cv2.imencode(extension, numpy.full((4000, 5000, 3), 128, numpy.uint8))[1]

            with self.subTest(extension):
                ImageModerationService._check_dimensions(content.tobytes())

    def test_what_the_decoder_made_is_held_to_the_same_limit(self):
        """The header said little; the decoder made 13 megapixels of 16 bits (or 12 of them)"""
        too_big = numpy.zeros((3250, 4000), numpy.uint16)
        fits = numpy.zeros((3000, 4000), numpy.uint16)

        with patch("cv2.imdecode", return_value=too_big):
            with self.assertRaises(TooManyPixels):
                ImageModerationService._decode(b"\x89PNG0000")

        with patch("cv2.imdecode", return_value=fits):
            decoded = ImageModerationService._decode(b"\x89PNG0000")

        self.assertEqual(decoded.dtype, numpy.uint8)
        self.assertEqual(decoded.shape, (3000, 4000, 3))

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
