"""
@module: test_body_limit_middleware

A body that is too large is refused before the login and before anything reads it.
"""

import asyncio
from unittest.mock import patch

from application.services.public_image_storage import MAX_BYTES
from main import MAX_REQUEST_BYTES, BodyLimitMiddleware, BodyTooLarge

from tests.unit.unit_support import ApiTestCase

ROUTE = "/organizers/me/companies/1/image"
MEGABYTE = 1024 * 1024
ORIGIN = "https://battlezone-bay.vercel.app"


class Harness:
    """Drives an ASGI application by hand: what it receives and what it sent"""

    def __init__(self, inner, chunks, declared=None, limit=3 * MEGABYTE):
        self.sent = []
        self.received = 0
        self.inner_called = False
        self._chunks = list(chunks)
        headers = [] if declared is None else [(b"content-length", str(declared).encode())]
        self.unused_scope = {"type": "http", "method": "POST", "path": "/", "headers": headers}
        self._app = BodyLimitMiddleware(self._wrap(inner), limit=limit)

    def _wrap(self, inner):
        async def app(scope, receive, send):
            self.inner_called = True
            await inner(scope, receive, send)

        return app

    async def unused_receive(self):
        self.received += 1

        if self._chunks:
            return {
                "type": "http.request",
                "body": self._chunks.pop(0),
                "more_body": bool(self._chunks),
            }

        return {"type": "http.disconnect"}

    async def unused_send(self, message):
        self.sent.append(message)

    def run(self, scope=None):
        asyncio.run(self._app(scope or self.unused_scope, self.unused_receive, self.unused_send))

        return self

    @property
    def status(self):
        return next(
            (
                message["status"]
                for message in self.sent
                if message["type"] == "http.response.start"
            ),
            None,
        )

    @property
    def starts(self):
        return [message for message in self.sent if message["type"] == "http.response.start"]


async def read_all_and_answer(unused_scope, receive, send):
    """An application that reads the whole body and says 200"""
    while (await receive()).get("more_body"):
        pass

    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"ok"})


class TestBodyLimitMiddleware(ApiTestCase):
    """The limit is the picture of 2 MB and the form around it"""

    def test_the_limit_is_a_picture_of_two_megabytes_and_the_form_around_it(self):
        self.assertEqual(MAX_REQUEST_BYTES, MAX_BYTES + MEGABYTE)

    def test_a_body_that_says_it_is_too_large_is_refused_before_the_login(self):
        """No token: the answer would be 401 if the body were read and the login asked first"""
        response = self.client.put(
            ROUTE, files={"file": ("a.png", b"0" * (MAX_REQUEST_BYTES + 10), "image/png")}
        )

        self.assertEqual(response.status_code, 413)
        self.assertEqual(response.json()["resultData"]["reason"], "too_large")
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")

    def test_the_refusal_carries_the_cors_headers_the_browser_needs_to_read_it(self):
        """Without them the screen sees a network error and not the 413"""
        response = self.client.put(
            ROUTE,
            headers={"Origin": ORIGIN},
            files={"file": ("a.png", b"0" * (MAX_REQUEST_BYTES + 10), "image/png")},
        )

        self.assertEqual(response.status_code, 413)
        self.assertEqual(response.headers["access-control-allow-origin"], ORIGIN)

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

    def test_a_body_of_exactly_the_limit_is_taken_and_one_byte_more_is_not(self):
        with patch("api.controllers.user_controller.UsersService"):
            at_limit = self.client.post(
                "/users", content=b"0" * MAX_REQUEST_BYTES, headers={"content-type": "x/y"}
            )
            over = self.client.post(
                "/users", content=b"0" * (MAX_REQUEST_BYTES + 1), headers={"content-type": "x/y"}
            )

        self.assertNotEqual(at_limit.status_code, 413)
        self.assertEqual(over.status_code, 413)

    def test_pieces_that_add_up_to_exactly_the_limit_are_taken_and_one_byte_more_is_not(self):
        def pieces(extra):
            for _ in range(MAX_REQUEST_BYTES // MEGABYTE):
                yield b"0" * MEGABYTE

            if extra:
                yield b"0"

        with patch("api.controllers.user_controller.UsersService"):
            at_limit = self.client.post(
                "/users", content=pieces(0), headers={"content-type": "x/y"}
            )
            over = self.client.post("/users", content=pieces(1), headers={"content-type": "x/y"})

        self.assertNotEqual(at_limit.status_code, 413)
        self.assertEqual(over.status_code, 413)

    def test_a_body_that_says_it_is_small_is_not_touched(self):
        response = self.client.get("/status")

        self.assertEqual(response.status_code, 200)


class TestBodyLimitProtocol(ApiTestCase):
    """The middleware by hand: what it asks of the application and what it answers"""

    def test_a_declared_length_past_the_limit_is_refused_without_a_byte_being_read(self):
        harness = Harness(read_all_and_answer, [b"0"], declared=3 * MEGABYTE + 1).run()

        self.assertEqual(harness.status, 413)
        self.assertEqual(harness.received, 0)
        self.assertFalse(harness.inner_called)

    def test_a_declared_length_of_exactly_the_limit_goes_to_the_application(self):
        harness = Harness(read_all_and_answer, [b"0" * MEGABYTE] * 3, declared=3 * MEGABYTE).run()

        self.assertEqual(harness.status, 200)
        self.assertTrue(harness.inner_called)

    def test_a_declared_length_that_is_not_a_number_is_left_to_the_count_of_the_pieces(self):
        harness = Harness(read_all_and_answer, [b"0"], declared="abc").run()

        self.assertEqual(harness.status, 200)

    def test_the_pieces_are_added_up_and_not_the_last_one_alone(self):
        harness = Harness(read_all_and_answer, [b"0" * MEGABYTE] * 4).run()

        self.assertEqual(harness.status, 413)

    def test_four_pieces_that_make_the_limit_are_taken(self):
        harness = Harness(read_all_and_answer, [b"0" * 768 * 1024] * 4).run()

        self.assertEqual(harness.status, 200)

    def test_an_application_that_turns_the_failure_into_its_own_answer_is_answered_413_instead(
        self,
    ):
        """FastAPI answers 400 when it cannot parse the body: the refusal takes its place"""

        async def swallowing(unused_scope, receive, send):
            try:
                while (await receive()).get("more_body"):
                    pass
            except BodyTooLarge:
                await send({"type": "http.response.start", "status": 400, "headers": []})
                await send({"type": "http.response.body", "body": b"bad"})

        harness = Harness(swallowing, [b"0" * MEGABYTE] * 4).run()

        self.assertEqual([message["status"] for message in harness.starts], [413])
        bodies = [
            message["body"] for message in harness.sent if message["type"] == "http.response.body"
        ]
        self.assertEqual(len(bodies), 1)
        self.assertNotEqual(bodies[0], b"bad")

    def test_an_application_that_does_not_catch_the_failure_is_answered_413(self):
        harness = Harness(read_all_and_answer, [b"0" * MEGABYTE] * 4).run()

        self.assertEqual([message["status"] for message in harness.starts], [413])

    def test_the_refusal_is_the_envelope_of_the_api_without_empty_fields(self):
        harness = Harness(read_all_and_answer, [], declared=10 * MEGABYTE).run()
        body = next(
            message["body"] for message in harness.sent if message["type"] == "http.response.body"
        )

        import json  # pylint: disable=import-outside-toplevel

        data = json.loads(body)["resultData"]
        self.assertEqual(sorted(data), ["code", "description", "reason", "responseId"])
        self.assertEqual((data["code"], data["reason"]), (413, "too_large"))

    def test_after_the_answer_began_the_failure_adds_no_second_answer(self):
        """The application had already started to answer: there is nothing to say over it"""

        async def starts_then_reads(unused_scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})

            while (await receive()).get("more_body"):
                pass

        harness = Harness(starts_then_reads, [b"0" * MEGABYTE] * 4).run()

        self.assertEqual([message["status"] for message in harness.starts], [200])

    def test_a_failure_of_the_application_that_is_not_ours_goes_up(self):
        async def broken(unused_scope, unused_receive, unused_send):
            raise RuntimeError("down")

        with self.assertRaises(RuntimeError):
            Harness(broken, [b"0"]).run()

    def test_what_is_not_a_request_goes_through_untouched(self):
        seen = []

        async def lifespan(scope, unused_receive, unused_send):
            seen.append(scope["type"])

        Harness(lifespan, []).run(scope={"type": "lifespan"})

        self.assertEqual(seen, ["lifespan"])

    def test_a_disconnect_in_the_middle_of_the_body_is_not_counted_as_a_piece(self):
        harness = Harness(read_all_and_answer, [b"0"]).run()

        self.assertEqual(harness.status, 200)

    def test_a_body_that_comes_before_the_start_of_the_answer_does_not_count_as_a_start(self):
        """The ASGI forbids it, but the refusal must not depend on the order of the messages:
        only a `http.response.start` means the application began to answer"""

        async def body_first(unused_scope, receive, send):
            await send({"type": "http.response.body", "body": b"early"})

            while (await receive()).get("more_body"):
                pass

        harness = Harness(body_first, [b"0" * MEGABYTE] * 4).run()

        self.assertEqual([message["status"] for message in harness.starts], [413])
