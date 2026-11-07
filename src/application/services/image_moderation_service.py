"""
@module: image moderation service class
"""

import logging
import threading
from typing import Any, Optional, TypedDict

from utils.exceptions.common_exceptions import (
    ExternalServiceException,
    UnprocessableException,
    UnsupportedMediaTypeException,
)
from utils.image_dimensions import read_dimensions

logger = logging.getLogger(__name__)

INVALID_FORMAT_REASON = "invalid_format"
TOO_MANY_PIXELS_REASON = "too_many_pixels"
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

# A file of a few kilobytes can unpack into a picture of billions of pixels and take all the memory
# of the server. The size is read from the header, before the decoder runs, and a picture past
# either limit is refused: 8192 px on the longest side and 25 megapixels in all (a phone camera
# of today takes 12). Measured on BP-73: a 65 KB PNG of 32000x2000 took the process to 3.4 GB.
MAX_SIDE = 8192
MAX_PIXELS = 25_000_000

# The model works on 320 px, so a bigger picture is shrunk to this longest side before the
# detection: NudeNet pads the picture to a square of its longest side, and a thin strip would
# become a huge square. Only the work of the decoder and of the shrinking is held back, not the
# result.
DETECTION_SIDE = 1024

# Pictures decoded and detected at the same time in the whole process. A picture of 25 megapixels
# costs 120 to 130 MB while it is worked on (the pixels, the copy for the model and the file being
# written, with its transparency); measured with a new server, 3 at once reach 467 MB and 4 reach
# 512 MB, 2 stay near 400 MB, under the 480 MB the server may use. The web server runs 40 requests
# in parallel: the others wait for their place.
# The decoder needs a second copy of the picture while it works (a png of 25 megapixels with
# transparency: 96 MB for the pixels and 96 MB more, for a moment), so one picture is decoded at a
# time: two of them at once reached 510 MB, one after the other 434 MB.
MAX_CONCURRENT = 2

# How a picture is written back: the file is encoded again from the pixels, which leaves out
# everything that is not a pixel (EXIF and GPS, comments, a page after the end of the image).
# Rows laid over white at a time, when a picture with transparency is flattened.
FLATTEN_BAND = 256
JPEG_QUALITY = 95
WEBP_QUALITY = 90
ENCODERS = {
    "image/jpeg": (".jpg", "IMWRITE_JPEG_QUALITY", JPEG_QUALITY),
    "image/png": (".png", None, None),
    "image/webp": (".webp", "IMWRITE_WEBP_QUALITY", WEBP_QUALITY),
}


# A detection of the model that makes a picture unsafe: its class and its score.
Detection = TypedDict("Detection", {"class": str, "score": float})


class TooManyPixels(ValueError):
    """What the decoder made is bigger than the limits (the header said less)."""


class ImageModerationService:
    """Image moderation service class

    Looks for nudity in an uploaded picture with NudeNet, a model that runs in this very
    process: the photo never leaves BattleZone. The model is loaded on the first upload and
    kept for the life of the process.
    """

    _shared_detector: Any = None
    _load_lock = threading.Lock()
    _slots = threading.BoundedSemaphore(MAX_CONCURRENT)
    _decoding = threading.Lock()

    def __init__(self, detector: Optional[Any] = None):
        self._detector = detector

    def clean(self, content: bytes, content_type: str) -> bytes:
        """Refuse a picture that cannot be read or that looks like adult content, and give it
        back encoded again from its pixels, without any metadata.

        The caller has already checked the size and the first bytes of the file.

        Args:
            content (bytes): jpeg, png or webp file
            content_type (str): the type the file declared, which is also the format it is
                written back in
        Returns:
            bytes: the same picture, with nothing in the file but the picture
        Raises:
            UnsupportedMediaTypeException: the bytes do not decode as an image (`invalid_format`),
                or the picture has too many pixels (`too_many_pixels`)
            UnprocessableException: 422 `unsafe_image`, the picture looks like adult content
            ExternalServiceException: 503 `moderation_unavailable`, the model failed; nothing
                is accepted without it
        """
        unsafe, cleaned = self._examine(content, content_type)

        if unsafe is not None:
            raise UnprocessableException(
                "The image looks like adult content.", reason=UNSAFE_IMAGE_REASON
            )

        return cleaned

    def find_unsafe(self, content: bytes) -> Optional[Detection]:
        """The detection that makes a picture unsafe: the highest one among the refused classes

        Args:
            content (bytes): jpeg, png or webp file
        Returns:
            Optional[Detection]: `class` and `score` of the detection, None when the picture is fine
        Raises:
            UnsupportedMediaTypeException: the bytes do not decode as an image
                (`invalid_format`), or the picture has too many pixels (`too_many_pixels`)
            ExternalServiceException: 503 `moderation_unavailable`, the model failed
        """
        return self._examine(content, None)[0]

    def _examine(
        self, content: bytes, content_type: Optional[str]
    ) -> tuple[Optional[Detection], Optional[bytes]]:
        """Decode a picture once, look for what is unsafe in it and, when it is fine, encode it.

        Args:
            content (bytes): jpeg, png or webp file
            content_type (Optional[str]): the format to encode in, None to not encode
        Returns:
            tuple: the worst unsafe detection (None when it is fine) and the encoded picture
                (None when it was not asked for or the picture is unsafe)
        Raises:
            UnsupportedMediaTypeException: see `clean`
            ExternalServiceException: see `clean`
        """
        self._check_dimensions(content)

        # Decoded, searched and encoded inside the same place of the semaphore: the picture is
        # in memory only while it holds one.
        with ImageModerationService._slots:
            try:
                with ImageModerationService._decoding:
                    picture = self._decode(content)
            except TooManyPixels as exc:
                raise self._too_many_pixels() from exc
            except Exception as exc:  # pylint: disable=broad-exception-caught
                # The decoder fails in more than one way on a broken file.
                logger.info("Image refused, the bytes do not decode: %s", exc)
                raise UnsupportedMediaTypeException(
                    "The image could not be read.", reason=INVALID_FORMAT_REASON
                ) from exc

            unsafe = self._worst(self._detect(picture))

            if unsafe is not None or content_type is None:
                return unsafe, None

            return None, self._encode(picture, content_type)

    def _worst(self, detections: list) -> Optional[Detection]:
        """The highest detection of a refused class that reaches the score, if there is one."""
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

    def _detect(self, picture) -> list:
        """The detections of the model on the picture shrunk to `DETECTION_SIDE`.

        Args:
            picture (numpy.ndarray): the picture, BGR or BGRA
        Returns:
            list: the detections, each one with `class` and `score`
        Raises:
            ExternalServiceException: 503 `moderation_unavailable`, the model failed
        """
        import cv2  # pylint: disable=import-outside-toplevel

        height, width = picture.shape[:2]
        scale = DETECTION_SIDE / max(height, width)

        if scale < 1:
            picture = cv2.resize(
                picture,
                (max(1, round(width * scale)), max(1, round(height * scale))),
                interpolation=cv2.INTER_AREA,
            )

        try:
            # The model reads three channels: the transparency is laid over white, as a page does
            return self._get_detector().detect(self._over_white(picture))
        except Exception as exc:  # pylint: disable=broad-exception-caught
            logger.exception("Image moderation failed.")
            raise ExternalServiceException(
                "The image could not be checked right now.",
                reason=MODERATION_UNAVAILABLE_REASON,
            ) from exc

    @staticmethod
    def _over_white(picture):
        """The picture with three channels: the transparency, if there is any, laid over white.

        It is done in bands of rows, so that a picture of 25 megapixels does not need a copy of it
        in wider numbers than the bytes it already is.

        Args:
            picture (numpy.ndarray): the picture, BGR or BGRA
        Returns:
            numpy.ndarray: the picture, BGR (the same array when it has no transparency)
        """
        import numpy  # pylint: disable=import-outside-toplevel

        if picture.shape[2] == 3:
            return picture

        flat = numpy.empty(picture.shape[:2] + (3,), dtype=numpy.uint8)

        for first in range(0, picture.shape[0], FLATTEN_BAND):
            band = picture[first : first + FLATTEN_BAND].astype(numpy.uint16)
            alpha = band[:, :, 3:4]
            flat[first : first + FLATTEN_BAND] = (
                band[:, :, :3] * alpha + 255 * (255 - alpha) + 127
            ) // 255

        return flat

    @staticmethod
    def _encode(picture, content_type: str) -> bytes:
        """The picture written in the format it came in, from its pixels.

        A picture with transparency keeps it in a png and in a webp; a jpeg has none, so it is
        laid over white first.

        Args:
            picture (numpy.ndarray): the picture, BGR or BGRA
            content_type (str): `image/jpeg`, `image/png` or `image/webp`
        Returns:
            bytes: the file
        Raises:
            UnsupportedMediaTypeException: the encoder gave nothing (`invalid_format`)
        """
        import cv2  # pylint: disable=import-outside-toplevel

        if content_type == "image/jpeg":
            picture = ImageModerationService._over_white(picture)

        extension, flag, quality = ENCODERS[content_type]
        parameters = [getattr(cv2, flag), quality] if flag else []
        done, encoded = cv2.imencode(extension, picture, parameters)

        if not done:
            raise UnsupportedMediaTypeException(
                "The image could not be written.", reason=INVALID_FORMAT_REASON
            )

        return encoded.tobytes()

    @staticmethod
    def _too_many_pixels() -> UnsupportedMediaTypeException:
        """The refusal of a picture with more pixels than the limits."""
        return UnsupportedMediaTypeException(
            "The image has too many pixels: up to 25 megapixels and 8192 px on the longest side.",
            reason=TOO_MANY_PIXELS_REASON,
        )

    @staticmethod
    def _check_dimensions(content: bytes) -> None:
        """Refuse a picture whose header says it is too big, or that has no readable header

        Args:
            content (bytes): image file
        Raises:
            UnsupportedMediaTypeException: past `MAX_SIDE` or `MAX_PIXELS` (`too_many_pixels`),
                or a header that is not a jpeg, png or webp one (`invalid_format`)
        """
        size = read_dimensions(content)

        if size is None:
            logger.info("Image refused, the header cannot be read.")
            raise UnsupportedMediaTypeException(
                "The image could not be read.", reason=INVALID_FORMAT_REASON
            )

        if max(size) > MAX_SIDE or size[0] * size[1] > MAX_PIXELS:
            logger.info("Image refused, the size is %s.", size)
            raise ImageModerationService._too_many_pixels()

    @staticmethod
    def _decode(content: bytes):
        """Decode the file into the array of the picture

        Args:
            content (bytes): image file
        Returns:
            numpy.ndarray: the picture, BGR, or BGRA when it has transparency
        Raises:
            TooManyPixels: what the decoder made is past `MAX_SIDE` or `MAX_PIXELS` (the header
                read before the decoding said less)
            ValueError: the decoder gave nothing back. It is checked here, and not left to the
                `AttributeError` of the next line, so that the refusal does not depend on it.
        """
        import cv2  # pylint: disable=import-outside-toplevel
        import numpy  # pylint: disable=import-outside-toplevel

        picture = cv2.imdecode(numpy.frombuffer(content, dtype=numpy.uint8), cv2.IMREAD_UNCHANGED)

        if picture is None:
            raise ValueError("not an image")

        height, width = picture.shape[:2]

        # The header said the picture was fine; what the decoder made is the last word.
        if max(height, width) > MAX_SIDE or height * width > MAX_PIXELS:
            raise TooManyPixels("the picture is bigger than its header said")

        if picture.dtype != numpy.uint8:
            # A png of 16 bits a channel: the high byte is the 8 bits
            picture = cv2.convertScaleAbs(picture, alpha=255.0 / 65535.0)

        if picture.ndim == 2:
            picture = cv2.cvtColor(picture, cv2.COLOR_GRAY2BGR)
        elif picture.shape[2] == 4 and picture[:, :, 3].min() == 255:
            # Transparency that is not used is not kept: the file is what it was, three channels
            picture = picture[:, :, :3]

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
