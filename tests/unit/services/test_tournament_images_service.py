"""
@module: test_tournament_images_service
"""

from pathlib import Path
import shutil
from tempfile import mkdtemp
from unittest import TestCase

from application.services.tournament_images_service import TournamentImagesService
from utils.exceptions.common_exceptions import NotFoundException, TournamentException

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


class TestTournamentImagesService(TestCase):
    """Test TournamentImagesService class"""

    def setUp(self):
        self._folder = mkdtemp()
        self.addCleanup(shutil.rmtree, self._folder, ignore_errors=True)
        self.sut = TournamentImagesService(media_dir=self._folder)
        self.tournaments = Path(self._folder) / "tournaments"

    def test_save_names_the_file_after_the_tournament(self):
        """The uploaded name is never used, so it cannot carry a path"""
        self.sut.save(tournament_id=7, content=PNG, content_type="image/png")

        self.assertTrue((self.tournaments / "7.png").is_file())

    def test_save_replaces_the_art_in_another_format(self):
        """Two files for the same tournament would make the lookup ambiguous"""
        self.sut.save(tournament_id=7, content=PNG, content_type="image/png")
        self.sut.save(tournament_id=7, content=PNG, content_type="image/webp")

        self.assertFalse((self.tournaments / "7.png").exists())
        self.assertTrue((self.tournaments / "7.webp").is_file())

    def test_save_refuses_a_type_that_is_not_an_image(self):
        """A pdf renamed to png is still rejected, the type is what counts"""
        with self.assertRaises(TournamentException):
            self.sut.save(tournament_id=7, content=PNG, content_type="application/pdf")

    def test_save_refuses_a_file_over_the_limit(self):
        """Two megabytes is the ceiling for a store banner"""
        with self.assertRaises(TournamentException):
            self.sut.save(
                tournament_id=7, content=b"0" * (2 * 1024 * 1024 + 1), content_type="image/png"
            )

    def test_find_returns_whichever_format_was_uploaded(self):
        """One URL serves the art, the extension stays an implementation detail"""
        self.sut.save(tournament_id=7, content=PNG, content_type="image/webp")

        self.assertEqual(self.sut.find(tournament_id=7).name, "7.webp")

    def test_find_without_art(self):
        """A tournament with no art answers 404, not an empty file"""
        with self.assertRaises(NotFoundException):
            self.sut.find(tournament_id=7)
