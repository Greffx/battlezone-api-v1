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
import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import cv2
import numpy
from fastapi.testclient import TestClient

from application.services import image_moderation_service
from application.services.flagged_content_service import FlaggedContentService
from application.services.image_moderation_service import ImageModerationService
from main import app
from tests.unit.image_support import pattern, png_with_exif, tiff_block
from tests.e2e.e2e_support import (
    STRANGER_EMAIL,
    E2ETestCase,
    auth_header,
    company_row,
    create_stranger_organizer,
    database_available,
    delete_stranger_organizer,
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

    def test_a_tab_or_a_line_break_in_a_name_is_422_in_a_signup_a_store_and_a_tournament(self):
        for name in ("Maria\tSilva", "Maria\nSilva"):
            with self.subTest(name=ascii(name)):
                signup = self.client.post(
                    "/users",
                    json={
                        "username": name,
                        "email": SIGNUP_EMAIL,
                        "password": "senha-de-teste-123",
                        "phone": "5551999999999",
                    },
                )
                store = self.client.put(
                    f"/companies/{self.company_id}", json={"name": name}, headers=self.organizer
                )
                tournament = self.client.post(
                    "/organizers/me/tournaments",
                    json=tournament_payload(self.company_id, name=name),
                    headers=self.organizer,
                )

                refused = ((signup, "username"), (store, "name"), (tournament, "name"))

                for response, field in refused:
                    self.assertEqual(response.status_code, 422, response.text)
                    detail = response.json()["detail"][0]
                    self.assertEqual(
                        (detail["type"], detail["loc"][-1]), ("hidden_characters", field)
                    )

        self.assertEqual(company_row(self.company_id)["name"], self.stored["name"])

    def test_a_swear_word_hidden_by_a_separator_is_the_swear_word_in_every_form(self):
        signup = self.client.post(
            "/users",
            json={
                "username": "Maria\u2028Puta",
                "email": SIGNUP_EMAIL,
                "password": "senha-de-teste-123",
                "phone": "5551999999999",
            },
        )
        store = self.client.put(
            f"/companies/{self.company_id}",
            json={"name": "Maria\u2028Puta"},
            headers=self.organizer,
        )

        for response in (signup, store):
            self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual(response.json()["detail"][0]["type"], "offensive_name")

    def test_a_name_with_no_letter_or_number_is_422_in_a_signup_a_store_and_an_organizer(self):
        stranger = create_stranger_organizer()
        self.addCleanup(delete_stranger_organizer)
        headers = auth_header(STRANGER_EMAIL)

        for name in ("\ufdfa" * 20, "!!!!!"):
            with self.subTest(name=ascii(name)):
                responses = [
                    self.client.post(
                        "/users",
                        json={
                            "username": name,
                            "email": SIGNUP_EMAIL,
                            "password": "senha-de-teste-123",
                            "phone": "5551999999999",
                        },
                    ),
                    self.client.put(
                        f"/companies/{self.company_id}", json={"name": name}, headers=self.organizer
                    ),
                    self.client.put("/organizers/me", json={"name": name}, headers=headers),
                ]

                for response in responses:
                    self.assertEqual(response.status_code, 422, response.text)
                    self.assertEqual(response.json()["detail"][0]["type"], "no_visible_letter")

        self.assertTrue(stranger)

    def test_an_offensive_text_is_422_in_each_free_text_that_others_read(self):
        """The street, the city, the description of a tournament and of a prize, the note of a
        movement of credit; the `loc` says which one, and nothing is written"""
        self.tournament_id = self.create_tournament(name="E2E - torneio de texto")
        address = {
            "street": "Rua Hitler, 100",
            "city": "Porto Alegre",
            "state": "RS",
            "zipCode": "90000000",
        }
        offensive = "Heil Hitler white power 1488"
        refusals = {
            ("address", "street"): self.client.put(
                f"/companies/{self.company_id}", json={"address": address}, headers=self.organizer
            ),
            ("address", "city"): self.client.put(
                f"/companies/{self.company_id}",
                json={"address": {**address, "street": "Rua das Flores", "city": offensive}},
                headers=self.organizer,
            ),
            ("description",): self.client.put(
                f"/organizers/me/tournaments/{self.tournament_id}",
                json={"description": offensive},
                headers=self.organizer,
            ),
            ("prizes", 0, "description"): self.client.put(
                f"/organizers/me/tournaments/{self.tournament_id}",
                json={"prizes": [{"placement": 1, "kind": "product", "description": offensive}]},
                headers=self.organizer,
            ),
            ("note",): self.client.post(
                f"/organizers/me/companies/{self.company_id}/credits/1/entries",
                json={"amountCents": 100, "reason": "manual", "note": offensive},
                headers=self.organizer,
            ),
        }

        for loc, response in refusals.items():
            with self.subTest(loc=loc):
                self.assertEqual(response.status_code, 422, response.text)
                detail = response.json()["detail"][0]
                self.assertEqual(detail["type"], "offensive_name")
                self.assertEqual(tuple(detail["loc"][1:]), loc)

        stored = self.client.get(
            f"/organizers/me/tournaments/{self.tournament_id}", headers=self.organizer
        ).json()
        self.assertNotEqual(stored["description"], offensive)
        self.assertEqual(company_row(self.company_id)["name"], self.stored["name"])

    def test_a_creation_with_an_offensive_description_is_422(self):
        response = self.client.post(
            "/organizers/me/tournaments",
            json=tournament_payload(self.company_id, description="Heil Hitler white power 1488"),
            headers=self.organizer,
        )

        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json()["detail"][0]["loc"][-1], "description")

    def test_a_description_with_a_street_number_and_paragraphs_is_taken(self):
        """1488 is a number here, and a paragraph break is a paragraph"""
        self.tournament_id = self.create_tournament(
            name="E2E - torneio de endere\u00e7o",
            description="Rua Pedro II, 1488, sala 88.\n\nInscri\u00e7\u00e3o R$ 14,88\tna hora.",
        )

        stored = self.client.get(
            f"/organizers/me/tournaments/{self.tournament_id}", headers=self.organizer
        ).json()
        self.assertIn("1488", stored["description"])

    def test_a_decklist_name_with_a_tab_is_422_with_the_type_the_screen_reads(self):
        response = self.client.post(
            "/players/me/decklists",
            json={"name": "Meu\tdeck", "game": "magic"},
            headers=self.player,
        )

        self.assertEqual(response.status_code, 422, response.text)
        detail = response.json()["detail"][0]
        self.assertEqual((detail["type"], detail["loc"][-1]), ("hidden_characters", "name"))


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

    def test_eleven_uploads_at_once_to_the_same_store_are_eleven_204_and_one_file(self):
        """Eleven at a time is what the moderation holds (1 place and 10 waiting): the twelfth is
        turned away with a 503 on purpose, which another test covers. The model is loaded first, so
        that the first upload does not hold the only place while it loads."""
        ImageModerationService().clean(PNG, "image/png")
        formats = (("image/png", PNG), ("image/webp", WEBP), ("image/jpeg", plain_image(".jpg")))
        statuses = []

        def upload(index: int) -> None:
            content_type, content = formats[index % 3]
            response = TestClient(app).put(
                self.image_url,
                headers=self.organizer,
                files={"file": ("loja", content, content_type)},
            )
            statuses.append(response.status_code)

        threads = [threading.Thread(target=upload, args=(index,)) for index in range(11)]

        for thread in threads:
            thread.start()

        for thread in threads:
            thread.join()

        self.assertEqual(statuses, [204] * 11)
        self.assertEqual(len(list((self.media / "companies").iterdir())), 1)

    def test_a_jpeg_with_a_position_and_a_page_after_its_end_is_stored_without_them(self):
        jpeg = plain_image(".jpg")
        payload = b"Exif\x00\x00GPSMARKER-LAT-LON"
        exif = b"\xff\xe1" + struct.pack(">H", 2 + len(payload)) + payload
        smuggled = jpeg[:2] + exif + jpeg[2:] + b"<html><script>alert(1)</script></html>"

        self.assertEqual(self._put(smuggled, "image/jpeg").status_code, 204)

        served = TestClient(app).get(f"/companies/{self.company_id}/image").content
        self.assertNotIn(b"GPSMARKER", served)
        self.assertNotIn(b"<html>", served)

    def test_a_body_of_twenty_megabytes_is_refused_before_the_login_and_without_being_read(self):
        started = time.perf_counter()
        response = TestClient(app).put(
            self.image_url,
            headers={"Authorization": "Bearer not-a-token"},
            files={"file": ("loja", b"0" * (20 * 1024 * 1024), "image/png")},
        )

        self.assertEqual(response.status_code, 413, response.text)
        self.assertEqual(response.json()["resultData"]["reason"], "too_large")
        self.assertLess(time.perf_counter() - started, 5)

    def test_a_picture_with_the_biggest_size_of_a_legitimate_upload_is_taken_whole(self):
        """The limit of the body must not touch a picture of 2 MB, the biggest one the API takes"""
        noise = numpy.random.default_rng(1).integers(0, 255, (760, 760, 3), dtype=numpy.uint8)
        _, encoded = cv2.imencode(".png", noise)
        content = encoded.tobytes()

        self.assertGreater(len(content), 1024 * 1024)
        self.assertLess(len(content), 2 * 1024 * 1024)
        self.assertEqual(self._put(content, "image/png").status_code, 204)

    def test_a_png_with_a_transparent_half_keeps_it_in_the_store_picture(self):
        picture = numpy.zeros((64, 64, 4), numpy.uint8)
        picture[:, 32:] = (200, 30, 10, 255)
        content = cv2.imencode(".png", picture)[1].tobytes()

        self.assertEqual(self._put(content).status_code, 204)

        served = TestClient(app).get(f"/companies/{self.company_id}/image").content
        back = cv2.imdecode(numpy.frombuffer(served, numpy.uint8), cv2.IMREAD_UNCHANGED)
        self.assertEqual(back.shape, (64, 64, 4))
        self.assertEqual(int(back[:, :, 3].min()), 0)

    def test_uploads_that_change_the_format_of_the_store_while_it_is_read_never_fail(self):
        """Six threads put the picture in three formats while four read it: no 500 in either"""
        formats = (("image/png", PNG), ("image/webp", WEBP), ("image/jpeg", plain_image(".jpg")))
        statuses = []
        reads = []
        stop = threading.Event()

        def upload(first: int) -> None:
            for index in range(first, first + 5):
                content_type, content = formats[index % 3]
                statuses.append(
                    TestClient(app)
                    .put(
                        self.image_url,
                        headers=self.organizer,
                        files={"file": ("loja", content, content_type)},
                    )
                    .status_code
                )

        def read() -> None:
            client = TestClient(app)

            while not stop.is_set():
                reads.append(client.get(f"/companies/{self.company_id}/image").status_code)

        self.assertEqual(self._put().status_code, 204)
        readers = [threading.Thread(target=read) for _ in range(4)]
        writers = [threading.Thread(target=upload, args=(index * 5,)) for index in range(6)]

        for thread in (*readers, *writers):
            thread.start()

        for thread in writers:
            thread.join()

        stop.set()

        for thread in readers:
            thread.join()

        self.assertEqual(statuses, [204] * 30)
        self.assertEqual(set(reads), {200}, set(reads))
        self.assertEqual(len(list((self.media / "companies").iterdir())), 1)

    def test_a_png_of_equal_rows_is_stored_in_a_few_kilobytes_and_no_file_passes_the_ceiling(self):
        """The quickest encoder makes 27 MB of it, the compression 6 makes 42 KB: that is kept"""
        row = numpy.random.default_rng(3).integers(0, 255, (1, 3000, 3), dtype=numpy.uint8)
        picture = numpy.repeat(row, 3000, axis=0).copy()
        content = cv2.imencode(".png", picture, [cv2.IMWRITE_PNG_COMPRESSION, 9])[1].tobytes()

        self.assertEqual(self._put(content).status_code, 204)

        stored = self.media / "companies" / f"{self.company_id}.png"
        served = TestClient(app).get(f"/companies/{self.company_id}/image")

        self.assertLessEqual(stored.stat().st_size, 100 * 1024)
        self.assertEqual(served.content, stored.read_bytes())

        for path in self.media.rglob("*"):
            if path.is_file():
                self.assertLessEqual(path.stat().st_size, 4 * 1024 * 1024, path)

    def test_a_picture_too_heavy_once_cleaned_is_413_and_the_previous_one_stays(self):
        self.assertEqual(self._put().status_code, 204)
        stored = self.media / "companies" / f"{self.company_id}.png"
        before = stored.read_bytes()

        with patch.object(image_moderation_service, "MAX_STORED_BYTES", 10):
            refused = self._put(plain_image(".jpg"), "image/jpeg")

        self.assertEqual(refused.status_code, 413, refused.text)
        self.assertEqual(refused.json()["resultData"]["reason"], "too_heavy")
        self.assertEqual(stored.read_bytes(), before)
        self.assertEqual(sorted(path.name for path in stored.parent.iterdir()), [stored.name])

    def test_a_png_with_an_orientation_in_its_exif_is_stored_upright(self):
        content = png_with_exif(pattern(40, 20), tiff_block(6))

        self.assertEqual(self._put(content).status_code, 204)

        served = TestClient(app).get(f"/companies/{self.company_id}/image").content
        stored = cv2.imdecode(numpy.frombuffer(served, numpy.uint8), cv2.IMREAD_UNCHANGED)

        self.assertEqual(stored.shape, (40, 20, 3))

    def test_the_second_read_with_the_tag_of_the_first_is_304_and_a_new_picture_has_another_tag(
        self,
    ):
        self.assertEqual(self._put().status_code, 204)
        client = TestClient(app)
        url = f"/companies/{self.company_id}/image"
        first = client.get(url)
        tag = first.headers["etag"]

        again = client.get(url, headers={"If-None-Match": tag})

        self.assertEqual((first.status_code, again.status_code), (200, 304))
        self.assertEqual(again.content, b"")

        self.assertEqual(self._put(plain_image(".png", 80, 40)).status_code, 204)

        self.assertNotEqual(client.get(url).headers["etag"], tag)
        self.assertEqual(client.get(url, headers={"If-None-Match": tag}).status_code, 200)

    def test_a_full_queue_is_503_at_once_and_the_places_come_back(self):
        with patch.object(ImageModerationService, "_admission", threading.BoundedSemaphore(0)):
            refused = self._put()

        self.assertEqual(refused.status_code, 503, refused.text)
        self.assertEqual(refused.json()["resultData"]["reason"], "moderation_unavailable")
        self.assertFalse((self.media / "companies").exists())
        self.assertEqual(self._put().status_code, 204)

    def test_five_prizes_are_taken_when_a_tournament_is_changed(self):
        self.tournament_id = self.create_tournament(name="E2E - torneio de cinco premios")
        prizes = [
            {"placement": place, "kind": "product", "description": f"Booster {place}"}
            for place in range(1, 6)
        ]

        response = self.client.put(
            f"/organizers/me/tournaments/{self.tournament_id}",
            json={"prizes": prizes},
            headers=self.organizer,
        )

        self.assertLess(response.status_code, 300, response.text)
        stored = self.client.get(
            f"/organizers/me/tournaments/{self.tournament_id}", headers=self.organizer
        ).json()
        self.assertEqual(len(stored["prizes"]), 5)

    def test_a_list_of_more_than_five_prizes_is_422_too_long_at_once(self):
        self.tournament_id = self.create_tournament(name="E2E - torneio de premios")
        prizes = [{"placement": 1, "kind": "product", "description": "x" * 255}] * 500

        started = time.perf_counter()
        update = self.client.put(
            f"/organizers/me/tournaments/{self.tournament_id}",
            json={"prizes": prizes},
            headers=self.organizer,
        )
        create = self.client.post(
            "/organizers/me/tournaments",
            json=tournament_payload(self.company_id, prizes=prizes),
            headers=self.organizer,
        )

        for response in (update, create):
            self.assertEqual(response.status_code, 422, response.text)
            detail = response.json()["detail"][0]
            self.assertEqual((detail["type"], detail["loc"][-1]), ("too_long", "prizes"))

        self.assertLess(time.perf_counter() - started, 2)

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
        self.assertEqual(refused.json()["resultData"]["reason"], "too_many_pixels")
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
