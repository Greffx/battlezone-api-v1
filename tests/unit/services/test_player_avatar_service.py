"""
@module: test_player_avatar_service
"""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock

from application.domain.models.organizer import Organizer
from application.domain.models.player import Player
from application.domain.models.player_customization import PlayerCustomization
from application.domain.models.user import User
from application.services.player_avatar_service import (
    MAX_BYTES,
    PlayerAvatarService,
    matches_signature,
)
from utils.exceptions.common_exceptions import (
    ForbiddenException,
    NotFoundException,
    ExternalServiceException,
    PayloadTooLargeException,
    UnprocessableException,
    UnsupportedMediaTypeException,
)

USER = User(id=1, name="Gilson", email="gilson@email.com", phone="5551999", status=True)
PLAYER = Player(id=40, user_id=1, name="Gilson")
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"0" * 64
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"0" * 64


class TestSignatures(TestCase):
    """The first bytes must be the ones of the declared type"""

    def test_each_type_accepts_its_own_bytes_only(self):
        self.assertTrue(matches_signature("image/png", PNG))
        self.assertTrue(matches_signature("image/jpeg", JPEG))
        self.assertTrue(matches_signature("image/webp", WEBP))
        self.assertFalse(matches_signature("image/png", JPEG))
        self.assertFalse(matches_signature("image/jpeg", WEBP))
        self.assertFalse(matches_signature("image/webp", b"RIFF\x00\x00\x00\x00WAVEfmt "))
        self.assertFalse(matches_signature("image/gif", b"GIF89a"))

    def test_the_whole_signature_counts_not_its_first_bytes(self):
        """FF D8 without the third byte is not a JPEG, 89 50 4E without the G is not a PNG"""
        self.assertTrue(matches_signature("image/jpeg", b"\xff\xd8\xff"))
        self.assertFalse(matches_signature("image/jpeg", b"\xff\xd8\x00"))
        self.assertFalse(matches_signature("image/jpeg", b"\xff\xd8"))
        self.assertTrue(matches_signature("image/png", b"\x89PNG"))
        self.assertFalse(matches_signature("image/png", b"\x89PN\x00"))
        self.assertFalse(matches_signature("image/png", b"\x89PN"))

    def test_text_is_not_an_image(self):
        for content_type in ("image/png", "image/jpeg", "image/webp"):
            with self.subTest(content_type):
                self.assertFalse(matches_signature(content_type, b"just some text"))

    def test_a_file_shorter_than_its_signature_is_not_an_image(self):
        self.assertFalse(matches_signature("image/webp", b"RIFF"))
        self.assertFalse(matches_signature("image/png", b""))


class TestPlayerAvatarService(TestCase):
    """Photo on disk, extension in the row"""

    def setUp(self):
        self._folder = TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self._folder.cleanup)
        self.players = Path(self._folder.name) / "players"
        self.repo = MagicMock()
        self.players_repo = MagicMock()
        self.players_repo.get_or_create_by_user.return_value = PLAYER
        self.players_repo.get_by_user_id.return_value = PLAYER
        self.organizers_service = MagicMock()
        self.organizers_service.get_profile.return_value = None
        self.moderation = MagicMock()
        self.sut = PlayerAvatarService(
            repo=self.repo,
            players_repo=self.players_repo,
            organizers_service=self.organizers_service,
            media_dir=self._folder.name,
            moderation=self.moderation,
        )

    def test_save_names_the_file_after_the_player_and_records_the_extension(self):
        self.sut.save(USER, PNG, "image/png")

        self.assertEqual((self.players / "40.png").read_bytes(), PNG)
        self.repo.save_avatar_ext.assert_called_once_with(40, "png")
        self.repo.commit.assert_called_once()

    def test_save_creates_the_player_when_there_is_none(self):
        self.sut.save(USER, JPEG, "image/jpeg")

        self.players_repo.get_or_create_by_user.assert_called_once_with(user=USER)

    def test_save_replaces_a_photo_in_another_format(self):
        self.sut.save(USER, PNG, "image/png")
        self.sut.save(USER, WEBP, "image/webp")

        self.assertFalse((self.players / "40.png").exists())
        self.assertTrue((self.players / "40.webp").is_file())
        self.repo.save_avatar_ext.assert_called_with(40, "webp")

    def test_save_keeps_the_same_extension_file(self):
        self.sut.save(USER, PNG, "image/png")
        self.sut.save(USER, PNG + b"1", "image/png")

        self.assertEqual((self.players / "40.png").read_bytes(), PNG + b"1")

    def test_a_png_with_the_bytes_of_a_text_is_refused_and_nothing_is_written(self):
        with self.assertRaises(UnsupportedMediaTypeException) as caught:
            self.sut.save(USER, b"<script>alert(1)</script>", "image/png")

        self.assertEqual(caught.exception.reason, "invalid_format")
        self.assertFalse(self.players.exists())
        self.repo.save_avatar_ext.assert_not_called()

    def test_the_photo_goes_through_the_moderation_before_the_player_or_the_disk(self):
        self.sut.save(USER, PNG, "image/png")

        self.moderation.check.assert_called_once_with(PNG)

    def test_a_refused_photo_creates_no_player_writes_no_file_and_keeps_the_previous_one(self):
        """Adult content (422) and a moderation that is down (503) both stop at the door"""
        self.sut.save(USER, PNG, "image/png")
        self.players_repo.get_or_create_by_user.reset_mock()
        self.repo.save_avatar_ext.reset_mock()

        for refusal in (
            UnprocessableException("x", reason="unsafe_image"),
            ExternalServiceException("x", reason="moderation_unavailable"),
        ):
            with self.subTest(refusal.reason):
                self.moderation.check.side_effect = refusal

                with self.assertRaises(type(refusal)):
                    self.sut.save(USER, WEBP, "image/webp")

                self.assertEqual((self.players / "40.png").read_bytes(), PNG)
                self.assertFalse((self.players / "40.webp").exists())
                self.players_repo.get_or_create_by_user.assert_not_called()
                self.repo.save_avatar_ext.assert_not_called()

    def test_the_bytes_of_one_type_under_the_name_of_another_are_refused(self):
        with self.assertRaises(UnsupportedMediaTypeException):
            self.sut.save(USER, JPEG, "image/png")

    def test_a_type_that_is_not_accepted_is_refused(self):
        with self.assertRaises(UnsupportedMediaTypeException) as caught:
            self.sut.save(USER, b"GIF89a" + b"0" * 64, "image/gif")

        self.assertEqual(caught.exception.reason, "invalid_format")

    def test_exactly_two_megabytes_are_accepted_and_one_more_byte_is_not(self):
        self.sut.save(USER, PNG + b"0" * (MAX_BYTES - len(PNG)), "image/png")

        with self.assertRaises(PayloadTooLargeException) as caught:
            self.sut.save(USER, PNG + b"0" * (MAX_BYTES - len(PNG) + 1), "image/png")

        self.assertEqual(caught.exception.reason, "too_large")

    def test_the_row_of_the_player_is_locked_before_the_photo_is_recorded(self):
        """The order of the purchase and of the save of the profile; the other way round, a new
        player doing the three at once deadlocks"""
        self.sut.save(USER, PNG, "image/png")
        self.sut.delete(USER)

        names = [call[0] for call in self.repo.method_calls]
        self.assertEqual(
            names,
            [
                "lock_player", "save_avatar_ext", "commit",
                "lock_player", "save_avatar_ext", "commit",
            ],
        )
        self.repo.lock_player.assert_called_with(40)

    def test_a_failure_writing_the_row_rolls_back(self):
        self.repo.save_avatar_ext.side_effect = RuntimeError("down")

        with self.assertRaises(RuntimeError):
            self.sut.save(USER, PNG, "image/png")

        self.repo.commit.assert_not_called()
        self.repo.release.assert_called_once()

    def test_an_organizer_cannot_have_a_photo(self):
        self.organizers_service.get_profile.return_value = Organizer(
            id=1, user_id=1, name="Gilson", email="gilson@email.com"
        )

        with self.assertRaises(ForbiddenException):
            self.sut.save(USER, PNG, "image/png")

        with self.assertRaises(ForbiddenException):
            self.sut.delete(USER)

    def test_delete_removes_the_file_and_clears_the_extension(self):
        self.sut.save(USER, PNG, "image/png")

        self.sut.delete(USER)

        self.assertFalse((self.players / "40.png").exists())
        self.repo.save_avatar_ext.assert_called_with(40, None)

    def test_delete_without_a_photo_or_a_player_is_a_no_op(self):
        self.sut.delete(USER)
        self.players_repo.get_by_user_id.return_value = None
        self.sut.delete(USER)

        self.repo.commit.assert_called_once()

    def test_find_answers_the_file_and_its_type(self):
        self.sut.save(USER, WEBP, "image/webp")
        self.repo.get_customization.return_value = PlayerCustomization(
            player_id=40, avatar_ext="webp"
        )

        path, media_type = self.sut.find(40)

        self.assertEqual((path, media_type), (self.players / "40.webp", "image/webp"))

    def test_find_is_a_404_without_a_row_without_a_photo_or_without_the_file(self):
        for custom in (
            None,
            PlayerCustomization(player_id=40),
            PlayerCustomization(player_id=40, avatar_ext="png"),
        ):
            with self.subTest(custom=custom):
                self.repo.get_customization.return_value = custom

                with self.assertRaises(NotFoundException):
                    self.sut.find(40)
