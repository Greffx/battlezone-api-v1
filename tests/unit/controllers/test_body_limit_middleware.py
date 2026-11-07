"""
@module: test_body_limit_middleware

A body that is too large is refused before the login and before anything reads it.
"""

from unittest.mock import patch

from main import MAX_REQUEST_BYTES
from application.services.public_image_storage import MAX_BYTES

from tests.unit.unit_support import ApiTestCase

ROUTE = "/organizers/me/companies/1/image"


class TestBodyLimitMiddleware(ApiTestCase):
    """The limit is the picture of 2 MB and the form around it"""

    def test_the_limit_is_a_picture_of_two_megabytes_and_the_form_around_it(self):
        self.assertEqual(MAX_REQUEST_BYTES, MAX_BYTES + 1024 * 1024)

    def test_a_body_that_says_it_is_too_large_is_refused_before_the_login(self):
        """No token: the answer would be 401 if the body were read and the login asked first"""
        response = self.client.put(
            ROUTE, files={"file": ("a.png", b"0" * (MAX_REQUEST_BYTES + 10), "image/png")}
        )

        self.assertEqual(response.status_code, 413)
        self.assertEqual(response.json()["resultData"]["reason"], "too_large")
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")

    def test_the_route_is_not_reached_when_the_body_is_too_large(self):
        with patch("api.controllers.user_controller.UsersService") as service:
            response = self.client.post(
                "/users", content=b"0" * (MAX_REQUEST_BYTES + 1), headers={"content-type": "x/y"}
            )

        self.assertEqual(response.status_code, 413)
        service.assert_not_called()

    def test_a_body_sent_in_pieces_is_cut_at_the_limit(self):
        """No Content-Length to go by: the pieces are counted as they arrive"""

        def pieces():
            for _ in range(MAX_REQUEST_BYTES // 65536 + 2):
                yield b"0" * 65536

        response = self.client.post("/users", content=pieces(), headers={"content-type": "x/y"})

        self.assertEqual(response.status_code, 413)
        self.assertEqual(response.json()["resultData"]["reason"], "too_large")

    def test_a_body_at_the_limit_is_taken_and_goes_on_to_the_login(self):
        response = self.client.put(
            ROUTE, files={"file": ("a.png", b"0" * (MAX_BYTES + 1000), "image/png")}
        )

        self.assertEqual(response.status_code, 401)

    def test_a_body_that_says_it_is_small_is_not_touched(self):
        response = self.client.get("/status")

        self.assertEqual(response.status_code, 200)
