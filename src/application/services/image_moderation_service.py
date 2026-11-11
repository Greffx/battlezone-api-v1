"""
@module: image moderation service class
"""

import logging
import threading
from contextlib import contextmanager
from typing import Any, Iterator, Optional, TypedDict

from utils.exceptions.common_exceptions import (
    ExternalServiceException,
    PayloadTooLargeException,
    UnprocessableException,
    UnsupportedMediaTypeException,
)
from utils.image_dimensions import (
    is_animated_png,
    keeps_whole_picture,
    read_bit_depth,
    read_dimensions,
    read_orientation,
)

logger = logging.getLogger(__name__)

INVALID_FORMAT_REASON = "invalid_format"
TOO_MANY_PIXELS_REASON = "too_many_pixels"
TOO_HEAVY_REASON = "too_heavy"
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
# What one picture costs is its pixels times the bytes a pixel takes in the decoder and the encoder,
# and that is not the same for every kind of file. Each class has the ceiling of pixels that keeps a
# single picture at about 210 MB or less (measured on BP-73, 11th round, the worst file of each
# class alone, Windows / Linux):
#
#   class                                         ceiling   bytes a pixel   cost
#   png of 8 bits, still (an APNG is refused)     25 MP     8.0             +200 / +191 MB
#   jpeg, baseline, components in one scan        25 MP     6.0             +150 / +143 MB
#   jpeg, progressive or in separate scans        16 MP     9 to 12         +176 / +195 MB
#   webp without transparency                     8 MP      24.5            +197 / +188 MB
#   webp with transparency                        5 MP      38 to 42        +190 / +211 MB
#   png of 16 bits a channel                      8 MP      16.0            +128 / +122 MB
#
# A png of 16 bits is decoded into a copy that is turned into 8 bits next to the original; a webp
# costs 24.5 bytes a pixel in the encoder and, with transparency, about 40 (the alpha is written
# without loss); a progressive jpeg, and a baseline one whose first scan has fewer components than
# the frame, keep the coefficients of the whole picture (`keeps_whole_picture`). An APNG costs 16
# bytes a pixel (+400 MB at 25 MP) and the file written loses the animation anyway: it is refused.
# Any new format or variant goes into this table before it goes into the accepted ones: pixels
# times bytes a pixel, about 210 MB at most. The screen only sends 512 px or 1500 px.
MAX_PIXELS_HEAVY = 8_000_000
MAX_PIXELS_PROGRESSIVE = 16_000_000
MAX_PIXELS_WEBP_ALPHA = 5_000_000
# Scans a jpeg may have, counted as the bytes `FF DA` in the whole file. The decoder goes over the
# picture once a scan (about 2.1 ms each at 16 MP): a file of 2 MiB with 70 thousand of them held
# the only place for more than 100 s. A photo has 1 to about 15, and 100 cost about 0.44 s.
# shortcut: the count is raw, a `FF DA` in an EXIF or a thumbnail counts too (never fewer than the
# real scans, more only by a few); walk the scans if a real photo ever comes near 100.
MAX_JPEG_SCANS = 100

# The model works on 320 px, so a bigger picture is shrunk to this longest side before the
# detection: NudeNet pads the picture to a square of its longest side, and a thin strip would
# become a huge square. Only the work of the decoder and of the shrinking is held back, not the
# result.
DETECTION_SIDE = 1024

# Pictures decoded, detected and encoded at the same time in the whole process: ONE. The memory of
# the server is then closed by its structure and not by the files that were tried: base 146 MB
# (the process with the model) + 91 MB of inputs (45 uploads of 2 MiB read before the queue: the 40
# threads of the web server and 5 more) + one picture at most about 211 MB (the ceiling of its
# class, see the table above) = 448 MB, under the 480 MB the server may use. Raising this number
# opens the peak again: each picture more adds up to 211 MB. The others wait for their place.
MAX_CONCURRENT = 1
# How many more may wait for a place, and for how long. Past that the answer is 503 at once: a
# burst of uploads would otherwise hold every thread of the server (40) for half a minute, with
# the pages that have nothing to do with pictures waiting behind them.
MAX_WAITING = 10
SLOT_WAIT = 15.0

# How a picture is written back: the file is encoded again from the pixels, which leaves out
# everything that is not a pixel (EXIF and GPS, comments, a page after the end of the image).
# Rows laid over white at a time, when a picture with transparency is flattened.
FLATTEN_BAND = 256
# What is written is never more than this (twice what may be sent): a plain picture of 25
# megapixels is 100 KB as a png, but 75 MB when the encoder is quick, and the file written
# is the one that every visitor reads. Each format has its attempts, from the quickest or the
# best to the strongest, and the first that fits is the file; if none does, the picture is too
# heavy. The first attempt is tried, then the last (if not even that fits the picture is too heavy,
# at once), then the ones between, from the first: the file is the first that fits in that order, or
# the last one. A png has one attempt, the compression 6 (the default of zlib): the 9 took 46 s on
# a png of 1 bit noise of 2 MB, the 6 takes 2.6 s.
MAX_STORED_BYTES = 4 * 1024 * 1024
JPEG_QUALITIES = (95, 85, 75, 60)
WEBP_QUALITIES = (90, 75, 60, 40)
PNG_COMPRESSIONS = (6,)
ENCODERS = {
    "image/jpeg": (".jpg", "IMWRITE_JPEG_QUALITY", JPEG_QUALITIES),
    "image/png": (".png", "IMWRITE_PNG_COMPRESSION", PNG_COMPRESSIONS),
    "image/webp": (".webp", "IMWRITE_WEBP_QUALITY", WEBP_QUALITIES),
}
JPEG_SIGNATURE = b"\xff\xd8\xff"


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
    _admission = threading.BoundedSemaphore(MAX_CONCURRENT + MAX_WAITING)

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
        with self._place():
            try:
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

    @staticmethod
    @contextmanager
    def _place() -> Iterator[None]:
        """A place to work on a picture: at most `MAX_CONCURRENT` work and `MAX_WAITING` wait.

        Whoever finds the queue full is refused at once, and whoever waits more than `SLOT_WAIT`
        seconds is refused too. Both places are given back whatever happens inside.

        Yields:
            None: while the place is held
        Raises:
            ExternalServiceException: 503 `moderation_unavailable`, there is no place
        """
        if not ImageModerationService._admission.acquire(blocking=False):
            raise ImageModerationService._busy()

        try:
            if not ImageModerationService._slots.acquire(timeout=SLOT_WAIT):
                raise ImageModerationService._busy()

            try:
                yield
            finally:
                ImageModerationService._slots.release()
        finally:
            ImageModerationService._admission.release()

    @staticmethod
    def _busy() -> ExternalServiceException:
        """The refusal of a picture when there is no place to work on it."""
        logger.warning("Image moderation is full, an upload was turned away.")

        return ExternalServiceException(
            "The image could not be checked right now.", reason=MODERATION_UNAVAILABLE_REASON
        )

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

        A picture with transparency keeps it in a png and in a webp (a jpeg is read with three
        channels). The attempts of the format go in the order of `MAX_STORED_BYTES`'s comment: the
        first, the last, then the ones between.

        Args:
            picture (numpy.ndarray): the picture, BGR or BGRA
            content_type (str): `image/jpeg`, `image/png` or `image/webp`
        Returns:
            bytes: the file
        Raises:
            UnsupportedMediaTypeException: the encoder gave nothing (`invalid_format`)
            PayloadTooLargeException: 413 `too_heavy`, not even the last attempt fits
        """
        import cv2  # pylint: disable=import-outside-toplevel

        extension, flag, values = ENCODERS[content_type]

        def attempt(value) -> Optional[bytes]:
            """The file of one attempt, None when it is past `MAX_STORED_BYTES`."""
            done, encoded = cv2.imencode(extension, picture, [getattr(cv2, flag), value])

            if not done:
                raise UnsupportedMediaTypeException(
                    "The image could not be written.", reason=INVALID_FORMAT_REASON
                )

            return encoded.tobytes() if encoded.nbytes <= MAX_STORED_BYTES else None

        first = attempt(values[0])

        if first is not None:
            return first

        kept = attempt(values[-1]) if len(values) > 1 else None

        if kept is None:
            raise PayloadTooLargeException(
                "The image is too heavy once cleaned.", reason=TOO_HEAVY_REASON
            )

        for value in values[1:-1]:
            between = attempt(value)

            if between is not None:
                return between

        return kept

    @staticmethod
    def _too_many_pixels() -> UnsupportedMediaTypeException:
        """The refusal of a picture with more pixels than the limits."""
        return UnsupportedMediaTypeException(
            "The image has too many pixels: up to 25 megapixels and 8192 px on the longest side "
            "(16 megapixels in a progressive jpeg, 8 in a png of 16 bits a channel or a webp, "
            "5 in a webp with transparency).",
            reason=TOO_MANY_PIXELS_REASON,
        )

    @staticmethod
    def _pixel_limit(content: bytes) -> int:
        """How many pixels the file may have, by its class: `MAX_PIXELS_HEAVY` for a webp and a png
        of 16 bits, `MAX_PIXELS_PROGRESSIVE` for a jpeg whose decoder keeps the whole picture
        (progressive, or in separate scans), `MAX_PIXELS` for the rest. The webp with transparency
        has its own ceiling, which only the decoder can tell (see `_decode`)."""
        if ImageModerationService._is_webp(content) or read_bit_depth(content) == 16:
            return MAX_PIXELS_HEAVY

        if keeps_whole_picture(content):
            return MAX_PIXELS_PROGRESSIVE

        return MAX_PIXELS

    @staticmethod
    def _is_webp(content: bytes) -> bool:
        """Whether the file is a webp: `WEBP` at the bytes 8 to 12 counts only with `RIFF` first."""
        return content[:4] == b"RIFF" and content[8:12] == b"WEBP"

    @staticmethod
    def _check_dimensions(content: bytes) -> None:
        """Refuse a picture whose header says it is too big, or that has no readable header

        Args:
            content (bytes): image file
        Raises:
            UnsupportedMediaTypeException: past `MAX_SIDE` or the ceiling of its class
                (`_pixel_limit`) (`too_many_pixels`); a header that is not a jpeg, png or webp
                one, an animated png or a jpeg past `MAX_JPEG_SCANS` (`invalid_format`)
        """
        size = read_dimensions(content)

        if size is None:
            logger.info("Image refused, the header cannot be read.")
            raise UnsupportedMediaTypeException(
                "The image could not be read.", reason=INVALID_FORMAT_REASON
            )

        if is_animated_png(content):
            logger.info("Image refused, it is an animated png.")
            raise UnsupportedMediaTypeException(
                "The image is an animated png, which is not accepted; send a still one.",
                reason=INVALID_FORMAT_REASON,
            )

        if content[:3] == JPEG_SIGNATURE and content.count(b"\xff\xda") > MAX_JPEG_SCANS:
            logger.info("Image refused, the jpeg has too many scans.")
            raise UnsupportedMediaTypeException(
                "The image has too many scans.", reason=INVALID_FORMAT_REASON
            )

        if max(size) > MAX_SIDE or size[0] * size[1] > ImageModerationService._pixel_limit(content):
            logger.info("Image refused, the size is %s.", size)
            raise ImageModerationService._too_many_pixels()

    @staticmethod
    def _decode(content: bytes):
        """Decode the file into the array of the picture

        A jpeg is read in colour: it has no transparency, and the decoder turns it upright by its
        EXIF. A png and a webp keep their transparency, and are turned upright here by the
        orientation of their own EXIF.

        Args:
            content (bytes): image file
        Returns:
            numpy.ndarray: the picture, BGR, or BGRA when it has transparency
        Raises:
            TooManyPixels: what the decoder made is past `MAX_SIDE` or the ceiling of its class
                (`MAX_PIXELS`, `MAX_PIXELS_HEAVY`, `MAX_PIXELS_PROGRESSIVE`,
                `MAX_PIXELS_WEBP_ALPHA`; the header read before the decoding said less)
            ValueError: the decoder gave nothing back. It is checked here, and not left to the
                `AttributeError` of the next line, so that the refusal does not depend on it.
        """
        import cv2  # pylint: disable=import-outside-toplevel
        import numpy  # pylint: disable=import-outside-toplevel

        is_jpeg = content[:3] == JPEG_SIGNATURE
        picture = cv2.imdecode(
            numpy.frombuffer(content, dtype=numpy.uint8),
            cv2.IMREAD_COLOR if is_jpeg else cv2.IMREAD_UNCHANGED,
        )

        if picture is None:
            raise ValueError("not an image")

        height, width = picture.shape[:2]
        limit = (
            MAX_PIXELS_HEAVY
            if picture.dtype == numpy.uint16
            else ImageModerationService._pixel_limit(content)
        )

        # The header said the picture was fine; what the decoder made is the last word.
        if max(height, width) > MAX_SIDE or height * width > limit:
            raise TooManyPixels("the picture is bigger than its header said")

        if picture.dtype != numpy.uint8:
            # A png of 16 bits a channel: the high byte is the 8 bits
            picture = cv2.convertScaleAbs(picture, alpha=255.0 / 65535.0)

        if picture.ndim == 2:
            picture = cv2.cvtColor(picture, cv2.COLOR_GRAY2BGR)
        elif picture.shape[2] == 4 and picture[:, :, 3].min() == 255:
            # Transparency that is not used is not kept: the file is what it was, three channels
            picture = picture[:, :, :3]

        # The flag of transparency in the header of a webp is only a hint (a decoder reads an
        # `ALPH` chunk without it): what the decoder made is the last word. The decoding alone is
        # cheap, the cost is in the encoder, so this does not open the peak.
        if (
            ImageModerationService._is_webp(content)
            and picture.shape[2] == 4
            and height * width > MAX_PIXELS_WEBP_ALPHA
        ):
            raise TooManyPixels("the webp has transparency and is past its ceiling")

        return picture if is_jpeg else ImageModerationService._upright(
            picture, read_orientation(content)
        )

    @staticmethod
    def _upright(picture, orientation: int):
        """The picture turned as its EXIF orientation says it must be shown.

        Args:
            picture (numpy.ndarray): the picture as it is stored
            orientation (int): 1 to 8, as the EXIF numbers them (1 is upright)
        Returns:
            numpy.ndarray: the picture, upright (the same array when it already is)
        """
        import numpy  # pylint: disable=import-outside-toplevel

        if orientation == 1:
            return picture

        transforms = {
            2: lambda image: numpy.flip(image, 1),
            3: lambda image: numpy.rot90(image, 2),
            4: lambda image: numpy.flip(image, 0),
            5: lambda image: numpy.swapaxes(image, 0, 1),
            6: lambda image: numpy.rot90(image, -1),
            7: lambda image: numpy.rot90(numpy.swapaxes(image, 0, 1), 2),
            8: lambda image: numpy.rot90(image, 1),
        }

        return numpy.ascontiguousarray(transforms[orientation](picture))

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
