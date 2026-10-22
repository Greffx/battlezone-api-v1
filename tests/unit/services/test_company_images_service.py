"""
@module: test_company_images_service
"""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from application.services.company_images_service import CompanyImagesService
from application.services.tournament_images_service import TournamentImagesService
from utils.exceptions.common_exceptions import CompanyException, NotFoundException

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


class TestCompanyImagesService(TestCase):
    """Test CompanyImagesService class"""

    def setUp(self):
        self._folder = TemporaryDirectory()
        self.addCleanup(self._folder.cleanup)
        self.sut = CompanyImagesService(media_dir=self._folder.name)
        self.companies = Path(self._folder.name) / "companies"

    def test_save_names_the_file_after_the_company(self):
        """The uploaded name is never used, so it cannot carry a path"""
        self.sut.save(company_id=7, content=PNG, content_type="image/png")

        self.assertTrue((self.companies / "7.png").is_file())

    def test_the_picture_does_not_share_a_folder_with_the_tournament_art(self):
        """Company 7 and tournament 7 both exist, and must not collide.

        One folder would mean whichever was uploaded second overwriting the
        other, and the wrong picture being served for the rest of time.
        """
        tournaments = TournamentImagesService(media_dir=self._folder.name)

        self.sut.save(company_id=7, content=PNG, content_type="image/png")
        tournaments.save(tournament_id=7, content=PNG, content_type="image/png")

        self.assertTrue((self.companies / "7.png").is_file())
        self.assertTrue(
            (Path(self._folder.name) / "tournaments" / "7.png").is_file()
        )
        self.assertNotEqual(
            self.sut.find(company_id=7), tournaments.find(tournament_id=7)
        )

    def test_save_replaces_the_picture_in_another_format(self):
        """Two files for the same store would make the lookup ambiguous"""
        self.sut.save(company_id=7, content=PNG, content_type="image/png")
        self.sut.save(company_id=7, content=PNG, content_type="image/webp")

        self.assertFalse((self.companies / "7.png").exists())
        self.assertTrue((self.companies / "7.webp").is_file())

    def test_save_refuses_a_type_that_is_not_an_image(self):
        """A pdf renamed to png is still rejected, the type is what counts"""
        with self.assertRaises(CompanyException):
            self.sut.save(company_id=7, content=PNG, content_type="application/pdf")

    def test_save_refuses_a_file_over_the_limit(self):
        """Two megabytes is the ceiling for a store picture"""
        with self.assertRaises(CompanyException):
            self.sut.save(
                company_id=7,
                content=b"0" * (2 * 1024 * 1024 + 1),
                content_type="image/png",
            )

    def test_find_returns_whichever_format_was_uploaded(self):
        """One URL serves it, the extension stays an implementation detail"""
        self.sut.save(company_id=7, content=PNG, content_type="image/webp")

        self.assertEqual(self.sut.find(company_id=7).name, "7.webp")

    def test_find_without_a_picture(self):
        """A store with no picture answers 404, not an empty file"""
        with self.assertRaises(NotFoundException):
            self.sut.find(company_id=7)

    def test_exists_answers_the_wallet_without_raising(self):
        """The wallet asks about several stores at once and cannot catch 404s"""
        self.sut.save(company_id=7, content=PNG, content_type="image/png")

        self.assertTrue(self.sut.exists(company_id=7))
        self.assertFalse(self.sut.exists(company_id=8))
