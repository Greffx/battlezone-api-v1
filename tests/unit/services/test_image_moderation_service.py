"""
@module: test_image_moderation_service
"""

import importlib.util
from unittest import TestCase, skipUnless
from unittest.mock import MagicMock, patch

import cv2
import numpy

from application.services.image_moderation_service import (
    UNSAFE_CLASSES,
    UNSAFE_SCORE,
    ImageModerationService,
)
from utils.exceptions.common_exceptions import (
    ExternalServiceException,
    UnprocessableException,
    UnsupportedMediaTypeException,
)


def picture(extension: str = ".png") -> bytes:
    """A plain grey picture, made here: no real photo is kept in the repository."""
    _, encoded = cv2.imencode(extension, numpy.full((64, 64, 3), 128, numpy.uint8))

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
        ImageModerationService(detector=detector_saying()).check(picture())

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
                    sut.check(picture())

                self.assertEqual(caught.exception.status_code, 422)
                self.assertEqual(caught.exception.reason, "unsafe_image")
                self.assertEqual(caught.exception.error_message, "The image looks like adult content.")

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

        ImageModerationService(detector=detector_saying(*((name, 0.99) for name in harmless))).check(
            picture()
        )

    def test_the_score_of_the_threshold_refuses_and_the_one_below_does_not(self):
        self.assertEqual(UNSAFE_SCORE, 0.5)

        ImageModerationService(detector=detector_saying(("BUTTOCKS_EXPOSED", 0.49))).check(
            picture()
        )

        with self.assertRaises(UnprocessableException):
            ImageModerationService(detector=detector_saying(("BUTTOCKS_EXPOSED", 0.50))).check(
                picture()
            )

    def test_one_refused_detection_among_harmless_ones_is_enough(self):
        sut = ImageModerationService(
            detector=detector_saying(
                ("FACE_FEMALE", 0.95), ("ANUS_EXPOSED", 0.3), ("FEMALE_BREAST_EXPOSED", 0.6)
            )
        )

        self.assertEqual(sut.find_unsafe(picture()), {"class": "FEMALE_BREAST_EXPOSED", "score": 0.6, "box": [0, 0, 1, 1]})

    def test_the_detector_is_given_the_decoded_picture_in_every_format(self):
        for extension in (".png", ".jpg", ".webp"):
            with self.subTest(extension):
                detector = detector_saying()

                ImageModerationService(detector=detector).check(picture(extension))

                (decoded,), _ = detector.detect.call_args
                self.assertEqual(decoded.shape, (64, 64, 3))

    def test_bytes_that_do_not_decode_are_415_and_the_model_is_not_asked(self):
        detector = detector_saying()

        with self.assertRaises(UnsupportedMediaTypeException) as caught:
            ImageModerationService(detector=detector).check(b"\x89PNG\r\n\x1a\n" + b"0" * 64)

        self.assertEqual(caught.exception.status_code, 415)
        self.assertEqual(caught.exception.reason, "invalid_format")
        detector.detect.assert_not_called()

    def test_a_picture_with_too_many_pixels_is_415(self):
        """The decoder refuses what is past the limit, so a small file cannot take the memory"""
        with patch("cv2.imdecode", side_effect=cv2.error("too many pixels")):
            with self.assertRaises(UnsupportedMediaTypeException):
                ImageModerationService(detector=detector_saying()).check(picture())

    def test_a_model_that_fails_is_503_and_the_failure_goes_to_the_log(self):
        detector = MagicMock()
        detector.detect.side_effect = RuntimeError("onnx exploded")

        with self.assertLogs("application.services.image_moderation_service", "ERROR") as logs:
            with self.assertRaises(ExternalServiceException) as caught:
                ImageModerationService(detector=detector).check(picture())

        self.assertEqual(caught.exception.status_code, 503)
        self.assertEqual(caught.exception.reason, "moderation_unavailable")
        self.assertIn("onnx exploded", "\n".join(logs.output))

    def test_a_model_that_does_not_load_is_503(self):
        """Closed on failure: with no model nothing is accepted"""
        with patch.object(ImageModerationService, "_shared_detector", None):
            with patch.dict("sys.modules", {"nudenet": MagicMock(NudeDetector=MagicMock(side_effect=OSError("no model")))}):
                with self.assertRaises(ExternalServiceException) as caught:
                    ImageModerationService().check(picture())

        self.assertEqual(caught.exception.reason, "moderation_unavailable")

    def test_the_model_is_loaded_once_for_the_whole_process(self):
        loader = MagicMock()
        loader.return_value.detect.return_value = []

        with patch.object(ImageModerationService, "_shared_detector", None):
            with patch.dict("sys.modules", {"nudenet": MagicMock(NudeDetector=loader)}):
                ImageModerationService().check(picture())
                ImageModerationService().check(picture())

        loader.assert_called_once()


@skipUnless(importlib.util.find_spec("nudenet"), "nudenet is not installed")
class TestRealModel(TestCase):
    """The package itself, on a picture made here"""

    def test_a_plain_picture_passes_the_real_model_in_every_format(self):
        for extension in (".png", ".jpg", ".webp"):
            with self.subTest(extension):
                ImageModerationService().check(picture(extension))
