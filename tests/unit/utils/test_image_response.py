"""
@module: test_image_response
"""

import asyncio
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Optional
from unittest import TestCase

from fastapi import FastAPI, Header
from fastapi.testclient import TestClient

from utils.image_response import (
    BLOCK_SIZE,
    CACHE_CONTROL,
    _blocks,
    _matches,
    etag_of,
    image_response,
)


class TestImageResponse(TestCase):
    """The streamed answer of a public picture"""

    def setUp(self):
        self._temp = TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self._temp.cleanup)
        self.path = Path(self._temp.name) / "7.png"
        self.path.write_bytes(os.urandom(3 * BLOCK_SIZE + 100))
        self.handles = []
        app = FastAPI()

        @app.get("/image")
        def get_image(if_none_match: Optional[str] = Header(default=None)):
            handle = open(self.path, "rb")  # pylint: disable=consider-using-with
            self.handles.append(handle)

            return image_response(handle, "image/png", if_none_match)

        self.client = TestClient(app)

    def _etag(self):
        return self.client.get("/image").headers["ETag"]

    def test_the_block_is_sixty_four_kilobytes_and_the_cache_asks_before_using(self):
        self.assertEqual(BLOCK_SIZE, 64 * 1024)
        self.assertEqual(CACHE_CONTROL, "no-cache")

    def test_the_body_is_the_file_with_its_type_its_length_and_its_tag(self):
        response = self.client.get("/image")
        status = self.path.stat()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, self.path.read_bytes())
        self.assertEqual(response.headers["content-type"], "image/png")
        self.assertEqual(response.headers["content-length"], str(status.st_size))
        self.assertEqual(response.headers["cache-control"], "no-cache")
        self.assertEqual(response.headers["etag"], f'"{status.st_size:x}-{status.st_mtime_ns:x}"')
        self.assertRegex(response.headers["etag"], r'^"[0-9a-f]+-[0-9a-f]+"$')

    def test_the_tag_changes_when_the_file_does(self):
        first = self._etag()
        self.path.write_bytes(b"another picture")

        self.assertNotEqual(self._etag(), first)

    def test_the_second_request_with_the_tag_of_the_first_is_304_without_a_body(self):
        tag = self._etag()

        response = self.client.get("/image", headers={"If-None-Match": tag})

        self.assertEqual(response.status_code, 304)
        self.assertEqual(response.content, b"")
        self.assertEqual(response.headers["etag"], tag)
        self.assertEqual(response.headers["cache-control"], "no-cache")
        self.assertNotIn("content-length", response.headers)

    def test_a_weak_tag_and_a_list_of_tags_that_have_it_are_304_too(self):
        tag = self._etag()

        for header in (f"W/{tag}", f'"1-1", {tag}', f'{tag}, "1-1"'):
            with self.subTest(header=header):
                self.assertEqual(
                    self.client.get("/image", headers={"If-None-Match": header}).status_code, 304
                )

    def test_another_tag_is_the_whole_file_again(self):
        for header in ('"1-1"', "", "**", '"*"', "W/*x", self._etag()[:-1]):
            with self.subTest(header=header):
                response = self.client.get("/image", headers={"If-None-Match": header})

                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.content, self.path.read_bytes())

    def test_a_star_is_304_without_a_body_and_closes_the_handle(self):
        """`If-None-Match: *` is true for any picture that exists"""
        for header in ("*", " * ", '"1-1", *'):
            with self.subTest(header=header):
                self.handles.clear()

                response = self.client.get("/image", headers={"If-None-Match": header})

                self.assertEqual(response.status_code, 304)
                self.assertEqual(response.content, b"")
                self.assertEqual(response.headers["etag"], self._etag())
                self.assertNotIn("content-length", response.headers)
                self.assertTrue(self.handles[0].closed)

    def test_the_handle_is_closed_when_the_body_has_been_sent_and_when_it_is_a_304(self):
        self.client.get("/image")
        self.client.get("/image", headers={"If-None-Match": self._etag()})

        self.assertEqual(len(self.handles), 3)
        self.assertTrue(all(handle.closed for handle in self.handles))

    def test_the_tag_is_the_size_and_the_time_in_hex_between_quotes(self):
        with open(self.path, "rb") as handle:
            status = os.fstat(handle.fileno())

            self.assertEqual(etag_of(status), f'"{status.st_size:x}-{status.st_mtime_ns:x}"')
            self.assertTrue(re.fullmatch(r'"[0-9a-f]+-[0-9a-f]+"', etag_of(status)))

    def test_what_names_the_tag(self):
        self.assertTrue(_matches('"a-b"', '"a-b"'))
        self.assertTrue(_matches('W/"a-b"', '"a-b"'))
        self.assertTrue(_matches('"x", "a-b"', '"a-b"'))
        self.assertFalse(_matches('"a-c"', '"a-b"'))
        self.assertFalse(_matches("", '"a-b"'))
        self.assertFalse(_matches(None, '"a-b"'))
        self.assertTrue(_matches("*", '"a-b"'))

    def test_the_blocks_are_of_sixty_four_kilobytes_and_the_last_one_is_what_is_left(self):
        with open(self.path, "rb") as handle:
            sizes = [len(block) for block in _blocks(handle)]

        self.assertEqual(sizes, [BLOCK_SIZE, BLOCK_SIZE, BLOCK_SIZE, 100])

    def test_the_handle_is_closed_when_the_blocks_end_and_when_the_iterator_is_dropped_halfway(
        self,
    ):
        finished = open(self.path, "rb")  # pylint: disable=consider-using-with
        list(_blocks(finished))

        halfway = open(self.path, "rb")  # pylint: disable=consider-using-with
        blocks = _blocks(halfway)
        next(blocks)
        self.assertFalse(halfway.closed)
        blocks.close()

        self.assertTrue(finished.closed)
        self.assertTrue(halfway.closed)

    def test_a_response_never_started_still_closes_the_handle_when_its_task_runs(self):
        handle = open(self.path, "rb")  # pylint: disable=consider-using-with

        response = image_response(handle, "image/png")
        self.assertFalse(handle.closed)

        asyncio.run(response.background())

        self.assertTrue(handle.closed)

    def test_a_304_closes_the_handle_before_it_answers(self):
        handle = open(self.path, "rb")  # pylint: disable=consider-using-with
        tag = etag_of(os.fstat(handle.fileno()))

        response = image_response(handle, "image/png", tag)

        self.assertEqual(response.status_code, 304)
        self.assertTrue(handle.closed)
