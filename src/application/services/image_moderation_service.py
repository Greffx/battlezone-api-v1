"""
@module: image moderation service class
"""

import logging
import os
import threading
from typing import Any, Optional

from utils.exceptions.common_exceptions import (
    ExternalServiceException,
    UnprocessableException,
    UnsupportedMediaTypeException,
)

logger = logging.getLogger(__name__)

INVALID_FORMAT_REASON = "invalid_format"
UNSAFE_IMAGE_REASON = "unsafe_image"
MODERATION_UNAVAILABLE_REASON = "moderation_unavailable"

# Classes of the NudeNet detector (nudenet 3.4.x, model 320n.onnx, the one the package carries)
# that refuse an upload, and the score from which a detection counts. The names are the ones of
# its `labels` list; the 0.5 is the confidence chosen for BP-73 (the detector itself reports
# from 0.2). The `*_COVERED` classes, the face, the feet and the armpits do not refuse.
UNSAFE_CLASSES = frozenset(
    {
        "FEMALE_GENITALIA_EXPOSED",
        "MALE_GENITALIA_EXPOSED",
        "ANUS_EXPOSED",
        "FEMALE_BREAST_EXPOSED",
        "BUTTOCKS_EXPOSED",
    }
)
UNSAFE_SCORE = 0.5

# A 2 MB file can unpack into a picture of billions of pixels and take all the memory of the
# server: the decoder refuses what is above this many pixels (64 megapixels, a camera of today).
MAX_PIXELS = 64_000_000


class ImageModerationService:
    """Image moderation service class

    Looks for nudity in an uploaded picture with NudeNet, a model that runs in this very
    process: the photo never leaves BattleZone. The model is loaded on the first upload and
    kept for the life of the process.
    """

    _shared_detector: Any = None
    _load_lock = threading.Lock()

    def __init__(self, detector: Optional[Any] = None):
        self._detector = detector

    def check(self, content: bytes) -> None:
        """Refuse a picture that cannot be read or that looks like adult content

        The caller has already checked the size and the first bytes of the file.

        Args:
            content (bytes): jpeg, png or webp file
        Raises:
            UnsupportedMediaTypeException: the bytes do not decode as an image (`invalid_format`)
            UnprocessableException: 422 `unsafe_image`, the picture looks like adult content
            ExternalServiceException: 503 `moderation_unavailable`, the model failed; nothing
                is accepted without it
        """
        if self.find_unsafe(content) is not None:
            raise UnprocessableException(
                "The image looks like adult content.", reason=UNSAFE_IMAGE_REASON
            )

    def find_unsafe(self, content: bytes) -> Optional[dict]:
        """The detection that makes a picture unsafe: the highest one among the refused classes

        Args:
            content (bytes): jpeg, png or webp file
        Returns:
            Optional[dict]: `class` and `score` of the detection, None when the picture is fine
        Raises:
            UnsupportedMediaTypeException: the bytes do not decode as an image (`invalid_format`)
            ExternalServiceException: 503 `moderation_unavailable`, the model failed
        """
        try:
            picture = self._decode(content)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            # The decoder fails in more than one way on a broken file.
            logger.info("Image refused, the bytes do not decode: %s", exc)
            raise UnsupportedMediaTypeException(
                "The image could not be read.", reason=INVALID_FORMAT_REASON
            ) from exc

        try:
            detections = self._get_detector().detect(picture)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            logger.exception("Image moderation failed.")
            raise ExternalServiceException(
                "The image could not be checked right now.",
                reason=MODERATION_UNAVAILABLE_REASON,
            ) from exc

        unsafe = [
            detection
            for detection in detections
            if detection["class"] in UNSAFE_CLASSES and detection["score"] >= UNSAFE_SCORE
        ]

        if not unsafe:
            return None

        worst = max(unsafe, key=lambda detection: detection["score"])
        logger.info("Image looks like adult content (%s).", worst["class"])

        return worst

    @staticmethod
    def _decode(content: bytes):
        """Decode the file into the array NudeNet reads

        Args:
            content (bytes): image file
        Returns:
            numpy.ndarray: the picture, BGR
        Raises:
            ValueError: the decoder gave nothing back
        """
        # The limit is read when OpenCV is imported, so it is set before the import.
        os.environ.setdefault("OPENCV_IO_MAX_IMAGE_PIXELS", str(MAX_PIXELS))

        import cv2  # pylint: disable=import-outside-toplevel
        import numpy  # pylint: disable=import-outside-toplevel

        picture = cv2.imdecode(numpy.frombuffer(content, dtype=numpy.uint8), cv2.IMREAD_COLOR)

        if picture is None:
            raise ValueError("not an image")

        return picture

    def _get_detector(self):
        """The detector of this service, or the one of the process, loaded on the first use

        Returns:
            NudeDetector: the detector
        """
        if self._detector is not None:
            return self._detector

        if ImageModerationService._shared_detector is None:
            with ImageModerationService._load_lock:
                if ImageModerationService._shared_detector is None:
                    from nudenet import NudeDetector  # pylint: disable=import-outside-toplevel

                    ImageModerationService._shared_detector = NudeDetector()

        return ImageModerationService._shared_detector
