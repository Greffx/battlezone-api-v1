"""
@module: test_tournament_images_service
"""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock

from application.services.public_image_storage import MAX_BYTES
from application.services.tournament_images_service import TournamentImagesService
from utils.exceptions.common_exceptions import (
    ExternalServiceException,
    NotFoundException,
    PayloadTooLargeException,
    UnprocessableException,
    UnsupportedMediaTypeException,
)

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
WEBP = b"RIFF\x00\x00\x00\x00WEBP" + b"0" * 64


class TestTournamentImagesService(TestCase):
    """Test TournamentImagesService class"""

    def setUp(self):
        self._folder = TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self._folder.cleanup)
        self.moderation = MagicMock()
        self.moderation.clean.side_effect = lambda content, content_type: content
        self.sut = TournamentImagesService(
            media_dir=self._folder.name, moderation=self.moderation
        )
        self.tournaments = Path(self._folder.name) / "tournaments"

    def test_save_names_the_file_after_the_tournament(self):
        """The uploaded name is never used, so it cannot carry a path"""
        self.sut.save(tournament_id=7, content=PNG, content_type="image/png")

        self.assertTrue((self.tournaments / "7.png").is_file())

    def test_save_replaces_the_art_in_another_format(self):
        """Two files for the same tournament would make the lookup ambiguous"""
        self.sut.save(tournament_id=7, content=PNG, content_type="image/png")
        self.sut.save(tournament_id=7, content=WEBP, content_type="image/webp")

        self.assertFalse((self.tournaments / "7.png").exists())
        self.assertTrue((self.tournaments / "7.webp").is_file())

    def test_save_refuses_a_type_that_is_not_an_image(self):
        """A pdf renamed to png is still rejected, the type is what counts"""
        with self.assertRaises(UnsupportedMediaTypeException) as caught:
            self.sut.save(tournament_id=7, content=PNG, content_type="application/pdf")

        self.assertEqual(caught.exception.reason, "invalid_format")

    def test_save_refuses_a_file_that_only_claims_to_be_an_image(self):
        """The type is the client word: a page sent as png is not stored"""
        with self.assertRaises(UnsupportedMediaTypeException) as caught:
            self.sut.save(
                tournament_id=7,
                content=b"<html><script>alert(1)</script></html>",
                content_type="image/png",
            )

        self.assertEqual(caught.exception.reason, "invalid_format")
        self.moderation.clean.assert_not_called()

        with self.assertRaises(NotFoundException):
            self.sut.find(tournament_id=7)

    def test_save_refuses_a_file_over_the_limit(self):
        """Two megabytes is the ceiling"""
        with self.assertRaises(PayloadTooLargeException) as caught:
            self.sut.save(
                tournament_id=7,
                content=PNG + b"0" * (2 * 1024 * 1024),
                content_type="image/png",
            )

        self.assertEqual(caught.exception.reason, "too_large")
        self.moderation.clean.assert_not_called()

    def test_a_refused_art_creates_no_folder(self):
        for refusal in (
            UnprocessableException("x", reason="unsafe_image"),
            ExternalServiceException("x", reason="moderation_unavailable"),
        ):
            with self.subTest(refusal.reason):
                self.moderation.clean.side_effect = refusal

                with self.assertRaises(type(refusal)):
                    self.sut.save(tournament_id=9, content=PNG, content_type="image/png")

                self.assertFalse(self.tournaments.exists())

    def test_exactly_two_megabytes_are_accepted_and_one_more_byte_is_not(self):
        self.sut.save(
            tournament_id=7, content=PNG + b"0" * (MAX_BYTES - len(PNG)), content_type="image/png"
        )

        with self.assertRaises(PayloadTooLargeException):
            self.sut.save(
                tournament_id=7,
                content=PNG + b"0" * (MAX_BYTES - len(PNG) + 1),
                content_type="image/png",
            )

    def test_the_art_goes_through_the_moderation_before_it_is_written(self):
        self.sut.save(tournament_id=7, content=PNG, content_type="image/png")

        self.moderation.clean.assert_called_once_with(PNG, "image/png")

    def test_a_refused_art_writes_nothing_and_keeps_the_previous_one(self):
        """Adult content (422) and a moderation that is down (503) both stop before the disk"""
        self.sut.save(tournament_id=7, content=PNG, content_type="image/png")

        for refusal in (
            UnprocessableException("x", reason="unsafe_image"),
            ExternalServiceException("x", reason="moderation_unavailable"),
        ):
            with self.subTest(refusal.reason):
                self.moderation.clean.side_effect = refusal

                with self.assertRaises(type(refusal)):
                    self.sut.save(tournament_id=7, content=WEBP, content_type="image/webp")

                self.assertTrue((self.tournaments / "7.png").is_file())
                self.assertFalse((self.tournaments / "7.webp").exists())

    def test_find_returns_whichever_format_was_uploaded(self):
        """One URL serves the art, the extension stays an implementation detail"""
        self.sut.save(tournament_id=7, content=WEBP, content_type="image/webp")

        self.assertEqual(self.sut.find(tournament_id=7).name, "7.webp")

    def test_find_without_art(self):
        """A tournament with no art answers 404, not an empty file"""
        with self.assertRaises(NotFoundException):
            self.sut.find(tournament_id=7)
