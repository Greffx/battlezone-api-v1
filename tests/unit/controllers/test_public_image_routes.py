"""
@module: test_public_image_routes

The three public routes that serve a picture (the photo of a player, the picture of a store, the
art of a tournament), with the real services over a folder made for the test: the file that was
written comes back with its bytes, its type and its tag, in each of the three formats.
"""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from application.domain.models.player_customization import PlayerCustomization
from application.services.player_avatar_service import PlayerAvatarService
from main import app

FORMATS = (
    ("jpg", "image/jpeg", b"\xff\xd8\xff\xe0JPEG BYTES"),
    ("png", "image/png", b"\x89PNG\r\n\x1a\nPNG BYTES"),
    ("webp", "image/webp", b"RIFF\x24\x00\x00\x00WEBPWEBP BYTES"),
)


class TestThePublicPictureRoutes(TestCase):
    """What comes back for each folder, id and format"""

    def setUp(self):
        self._temp = TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self._temp.cleanup)
        self.media = Path(self._temp.name)
        environment = patch.dict(os.environ, {"MEDIA_DIR": self._temp.name})
        environment.start()
        self.addCleanup(environment.stop)
        self.repo = MagicMock()
        service = patch(
            "api.controllers.player_customization_controller.PlayerAvatarService",
            lambda: PlayerAvatarService(
                repo=self.repo,
                players_repo=MagicMock(),
                organizers_service=MagicMock(),
                media_dir=self._temp.name,
            ),
        )
        service.start()
        self.addCleanup(service.stop)
        self.client = TestClient(app)

    def _routes(self):
        """(label, url, folder, id) of each route"""
        return (
            ("company", "/companies/10/image", "companies", "10"),
            ("tournament", "/tournaments/10/image", "tournaments", "10"),
            ("avatar", "/players/10/avatar", "players", "10"),
        )

    def _put(self, folder, stem, extension, content):
        (self.media / folder).mkdir(exist_ok=True)

        for other in ("jpg", "png", "webp"):
            (self.media / folder / f"{stem}.{other}").unlink(missing_ok=True)

        (self.media / folder / f"{stem}.{extension}").write_bytes(content)
        self.repo.get_customization.side_effect = lambda player_id: PlayerCustomization(
            player_id=player_id, avatar_ext=extension
        )

    def test_each_route_gives_back_the_file_of_each_format_with_its_type(self):
        for label, url, folder, stem in self._routes():
            for extension, media_type, content in FORMATS:
                with self.subTest(route=label, extension=extension):
                    self._put(folder, stem, extension, content)

                    response = self.client.get(url)

                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.content, content)
                    self.assertEqual(response.headers["content-type"], media_type)
                    self.assertEqual(response.headers["content-length"], str(len(content)))
                    self.assertEqual(response.headers["x-content-type-options"], "nosniff")
                    self.assertEqual(response.headers["cache-control"], "no-cache")
                    self.assertRegex(response.headers["etag"], r'^"[0-9a-f]+-[0-9a-f]+"$')

    def test_the_tag_of_the_first_answer_makes_the_second_a_304_without_a_body(self):
        for label, url, folder, stem in self._routes():
            for extension, _, content in FORMATS:
                with self.subTest(route=label, extension=extension):
                    self._put(folder, stem, extension, content)
                    tag = self.client.get(url).headers["etag"]

                    again = self.client.get(url, headers={"If-None-Match": tag})
                    other = self.client.get(url, headers={"If-None-Match": '"0-0"'})

                    self.assertEqual(again.status_code, 304)
                    self.assertEqual(again.content, b"")
                    self.assertEqual(again.headers["etag"], tag)
                    self.assertEqual(other.status_code, 200)
                    self.assertEqual(other.content, content)

    def test_the_tag_changes_when_the_picture_is_replaced(self):
        for label, url, folder, stem in self._routes():
            with self.subTest(route=label):
                self._put(folder, stem, "png", FORMATS[1][2])
                first = self.client.get(url).headers["etag"]

                self._put(folder, stem, "png", FORMATS[1][2] + b"MORE")

                self.assertNotEqual(self.client.get(url).headers["etag"], first)

    def test_a_picture_that_is_not_there_is_404(self):
        for label, url, _, _ in self._routes():
            with self.subTest(route=label):
                self.repo.get_customization.side_effect = None
                self.repo.get_customization.return_value = None

                self.assertEqual(self.client.get(url).status_code, 404)

    def test_the_picture_that_replaced_another_format_is_the_one_served(self):
        for label, url, folder, stem in self._routes():
            with self.subTest(route=label):
                self._put(folder, stem, "jpg", FORMATS[0][2])
                self.assertEqual(self.client.get(url).headers["content-type"], "image/jpeg")

                self._put(folder, stem, "webp", FORMATS[2][2])
                self.assertEqual(self.client.get(url).headers["content-type"], "image/webp")

    def test_no_file_stays_open_after_the_answers(self):
        """The file is closed when the body is sent, so the next upload can replace it (Windows)"""
        for label, url, folder, stem in self._routes():
            with self.subTest(route=label):
                self._put(folder, stem, "png", FORMATS[1][2])
                opened = []
                real_open = open

                def spy(path, mode="r", record=opened.append, real_open=real_open):
                    handle = real_open(path, mode)
                    record(handle)
                    return handle

                with patch("application.services.public_image_storage.open", spy, create=True):
                    with patch("application.services.player_avatar_service.open", spy, create=True):
                        tag = self.client.get(url).headers["etag"]
                        self.client.get(url, headers={"If-None-Match": tag})

                self.assertEqual(len(opened), 2)
                self.assertTrue(all(handle.closed for handle in opened))
                # nothing holds the file: it can be replaced
                (self.media / folder / f"{stem}.png").write_bytes(b"replaced")
