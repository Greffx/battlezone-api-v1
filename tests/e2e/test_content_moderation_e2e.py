"""
@module e2e.test_content_moderation_e2e

End-to-end of the filters of BP-73: an offensive name is a 422 with the type `offensive_name` and
changes nothing, and an upload that the moderation refuses is a 422 `unsafe_image` that keeps the
picture it had. The real app and the real database; skips when there is no Postgres.

The NudeNet model is the one thing simulated, and only in the refusals: no explicit picture is
kept anywhere, so the detector is told what to find. The accepted uploads run the real model.
The pictures go to a temporary folder, never to the `media` of the app, and the seeded store is
handed back as it was found.
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from application.services.flagged_content_service import FlaggedContentService
from application.services.image_moderation_service import ImageModerationService
from main import app
from tests.e2e.e2e_support import (
    E2ETestCase,
    company_row,
    database_available,
    plain_image,
    purge_account,
    restore_company,
    tournament_payload,
)
from utils.sql_db_utils import DbUtils

HAS_DATABASE = database_available()

OFFENSIVE = "Hitler Oficial"
SIGNUP_EMAIL = "e2e-moderation@example.com"
PNG = plain_image(".png")
WEBP = plain_image(".webp")


def _detector_finding(name: str, score: float) -> MagicMock:
    """A detector that finds one thing in any picture."""
    detector = MagicMock()
    detector.detect.return_value = [{"class": name, "score": score, "box": [0, 0, 1, 1]}]

    return detector


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestOffensiveNameE2E(E2ETestCase):
    """The refusals of a name, and that the old name stays"""

    def setUp(self):
        super().setUp()
        self.stored = company_row(self.company_id)
        self.addCleanup(restore_company, self.company_id, self.stored)

    def test_a_signup_with_an_offensive_name_is_422_with_the_type_and_creates_nothing(self):
        purge_account(SIGNUP_EMAIL)
        self.addCleanup(purge_account, SIGNUP_EMAIL)
        mail = patch("application.services.users_service.ResendClient").start()
        self.addCleanup(patch.stopall)

        response = self.client.post(
            "/users",
            json={
                "username": OFFENSIVE,
                "email": SIGNUP_EMAIL,
                "password": "senha-de-teste-123",
                "phone": "5551999999999",
            },
        )

        self.assertEqual(response.status_code, 422, response.text)
        (detail,) = response.json()["detail"]
        self.assertEqual(detail["type"], "offensive_name")
        self.assertEqual(detail["loc"], ["body", "username"])
        mail.assert_not_called()

    def test_a_signup_with_the_same_name_dressed_up_is_refused_too(self):
        for name in ("h1tl3r oficial", "h i t l e r", "AdolfHitler99"):
            with self.subTest(name):
                response = self.client.post(
                    "/users",
                    json={
                        "username": name,
                        "email": SIGNUP_EMAIL,
                        "password": "senha-de-teste-123",
                        "phone": "5551999999999",
                    },
                )

                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(response.json()["detail"][0]["type"], "offensive_name")

    def test_editing_a_store_with_an_offensive_name_is_422_and_the_old_name_stays(self):
        response = self.client.put(
            f"/companies/{self.company_id}", json={"name": OFFENSIVE}, headers=self.organizer
        )

        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json()["detail"][0]["type"], "offensive_name")
        self.assertEqual(company_row(self.company_id)["name"], self.stored["name"])

    def test_editing_a_tournament_with_an_offensive_name_is_422_and_the_old_name_stays(self):
        self.tournament_id = self.create_tournament(name="E2E - nome limpo")

        response = self.client.put(
            f"/organizers/me/tournaments/{self.tournament_id}",
            json={"name": OFFENSIVE},
            headers=self.organizer,
        )
        stored = self.client.get(
            f"/organizers/me/tournaments/{self.tournament_id}", headers=self.organizer
        )

        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json()["detail"][0]["type"], "offensive_name")
        self.assertEqual(stored.json()["name"], "E2E - nome limpo")

    def test_creating_a_tournament_with_an_offensive_name_is_422(self):
        response = self.client.post(
            "/organizers/me/tournaments",
            json=tournament_payload(self.company_id, name=OFFENSIVE),
            headers=self.organizer,
        )

        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json()["detail"][0]["type"], "offensive_name")

    def test_an_ordinary_name_with_a_term_inside_it_is_taken(self):
        response = self.client.put(
            f"/companies/{self.company_id}",
            json={"name": "Loja do Hitchcock e Pinto"},
            headers=self.organizer,
        )

        self.assertEqual(response.status_code, 200, response.text)


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestUnsafeImageE2E(E2ETestCase):
    """The upload of a store picture and of a tournament art through the moderation"""

    def setUp(self):
        super().setUp()
        media = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(media.cleanup)
        env = patch.dict(os.environ, {"MEDIA_DIR": media.name})
        env.start()
        self.addCleanup(env.stop)
        self.media = Path(media.name)
        self.image_url = f"/organizers/me/companies/{self.company_id}/image"

    def _put(self, content: bytes = PNG, content_type: str = "image/png"):
        return self.client.put(
            self.image_url,
            headers=self.organizer,
            files={"file": ("loja", content, content_type)},
        )

    def _refusing(self, detector: MagicMock):
        """The shared detector of the process swapped for a mock, then given back."""
        return patch.object(ImageModerationService, "_shared_detector", detector)

    def test_a_plain_picture_goes_through_the_real_model_and_is_served(self):
        self.assertEqual(self._put().status_code, 204)

        served = TestClient(app).get(f"/companies/{self.company_id}/image")

        self.assertEqual((served.status_code, served.content), (200, PNG))
        self.assertEqual(served.headers["X-Content-Type-Options"], "nosniff")

    def test_a_picture_the_detector_refuses_is_422_and_the_previous_one_stays(self):
        self.assertEqual(self._put().status_code, 204)

        with self._refusing(_detector_finding("FEMALE_BREAST_EXPOSED", 0.91)):
            refused = self._put(WEBP, "image/webp")

        served = TestClient(app).get(f"/companies/{self.company_id}/image")

        self.assertEqual(refused.status_code, 422, refused.text)
        self.assertEqual(refused.json()["resultData"]["reason"], "unsafe_image")
        self.assertEqual(served.content, PNG)
        self.assertFalse((self.media / "companies" / f"{self.company_id}.webp").exists())

    def test_a_picture_just_under_the_threshold_is_taken(self):
        with self._refusing(_detector_finding("BUTTOCKS_EXPOSED", 0.49)):
            self.assertEqual(self._put().status_code, 204)

    def test_a_model_that_fails_is_503_and_nothing_is_stored(self):
        detector = MagicMock()
        detector.detect.side_effect = RuntimeError("model down")

        with self._refusing(detector):
            refused = self._put()

        self.assertEqual(refused.status_code, 503, refused.text)
        self.assertEqual(refused.json()["resultData"]["reason"], "moderation_unavailable")
        self.assertFalse((self.media / "companies").exists())

    def test_a_page_sent_as_a_png_is_415_and_a_big_file_is_413(self):
        wrong = self._put(b"<html><script>alert(1)</script></html>")
        big = self._put(PNG + b"0" * (2 * 1024 * 1024))

        self.assertEqual(
            (wrong.status_code, wrong.json()["resultData"]["reason"]), (415, "invalid_format")
        )
        self.assertEqual((big.status_code, big.json()["resultData"]["reason"]), (413, "too_large"))

    def test_the_art_of_a_tournament_is_held_to_the_same_rules(self):
        self.tournament_id = self.create_tournament()
        url = f"/organizers/me/tournaments/{self.tournament_id}/image"
        art = self.media / "tournaments" / f"{self.tournament_id}.png"

        def put(content: bytes = PNG):
            return self.client.put(
                url, headers=self.organizer, files={"file": ("arte", content, "image/png")}
            )

        self.assertEqual(put().status_code, 204)
        self.assertTrue(art.is_file())

        with self._refusing(_detector_finding("ANUS_EXPOSED", 0.7)):
            refused = put()

        self.assertEqual(refused.status_code, 422, refused.text)
        self.assertEqual(refused.json()["resultData"]["reason"], "unsafe_image")
        self.assertEqual(art.read_bytes(), PNG)
        self.assertEqual(put(b"<html></html>").status_code, 415)

        too_big = put(PNG + b"0" * (2 * 1024 * 1024))

        self.assertEqual(too_big.status_code, 413, too_big.text)
        self.assertEqual(too_big.json()["resultData"]["reason"], "too_large")
        self.assertEqual(art.read_bytes(), PNG)

    def test_a_picture_too_big_for_its_sides_is_415_and_the_previous_one_stays(self):
        self.assertEqual(self._put().status_code, 204)
        strip = plain_image(".png", 32000, 2000)

        refused = self._put(strip)

        self.assertEqual(refused.status_code, 415, refused.text)
        self.assertEqual(refused.json()["resultData"]["reason"], "invalid_format")
        self.assertEqual(TestClient(app).get(f"/companies/{self.company_id}/image").content, PNG)


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestFlaggedNamesE2E(unittest.TestCase):
    """The listing reads the real tables, and an account that was deleted is not in it"""

    EMAILS = ("e2e-flag-live@example.com", "e2e-flag-gone@example.com")

    def setUp(self):
        for email in self.EMAILS:
            purge_account(email)
            self.addCleanup(purge_account, email)

    @staticmethod
    def _insert(email: str, deleted: bool) -> int:
        connection = DbUtils.connect()

        try:
            with connection.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO users (name, email, password, phone, status, deleted_at)
                    VALUES (
                        'Hitler Oficial',
                        %(email)s,
                        'x',
                        '5551999999999',
                        true,
                        CASE WHEN %(deleted)s THEN now() END
                    )
                    RETURNING id
                    """,
                    {"email": email, "deleted": deleted},
                )
                user_id = cur.fetchone()["id"]
                connection.commit()

                return user_id
        finally:
            connection.close()

    def test_a_deleted_account_is_not_listed_and_a_live_one_is(self):
        live = self._insert(self.EMAILS[0], deleted=False)
        gone = self._insert(self.EMAILS[1], deleted=True)

        with DbUtils.shared():
            flagged = {
                (item.kind, item.ref): item.reason
                for item in FlaggedContentService(media_dir="no-such-folder").list_flagged_names()
            }

        self.assertEqual(flagged.get(("user", live)), "nazism")
        self.assertNotIn(("user", gone), flagged)
