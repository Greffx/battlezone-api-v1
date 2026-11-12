"""
@module: test_player_avatar_service
"""

import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch

from application.domain.models.organizer import Organizer
from application.domain.models.player import Player
from application.domain.models.player_customization import PlayerCustomization
from application.domain.models.user import User
from application.services.player_avatar_service import PlayerAvatarService
from application.services.public_image_storage import BUSY_WAIT, MAX_BYTES
from tests.unit.image_support import fresh_place_locks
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


class TestPlayerAvatarService(TestCase):
    """Photo on disk, extension in the row"""

    def setUp(self):
        fresh_place_locks(self)
        self._folder = TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self._folder.cleanup)
        self.players = Path(self._folder.name) / "players"
        self.row = {"ext": None}
        self.repo = MagicMock()
        self.repo.save_avatar_ext.side_effect = lambda player_id, ext: self.row.update(ext=ext)
        self.repo.get_customization.side_effect = lambda player_id: PlayerCustomization(
            player_id=player_id, avatar_ext=self.row["ext"]
        )
        self.players_repo = MagicMock()
        self.players_repo.get_or_create_by_user.return_value = PLAYER
        self.players_repo.get_by_user_id.return_value = PLAYER
        self.organizers_service = MagicMock()
        self.organizers_service.get_profile.return_value = None
        self.moderation = MagicMock()
        self.moderation.clean.side_effect = lambda content, content_type: content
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

        self.moderation.clean.assert_called_once_with(PNG, "image/png")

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
                self.moderation.clean.side_effect = refusal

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
        self.assertEqual(
            caught.exception.error_message, "The photo must be a jpeg, png or webp image."
        )

    def test_exactly_two_megabytes_are_accepted_and_one_more_byte_is_not(self):
        self.sut.save(USER, PNG + b"0" * (MAX_BYTES - len(PNG)), "image/png")

        with self.assertRaises(PayloadTooLargeException) as caught:
            self.sut.save(USER, PNG + b"0" * (MAX_BYTES - len(PNG) + 1), "image/png")

        self.assertEqual(caught.exception.reason, "too_large")
        self.assertEqual(caught.exception.error_message, "The photo must be 2 MB or smaller.")

    def test_the_row_of_the_player_is_locked_before_the_photo_is_recorded(self):
        """The order of the purchase and of the save of the profile; the other way round, a new
        player doing the three at once deadlocks"""
        self.sut.save(USER, PNG, "image/png")
        self.sut.delete(USER)

        names = [call[0] for call in self.repo.method_calls]
        # The row first, the extension, the commit; then the row again, read under its lock, to
        # tell which files are stale (and released, with nothing to write)
        self.assertEqual(
            names,
            [
                "lock_player",
                "save_avatar_ext",
                "commit",
                "lock_player",
                "get_customization",
                "release",
                "lock_player",
                "save_avatar_ext",
                "commit",
                "lock_player",
                "get_customization",
                "release",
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

    def _read(self, player_id=40):
        """The photo as the controller gets it: the open file and its type, closed at the end."""
        handle, media_type = self.sut.read(player_id)

        with handle:
            return handle.read(), media_type

    def test_read_answers_the_open_file_and_the_type(self):
        self.sut.save(USER, WEBP, "image/webp")

        handle, media_type = self.sut.read(40)
        self.addCleanup(handle.close)

        self.assertEqual((handle.read(), media_type), (WEBP, "image/webp"))
        self.assertEqual(handle.mode, "rb")

    def test_read_answers_each_format_with_its_own_type(self):
        for content, content_type in (
            (JPEG, "image/jpeg"),
            (PNG, "image/png"),
            (WEBP, "image/webp"),
        ):
            with self.subTest(content_type):
                self.sut.save(USER, content, content_type)

                self.assertEqual(self._read(), (content, content_type))

    def test_read_is_a_404_for_the_photo_of_a_deleted_player(self):
        """The file is on disk and the row still points at it, but the player is gone: the
        public URL is guessable by id, so it must answer 404 all the same"""
        self.sut.save(USER, PNG, "image/png")
        self.repo.get_customization.return_value = PlayerCustomization(
            player_id=40, avatar_ext="png"
        )
        self.players_repo.get_by_id.return_value = None

        with self.assertRaises(NotFoundException):
            self.sut.read(40)

    def test_erase_for_user_removes_every_photo_file_of_the_player(self):
        """Whatever the format it was uploaded in, no file of the player is left once the
        row of the deleted account points at no photo"""
        self.sut.save(USER, PNG, "image/png")
        self.assertTrue((self.players / "40.png").is_file())
        self.repo.get_customization.return_value = PlayerCustomization(
            player_id=40, avatar_ext=None
        )

        self.sut.erase_for_user(USER)

        self.assertFalse((self.players / "40.png").exists())

    def test_erase_for_user_without_a_player_profile_does_nothing(self):
        """An account that never became a player has no photo to erase"""
        self.players_repo.get_by_user_id.return_value = None

        self.sut.erase_for_user(USER)

        self.players_repo.get_by_user_id.assert_called_once_with(user_id=USER.id)

    def test_read_is_a_404_without_a_row_without_a_photo_or_without_the_file(self):
        for custom in (
            None,
            PlayerCustomization(player_id=40),
            PlayerCustomization(player_id=40, avatar_ext="png"),
        ):
            with self.subTest(custom=custom):
                self.repo.get_customization.side_effect = None
                self.repo.get_customization.return_value = custom

                with self.assertRaises(NotFoundException):
                    self.sut.read(40)

    def test_read_does_not_open_a_file_for_an_extension_that_is_not_a_picture_format(self):
        """The row is trusted only as far as the three formats: a stray value opens nothing"""
        self.players.mkdir(parents=True)
        (self.players / "40.gif").write_bytes(b"GIF")

        for extension in ("gif", "../x", ""):
            self.repo.get_customization.side_effect = None
            self.repo.get_customization.return_value = PlayerCustomization(
                player_id=40, avatar_ext=extension
            )

            with self.subTest(extension):
                with patch("application.services.public_image_storage.open", create=True) as opened:
                    with self.assertRaises(NotFoundException):
                        self.sut.read(40)

                opened.assert_not_called()

    def test_read_asks_the_row_again_when_the_file_was_swapped_under_it(self):
        """The row says png, an upload swaps it for a jpg between the row and the file"""
        self.sut.save(USER, PNG, "image/png")
        answers = iter(["png", "jpg"])
        (self.players / "40.jpg").write_bytes(JPEG)
        (self.players / "40.png").unlink()
        self.repo.get_customization.side_effect = lambda player_id: PlayerCustomization(
            player_id=player_id, avatar_ext=next(answers)
        )

        self.assertEqual(self._read(), (JPEG, "image/jpeg"))

    def test_read_waits_for_a_photo_in_use_and_opens_it(self):
        """On Windows a file being replaced is refused for a moment: four refusals, then it opens"""
        self.sut.save(USER, PNG, "image/png")
        real_open = open
        attempts = []

        def busy_four_times(path, mode="r"):
            attempts.append(1)

            if len(attempts) < 5:
                raise PermissionError("in use")

            return real_open(path, mode)

        with patch("application.services.public_image_storage.open", busy_four_times, create=True):
            with patch("application.services.public_image_storage.IS_WINDOWS", True):
                with patch("application.services.public_image_storage.time.sleep") as sleep:
                    self.assertEqual(self._read(), (PNG, "image/png"))

        self.assertEqual(len(attempts), 5)
        self.assertEqual([call.args for call in sleep.call_args_list], [(BUSY_WAIT,)] * 4)

    def test_read_gives_up_after_three_tries(self):
        self.repo.get_customization.side_effect = lambda player_id: PlayerCustomization(
            player_id=player_id, avatar_ext="png"
        )

        with self.assertRaises(NotFoundException):
            self.sut.read(40)

        self.assertEqual(self.repo.get_customization.call_count, 3)

    def test_the_photo_is_stored_encoded_again_and_not_as_it_came(self):
        """The moderation gives back the picture without its metadata: that is what is written"""
        self.moderation.clean.side_effect = lambda content, content_type: b"CLEAN"

        self.sut.save(USER, PNG, "image/png")

        self.assertEqual((self.players / "40.png").read_bytes(), b"CLEAN")

    def test_the_extension_of_the_row_after_the_commit_is_the_one_that_stays(self):
        """Another request wrote a jpg while this one wrote a png: the row says jpg, the png goes"""
        (self.players).mkdir(parents=True)
        (self.players / "40.jpg").write_bytes(JPEG)

        def commit_after_another_upload():
            self.row["ext"] = "jpg"

        self.repo.commit.side_effect = commit_after_another_upload
        self.sut.save(USER, PNG, "image/png")

        self.assertEqual(sorted(path.name for path in self.players.iterdir()), ["40.jpg"])

    def test_two_uploads_in_two_formats_at_once_leave_the_file_the_row_points_at(self):
        """The first upload is held in its commit while the second one starts: the second waits
        for the place, so neither removes the file of the other and the row stays truthful"""
        in_commit = threading.Event()
        let_go = threading.Event()
        second_started = threading.Event()
        first_commit = {"done": False}

        def commit():
            if not first_commit["done"]:
                first_commit["done"] = True
                in_commit.set()
                let_go.wait(timeout=10)

        self.repo.commit.side_effect = commit
        errors = []

        def upload(content, content_type, started=None):
            try:
                if started:
                    started.set()

                self.sut.save(USER, content, content_type)
            except Exception as exc:  # pylint: disable=broad-exception-caught
                errors.append(exc)

        first = threading.Thread(daemon=True, target=upload, args=(JPEG, "image/jpeg"))
        second = threading.Thread(
            daemon=True, target=upload, args=(PNG, "image/png", second_started)
        )
        first.start()
        self.assertTrue(in_commit.wait(timeout=10))
        second.start()
        self.assertTrue(second_started.wait(timeout=10))
        # The second one has no place to write while the first holds it: nothing of it is on disk
        # (a moment is given to it to write, as it would without the lock)
        threading.Event().wait(0.2)
        self.assertEqual(sorted(path.name for path in self.players.iterdir()), ["40.jpg"])
        let_go.set()
        first.join(timeout=20)
        self.assertFalse(first.is_alive())
        second.join(timeout=20)
        self.assertFalse(second.is_alive())

        self.assertEqual(errors, [])
        self.assertEqual(self.row["ext"], "png")
        self.assertEqual(sorted(path.name for path in self.players.iterdir()), ["40.png"])

    def test_the_lock_of_the_place_is_held_while_the_file_the_row_and_the_removal_are_done(self):
        storage = __import__("application.services.public_image_storage", fromlist=["x"])
        held = []

        def held_now():
            return any(lock._is_owned() for lock in storage.PLACE_LOCKS)  # pylint: disable=W0212

        def spy_row(unused_player_id, ext):
            held.append(("row", held_now()))
            self.row["ext"] = ext

        def spy_remove(folder, stem, keep=None):
            held.append(("remove", held_now()))
            return real_remove(folder, stem, keep=keep)

        real_remove = storage.remove_public_images
        self.repo.save_avatar_ext.side_effect = spy_row

        with patch("application.services.player_avatar_service.remove_public_images", spy_remove):
            self.sut.save(USER, PNG, "image/png")
            self.sut.delete(USER)

        self.assertEqual(held, [("row", True), ("remove", True), ("row", True), ("remove", True)])
