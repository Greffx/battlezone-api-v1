"""
@module: test_flagged_content_service
"""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock

import cv2
import numpy

from application.services.flagged_content_service import FlaggedContentService
from application.services.image_moderation_service import ImageModerationService
from utils.exceptions.common_exceptions import UnsupportedMediaTypeException


class TestFlaggedContentService(TestCase):
    """What is stored and the filters of today would refuse"""

    def setUp(self):
        self._folder = TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self._folder.cleanup)
        self.media = Path(self._folder.name)
        self.repo = MagicMock()
        self.moderation = MagicMock()
        self.sut = FlaggedContentService(
            repo=self.repo, moderation=self.moderation, media_dir=self._folder.name
        )

    def _store(self, folder: str, name: str) -> None:
        (self.media / folder).mkdir(exist_ok=True)
        (self.media / folder / name).write_bytes(b"picture")

    def test_the_names_listed_are_only_the_ones_the_filter_refuses(self):
        self.repo.list_public_names.return_value = [
            {"kind": "company", "id": 1, "name": "Loja do Pinto"},
            {"kind": "tournament", "id": 2, "name": "Torneio Nazista"},
            {"kind": "user", "id": 3, "name": "f u c k"},
            {"kind": "organizer", "id": 4, "name": None},
        ]

        found = list(self.sut.list_flagged_names())

        self.assertEqual(
            [(item.kind, item.ref, item.value, item.reason) for item in found],
            [("tournament", 2, "Torneio Nazista", "nazism"), ("user", 3, "f u c k", "profanity")],
        )

    def test_the_pictures_listed_are_the_ones_the_model_refuses_with_class_and_score(self):
        self._store("players", "9.png")
        self._store("companies", "4.webp")
        self.moderation.find_unsafe.side_effect = lambda content: {
            "class": "ANUS_EXPOSED",
            "score": 0.8123,
        }

        found = list(self.sut.list_flagged_images())

        self.assertEqual(
            [(item.kind, item.ref, item.value, item.reason) for item in found],
            [
                ("player_image", 9, "players/9.png", "ANUS_EXPOSED 0.81"),
                ("company_image", 4, "companies/4.webp", "ANUS_EXPOSED 0.81"),
            ],
        )

    def test_a_picture_that_is_fine_is_not_listed(self):
        self._store("tournaments", "7.jpg")
        self.moderation.find_unsafe.return_value = None

        self.assertEqual(list(self.sut.list_flagged_images()), [])

    def test_a_file_that_does_not_decode_is_listed_as_an_invalid_format(self):
        self._store("tournaments", "7.jpg")
        self.moderation.find_unsafe.side_effect = UnsupportedMediaTypeException(
            "x", reason="invalid_format"
        )

        (item,) = list(self.sut.list_flagged_images())

        self.assertEqual(
            (item.kind, item.ref, item.reason), ("tournament_image", 7, "invalid_format")
        )

    def test_what_is_not_a_stored_picture_is_left_alone(self):
        """Other extensions and names that are not an id are not the upload services files"""
        self._store("players", "notes.txt")
        self._store("players", "abc.png")
        self._store("players", "5.gif")

        self.assertEqual(list(self.sut.list_flagged_images()), [])
        self.moderation.find_unsafe.assert_not_called()

    def test_a_file_that_cannot_be_read_is_listed_and_the_rest_goes_on(self):
        self._store("players", "1.png")
        self._store("players", "2.png")
        self.moderation.find_unsafe.side_effect = [
            OSError("permission denied"),
            {"class": "ANUS_EXPOSED", "score": 0.9},
        ]

        found = list(self.sut.list_flagged_images())

        self.assertEqual(
            [(item.ref, item.reason) for item in found],
            [(1, "unreadable"), (2, "ANUS_EXPOSED 0.90")],
        )

    def test_a_missing_folder_is_not_an_error(self):
        self.assertEqual(list(self.sut.list_flagged_images()), [])

    def test_nothing_is_changed_on_disk(self):
        self._store("players", "9.png")
        self.moderation.find_unsafe.return_value = {"class": "ANUS_EXPOSED", "score": 0.9}

        list(self.sut.list_flagged_images())

        self.assertTrue((self.media / "players" / "9.png").is_file())


class TestFlaggedContentWithTheRealLimits(TestCase):
    """The listing reads files with the same limits of size as the upload"""

    def test_a_stored_picture_past_the_limit_is_listed_without_being_decoded(self):
        with TemporaryDirectory() as folder:
            (Path(folder) / "companies").mkdir()
            _, strip = cv2.imencode(".png", numpy.full((2000, 32000, 3), 128, numpy.uint8))
            (Path(folder) / "companies" / "4.png").write_bytes(strip.tobytes())
            detector = MagicMock()
            sut = FlaggedContentService(
                repo=MagicMock(),
                moderation=ImageModerationService(detector=detector),
                media_dir=folder,
            )

            (item,) = list(sut.list_flagged_images())

            self.assertEqual(
                (item.kind, item.ref, item.reason), ("company_image", 4, "invalid_format")
            )
            detector.detect.assert_not_called()
