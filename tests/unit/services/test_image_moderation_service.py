"""
@module: test_image_moderation_service
"""

# pylint: disable=protected-access
# the semaphores and the decoder of the service are tested on their own

import importlib.util
import struct
import threading
import time
from unittest import TestCase, skipUnless
from unittest.mock import MagicMock, patch

import cv2
import numpy

from application.services.image_moderation_service import (
    DETECTION_SIDE,
    MAX_CONCURRENT,
    MAX_PIXELS,
    MAX_SIDE,
    UNSAFE_CLASSES,
    UNSAFE_SCORE,
    ImageModerationService,
)
from utils.exceptions.common_exceptions import (
    ExternalServiceException,
    UnprocessableException,
    UnsupportedMediaTypeException,
)


def picture(extension: str = ".png", width: int = 64, height: int = 64) -> bytes:
    """A plain grey picture, made here: no real photo is kept in the repository."""
    _, encoded = cv2.imencode(extension, numpy.full((height, width, 3), 128, numpy.uint8))

    return encoded.tobytes()


def detector_saying(*detections: tuple[str, float]) -> MagicMock:
    """A detector that finds the given (class, score) pairs in any picture."""
    detector = MagicMock()
    detector.detect.return_value = [
        {"class": name, "score": score, "box": [0, 0, 1, 1]} for name, score in detections
    ]

    return detector


class TestImageModerationService(TestCase):
    """The decision on the detections, with the model replaced by a mock"""

    def test_a_picture_with_nothing_found_passes(self):
        ImageModerationService(detector=detector_saying()).clean(picture(), "image/png")

    def test_each_refused_class_refuses_the_picture(self):
        self.assertEqual(
            UNSAFE_CLASSES,
            {
                "FEMALE_GENITALIA_EXPOSED",
                "MALE_GENITALIA_EXPOSED",
                "ANUS_EXPOSED",
                "FEMALE_BREAST_EXPOSED",
                "BUTTOCKS_EXPOSED",
            },
        )

        for name in UNSAFE_CLASSES:
            with self.subTest(name):
                sut = ImageModerationService(detector=detector_saying((name, 0.9)))

                with self.assertRaises(UnprocessableException) as caught:
                    sut.clean(picture(), "image/png")

                self.assertEqual(caught.exception.status_code, 422)
                self.assertEqual(caught.exception.reason, "unsafe_image")
                self.assertEqual(
                    caught.exception.error_message, "The image looks like adult content."
                )

    def test_the_covered_classes_the_face_the_feet_and_the_armpits_do_not_refuse(self):
        harmless = (
            "FEMALE_GENITALIA_COVERED",
            "FEMALE_BREAST_COVERED",
            "BUTTOCKS_COVERED",
            "ANUS_COVERED",
            "MALE_BREAST_EXPOSED",
            "BELLY_EXPOSED",
            "BELLY_COVERED",
            "FACE_FEMALE",
            "FACE_MALE",
            "FEET_EXPOSED",
            "FEET_COVERED",
            "ARMPITS_EXPOSED",
            "ARMPITS_COVERED",
        )

        ImageModerationService(
            detector=detector_saying(*((name, 0.99) for name in harmless))
        ).clean(picture(), "image/png")

    def test_the_score_of_the_threshold_refuses_and_the_one_below_does_not(self):
        self.assertEqual(UNSAFE_SCORE, 0.5)

        ImageModerationService(detector=detector_saying(("BUTTOCKS_EXPOSED", 0.49))).clean(
            picture(), "image/png"
        )

        with self.assertRaises(UnprocessableException):
            ImageModerationService(detector=detector_saying(("BUTTOCKS_EXPOSED", 0.50))).clean(
                picture(), "image/png"
            )

    def test_one_refused_detection_among_harmless_ones_is_enough(self):
        sut = ImageModerationService(
            detector=detector_saying(
                ("FACE_FEMALE", 0.95), ("ANUS_EXPOSED", 0.3), ("FEMALE_BREAST_EXPOSED", 0.6)
            )
        )

        self.assertEqual(
            sut.find_unsafe(picture()),
            {"class": "FEMALE_BREAST_EXPOSED", "score": 0.6, "box": [0, 0, 1, 1]},
        )

    def test_the_detector_is_given_the_decoded_picture_in_every_format(self):
        for extension in (".png", ".jpg", ".webp"):
            with self.subTest(extension):
                detector = detector_saying()

                ImageModerationService(detector=detector).clean(picture(extension), "image/png")

                (decoded,), _ = detector.detect.call_args
                self.assertEqual(decoded.shape, (64, 64, 3))

    def test_bytes_that_do_not_decode_are_415_and_the_model_is_not_asked(self):
        detector = detector_saying()

        with self.assertRaises(UnsupportedMediaTypeException) as caught:
            ImageModerationService(detector=detector).clean(
                b"\x89PNG\r\n\x1a\n" + b"0" * 64, "image/png"
            )

        self.assertEqual(caught.exception.status_code, 415)
        self.assertEqual(caught.exception.reason, "invalid_format")
        detector.detect.assert_not_called()

    def test_a_file_with_a_good_header_and_broken_data_is_415_and_the_model_is_not_asked(self):
        detector = detector_saying()

        with self.assertRaises(UnsupportedMediaTypeException) as caught:
            ImageModerationService(detector=detector).clean(
                picture(width=300, height=300)[:80], "image/png"
            )

        self.assertEqual(caught.exception.reason, "invalid_format")
        detector.detect.assert_not_called()

    def test_a_picture_too_big_for_its_header_is_415_before_it_is_decoded(self):
        """Real pictures: a thin strip, a big one, one pixel too many; the decoder is not reached"""
        too_big = {
            "30000x1000": (30000, 1000),
            "32000x2000": (32000, 2000),
            "10000x8000, with cv2 imported before": (10000, 8000),
            "one pixel past the longest side": (MAX_SIDE + 1, 100),
            "one pixel past the longest side, tall": (100, MAX_SIDE + 1),
            "past the side but under the area": (9000, 500),
            "the side at the limit and the area past it": (8192, 8192),
            "under the side and past the area": (8000, 8000),
            "one pixel past the area": (5001, 5000),
        }

        for label, (width, height) in too_big.items():
            # A webp is at most 16383 px on a side, so the biggest strips only exist as png and jpg.
            extensions = (".png", ".jpg") + ((".webp",) if max(width, height) <= 16383 else ())

            for extension in extensions:
                with self.subTest(label, extension=extension):
                    content = picture(extension, width, height)
                    detector = detector_saying()

                    # A spy, not an error raised in the decoder: the service turns any error of
                    # the decoder into the same 415, so only a call that did not happen proves it.
                    with patch.object(ImageModerationService, "_decode") as decode:
                        with self.assertRaises(UnsupportedMediaTypeException) as caught:
                            ImageModerationService(detector=detector).clean(content, "image/png")

                    self.assertEqual(caught.exception.reason, "too_many_pixels")
                    decode.assert_not_called()
                    detector.detect.assert_not_called()

    def test_a_jpeg_that_lies_about_its_size_is_415_without_being_decoded(self):
        """A real frame of 12000x12000 behind a padding byte, and a false frame of 16x16 after it
        for a reader that jumps the wrong way (1115 bytes took the process from 145 to 965 MB)"""
        real = bytearray(picture(".jpg", 256, 256))
        frame = real.index(b"\xff\xc0")
        real[frame + 5 : frame + 9] = struct.pack(">HH", 12000, 12000)
        false_frame = b"\xff\xc0\x00\x0b\x08\x00\x10\x00\x10\x01\x01\x11\x00"
        crafted = b"\xff\xd8\xff\x00" + struct.pack(">H", len(real)) + bytes(real[2:]) + false_frame
        detector = detector_saying()

        with patch.object(ImageModerationService, "_decode") as decode:
            with self.assertRaises(UnsupportedMediaTypeException) as caught:
                ImageModerationService(detector=detector).clean(crafted, "image/png")

        self.assertEqual(caught.exception.reason, "invalid_format")
        decode.assert_not_called()
        detector.detect.assert_not_called()

    def test_what_the_decoder_made_is_held_to_the_limit_too(self):
        """Whatever the reader of the header misses never reaches the model: the real `_decode`,
        a small file whose header is fine, and a decoder that answers with a bigger picture"""
        for label, shape in {
            "past the longest side, tall": (MAX_SIDE + 1, 10, 3),
            "past the longest side, wide": (10, MAX_SIDE + 1, 3),
            "past the area, side within the limit": (5000, 5001, 3),
        }.items():
            with self.subTest(label):
                detector = detector_saying()

                with patch("cv2.imdecode", return_value=numpy.zeros(shape, numpy.uint8)):
                    with self.assertRaises(UnsupportedMediaTypeException) as caught:
                        ImageModerationService(detector=detector).clean(picture(), "image/png")

                self.assertEqual(caught.exception.reason, "too_many_pixels")
                detector.detect.assert_not_called()

    def test_what_the_decoder_made_on_the_limits_is_taken(self):
        for shape in ((5000, 5000, 3), (3051, MAX_SIDE, 3)):
            with self.subTest(shape=shape):
                detector = detector_saying()

                with patch("cv2.imdecode", return_value=numpy.zeros(shape, numpy.uint8)):
                    ImageModerationService(detector=detector).clean(picture(), "image/png")

                detector.detect.assert_called_once()

    def test_a_picture_on_the_limits_goes_through(self):
        self.assertEqual((MAX_SIDE, MAX_PIXELS), (8192, 25_000_000))

        for width, height in ((5000, 5000), (MAX_SIDE, 3051), (MAX_SIDE, 1), (1, 1)):
            with self.subTest(width=width, height=height):
                ImageModerationService(detector=detector_saying()).clean(
                    picture(".png", width, height), "image/png"
                )

    def test_a_big_picture_is_shrunk_to_the_detection_side_before_the_model(self):
        for width, height, expected in (
            (3000, 2000, (683, 1024)),
            (2000, 3000, (1024, 683)),
            (8000, 100, (13, 1024)),
            (1024, 1024, (1024, 1024)),
            (800, 600, (600, 800)),
        ):
            with self.subTest(width=width, height=height):
                detector = detector_saying()

                ImageModerationService(detector=detector).clean(
                    picture(".png", width, height), "image/png"
                )

                (shrunk,), _ = detector.detect.call_args
                self.assertEqual(shrunk.shape[:2], expected)
                self.assertLessEqual(max(shrunk.shape[:2]), DETECTION_SIDE)

    def test_no_more_than_the_limit_of_pictures_are_worked_on_at_once(self):
        working, most = [0], [0]
        lock = threading.Lock()

        def slow_detect(unused_picture):
            with lock:
                working[0] += 1
                most[0] = max(most[0], working[0])

            time.sleep(0.05)

            with lock:
                working[0] -= 1

            return []

        detector = MagicMock()
        detector.detect.side_effect = slow_detect
        content = picture()
        threads = [
            threading.Thread(
                daemon=True,
                target=ImageModerationService(detector=detector).clean, args=(content, "image/png")
            )
            for _ in range(MAX_CONCURRENT * 3)
        ]

        for thread in threads:
            thread.start()

        for thread in threads:
            thread.join(timeout=20)
            self.assertFalse(thread.is_alive())

        self.assertEqual(detector.detect.call_count, MAX_CONCURRENT * 3)
        self.assertEqual(most[0], MAX_CONCURRENT)

    def test_the_size_is_refused_before_a_place_of_the_semaphore_is_taken(self):
        """A picture too big for its header does not wait behind the others to be refused"""
        slots, admission = MagicMock(), MagicMock()

        with patch.object(ImageModerationService, "_slots", slots):
            with patch.object(ImageModerationService, "_admission", admission):
                with self.assertRaises(UnsupportedMediaTypeException) as caught:
                    ImageModerationService(detector=detector_saying()).clean(
                        picture(".png", MAX_SIDE + 1, 10), "image/png"
                    )

        self.assertEqual(caught.exception.reason, "too_many_pixels")
        slots.acquire.assert_not_called()
        admission.acquire.assert_not_called()

    def test_two_pictures_are_worked_on_together_and_the_third_waits(self):
        """The limit is two, not one and not three, and no clock decides it: the second arrives
        while the first is still inside, and then no place is left to take, so the third waits"""
        self.assertEqual(MAX_CONCURRENT, 2)
        inside = threading.Semaphore(0)
        release = threading.Event()

        def hold(unused_picture):
            inside.release()
            release.wait(timeout=10)

            return []

        detector = MagicMock()
        detector.detect.side_effect = hold
        content = picture()
        threads = [
            threading.Thread(
                daemon=True,
                target=ImageModerationService(detector=detector).clean, args=(content, "image/png")
            )
            for _ in range(MAX_CONCURRENT + 1)
        ]

        try:
            for thread in threads:
                thread.start()

            for _ in range(MAX_CONCURRENT):
                self.assertTrue(inside.acquire(timeout=10))  # pylint: disable=consider-using-with

            # three are inside; the fourth is waiting for a place, so none is free
            # pylint: disable-next=consider-using-with
            self.assertFalse(ImageModerationService._slots.acquire(blocking=False))
        finally:
            release.set()

            for thread in threads:
                thread.join(timeout=20)
                self.assertFalse(thread.is_alive())

        self.assertEqual(detector.detect.call_count, MAX_CONCURRENT + 1)

    def test_two_pictures_are_never_decoded_at_the_same_time(self):
        """The decoder holds a second copy of the picture while it works: one at a time"""
        decoding = []
        most = []
        guard = threading.Lock()
        real_decode = ImageModerationService._decode

        def watched(content):
            with guard:
                decoding.append(1)
                most.append(len(decoding))

            try:
                threading.Event().wait(0.05)

                return real_decode(content)
            finally:
                with guard:
                    decoding.pop()

        content = picture()
        threads = [
            threading.Thread(
                daemon=True,
                target=ImageModerationService(detector=detector_saying()).clean,
                args=(content, "image/png"),
            )
            for _ in range(MAX_CONCURRENT * 2)
        ]

        with patch.object(ImageModerationService, "_decode", staticmethod(watched)):
            for thread in threads:
                thread.start()

            for thread in threads:
                thread.join(timeout=20)
                self.assertFalse(thread.is_alive())

        self.assertEqual(len(most), MAX_CONCURRENT * 2)
        self.assertEqual(max(most), 1)

    def test_a_picture_that_fails_to_decode_gives_the_decoding_place_back(self):
        service = ImageModerationService(detector=detector_saying())

        with self.assertRaises(UnsupportedMediaTypeException):
            service.clean(b"\x89PNG" + b"0" * 40, "image/png")

        # pylint: disable-next=consider-using-with
        self.assertTrue(ImageModerationService._decoding.acquire(blocking=False))
        ImageModerationService._decoding.release()

    def test_the_shrinking_of_the_picture_averages_the_pixels(self):
        with patch("cv2.resize", wraps=cv2.resize) as resize:
            ImageModerationService(detector=detector_saying()).clean(
                picture(".png", 3000, 2000), "image/png"
            )

        resize.assert_called_once()
        self.assertEqual(resize.call_args.kwargs["interpolation"], cv2.INTER_AREA)

    def test_the_picture_is_given_back_encoded_in_the_format_it_came(self):
        for content_type, signature in (
            ("image/png", b"\x89PNG"),
            ("image/jpeg", b"\xff\xd8\xff"),
            ("image/webp", b"RIFF"),
        ):
            with self.subTest(content_type):
                cleaned = ImageModerationService(detector=detector_saying()).clean(
                    picture(".png", 80, 60), content_type
                )

                self.assertEqual(cleaned[: len(signature)], signature)
                self.assertEqual(
                    cv2.imdecode(numpy.frombuffer(cleaned, numpy.uint8), 1).shape[:2], (60, 80)
                )

    def test_an_unsafe_picture_is_not_encoded(self):
        content = picture()

        with patch("cv2.imencode") as encode:
            with self.assertRaises(UnprocessableException):
                ImageModerationService(detector=detector_saying(("ANUS_EXPOSED", 0.9))).clean(
                    content, "image/png"
                )

        encode.assert_not_called()

    def test_find_unsafe_does_not_encode(self):
        content = picture()

        with patch("cv2.imencode") as encode:
            ImageModerationService(detector=detector_saying()).find_unsafe(content)

        encode.assert_not_called()

    def test_a_failure_gives_the_place_back(self):
        """A picture that fails must not keep one of the places of the others"""
        detector = MagicMock()
        detector.detect.side_effect = RuntimeError("boom")

        for _ in range(MAX_CONCURRENT * 2):
            with self.assertRaises(ExternalServiceException):
                ImageModerationService(detector=detector).clean(picture(), "image/png")

        ImageModerationService(detector=detector_saying()).clean(picture(), "image/png")

    def test_the_worst_detection_is_the_one_reported(self):
        for order in (
            [("ANUS_EXPOSED", 0.6), ("BUTTOCKS_EXPOSED", 0.9)],
            [("BUTTOCKS_EXPOSED", 0.9), ("ANUS_EXPOSED", 0.6)],
        ):
            with self.subTest(order=order):
                sut = ImageModerationService(detector=detector_saying(*order))

                self.assertEqual(sut.find_unsafe(picture())["class"], "BUTTOCKS_EXPOSED")

    def test_a_model_that_fails_is_503_and_the_failure_goes_to_the_log(self):
        detector = MagicMock()
        detector.detect.side_effect = RuntimeError("onnx exploded")

        with self.assertLogs("application.services.image_moderation_service", "ERROR") as logs:
            with self.assertRaises(ExternalServiceException) as caught:
                ImageModerationService(detector=detector).clean(picture(), "image/png")

        self.assertEqual(caught.exception.status_code, 503)
        self.assertEqual(caught.exception.reason, "moderation_unavailable")
        self.assertIn("onnx exploded", "\n".join(logs.output))

    def test_a_model_that_does_not_load_is_503(self):
        """Closed on failure: with no model nothing is accepted"""
        with patch.object(ImageModerationService, "_shared_detector", None):
            with patch.dict(
                "sys.modules",
                {"nudenet": MagicMock(NudeDetector=MagicMock(side_effect=OSError("no model")))},
            ):
                with self.assertRaises(ExternalServiceException) as caught:
                    ImageModerationService().clean(picture(), "image/png")

        self.assertEqual(caught.exception.reason, "moderation_unavailable")

    def test_the_model_is_loaded_once_for_the_whole_process(self):
        loader = MagicMock()
        loader.return_value.detect.return_value = []

        with patch.object(ImageModerationService, "_shared_detector", None):
            with patch.dict("sys.modules", {"nudenet": MagicMock(NudeDetector=loader)}):
                ImageModerationService().clean(picture(), "image/png")
                ImageModerationService().clean(picture(), "image/png")

        loader.assert_called_once()

    def test_the_model_is_loaded_once_when_the_first_uploads_arrive_together(self):
        detector = MagicMock()
        detector.detect.return_value = []

        def slow_load():
            time.sleep(0.1)

            return detector

        loader = MagicMock(side_effect=slow_load)
        content = picture()

        with patch.object(ImageModerationService, "_shared_detector", None):
            with patch.dict("sys.modules", {"nudenet": MagicMock(NudeDetector=loader)}):
                threads = [
                    threading.Thread(
                        daemon=True,
                        target=ImageModerationService().clean, args=(content, "image/png")
                    )
                    for _ in range(MAX_CONCURRENT)
                ]

                for thread in threads:
                    thread.start()

                for thread in threads:
                    thread.join(timeout=20)
                    self.assertFalse(thread.is_alive())

        loader.assert_called_once()


@skipUnless(importlib.util.find_spec("nudenet"), "nudenet is not installed")
class TestRealModel(TestCase):
    """The package itself, on a picture made here"""

    def test_a_phone_photo_of_twelve_megapixels_passes_the_real_model(self):
        ImageModerationService().clean(picture(".jpg", 4000, 3000), "image/png")

    def test_a_thin_strip_is_refused_by_the_real_service(self):
        with self.assertRaises(UnsupportedMediaTypeException):
            ImageModerationService().clean(picture(".png", 32000, 2000), "image/png")

    def test_a_plain_picture_passes_the_real_model_in_every_format(self):
        for extension in (".png", ".jpg", ".webp"):
            with self.subTest(extension):
                ImageModerationService().clean(picture(extension), "image/png")


def transparent_half(extension=".png"):
    """64x64, the left half with alpha 0 and the right half opaque dark blue"""
    pixels = numpy.zeros((64, 64, 4), numpy.uint8)
    pixels[:, 32:] = (200, 30, 10, 255)
    _, encoded = cv2.imencode(extension, pixels)

    return encoded.tobytes()


def decode_unchanged(content):
    return cv2.imdecode(numpy.frombuffer(content, numpy.uint8), cv2.IMREAD_UNCHANGED)


class TestTransparency(TestCase):
    """A png and a webp keep their transparency; a jpeg has none, so it has three channels"""

    def _clean(self, content, content_type="image/png", detector=None):
        return ImageModerationService(detector=detector or detector_saying()).clean(
            content, content_type
        )

    def test_a_png_with_a_transparent_half_comes_back_with_four_channels_and_the_same_half(self):
        back = decode_unchanged(self._clean(transparent_half()))

        self.assertEqual(back.shape, (64, 64, 4))
        self.assertEqual(int(back[:, :, 3].min()), 0)
        self.assertEqual(int(back[:, :32, 3].max()), 0)
        self.assertEqual(int(back[:, 32:, 3].min()), 255)
        self.assertEqual(tuple(int(v) for v in back[10, 40]), (200, 30, 10, 255))

    def test_a_webp_keeps_its_transparency_too(self):
        back = decode_unchanged(self._clean(transparent_half(".webp"), "image/webp"))

        self.assertEqual(back.shape, (64, 64, 4))
        self.assertEqual(int(back[:, :32, 3].max()), 0)

    def test_a_jpeg_comes_back_with_three_channels(self):
        back = decode_unchanged(self._clean(picture(".jpg", 64, 64), "image/jpeg"))

        self.assertEqual(back.shape, (64, 64, 3))

    def test_the_model_sees_three_channels_with_the_transparency_over_white(self):
        detector = detector_saying()

        self._clean(transparent_half(), detector=detector)

        (seen,), _ = detector.detect.call_args
        self.assertEqual(seen.shape, (64, 64, 3))
        self.assertEqual(tuple(int(v) for v in seen[5, 5]), (255, 255, 255))
        self.assertEqual(tuple(int(v) for v in seen[5, 50]), (200, 30, 10))

    def test_a_half_transparent_pixel_is_laid_over_white_in_proportion(self):
        pixels = numpy.zeros((4, 4, 4), numpy.uint8)
        pixels[:, :] = (0, 0, 0, 128)
        _, encoded = cv2.imencode(".png", pixels)

        detector = detector_saying()
        self._clean(encoded.tobytes(), detector=detector)

        (seen,), _ = detector.detect.call_args
        self.assertEqual(int(seen[0, 0, 0]), 127)

    def test_a_png_whose_transparency_is_not_used_comes_back_as_three_channels(self):
        pixels = numpy.full((32, 32, 4), 255, numpy.uint8)
        _, encoded = cv2.imencode(".png", pixels)

        self.assertEqual(decode_unchanged(self._clean(encoded.tobytes())).shape, (32, 32, 3))

    def test_a_grey_png_and_a_png_of_16_bits_come_back_as_pictures_of_three_channels_of_8_bits(
        self,
    ):
        grey = numpy.full((32, 32), 100, numpy.uint8)
        wide = numpy.full((32, 32, 3), 40000, numpy.uint16)

        for pixels in (grey, wide):
            with self.subTest(shape=pixels.shape, dtype=str(pixels.dtype)):
                _, encoded = cv2.imencode(".png", pixels)

                back = decode_unchanged(self._clean(encoded.tobytes()))

                self.assertEqual(back.shape, (32, 32, 3))
                self.assertEqual(back.dtype, numpy.uint8)

        self.assertEqual(
            int(decode_unchanged(self._clean(cv2.imencode(".png", wide)[1].tobytes()))[0, 0, 0]),
            156,
        )
