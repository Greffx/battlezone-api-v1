"""
@module: test_card_image_client
"""

from unittest import TestCase
from unittest.mock import MagicMock, patch

import requests

from infrastructure.clients.card_image_client import (
    MAX_BYTES,
    CardImageClient,
    CardImageRefused,
)

HOST = "images.ygoprodeck.com"
URL = f"https://{HOST}/images/cards_small/46986414.jpg"
JPEG = b"\xff\xd8\xff\xe0" + b"0" * 100
GET = "infrastructure.clients.card_image_client.requests.get"


def _response(status_code=200, body=b"", headers=None, chunks=None) -> MagicMock:
    """A fake streamed requests response, usable as a context manager."""
    response = MagicMock()
    response.status_code = status_code
    response.headers = headers or {}
    response.is_redirect = 300 <= status_code < 400 and "location" in response.headers
    response.iter_content.return_value = chunks if chunks is not None else [body]
    response.__enter__.return_value = response

    if status_code >= 400:
        response.raise_for_status.side_effect = requests.HTTPError(str(status_code))

    return response


class TestCardImageClient(TestCase):
    """Test CardImageClient class"""

    def setUp(self):
        self.sut = CardImageClient()

    @patch(GET)
    def test_download(self, mock_get):
        """The body comes back; no redirect is left to requests, the timeout is
        short, and the User-Agent is one the Scryfall CDN accepts"""
        mock_get.return_value = _response(body=JPEG)

        self.assertEqual(self.sut.download(URL, host=HOST), JPEG)

        args, kwargs = mock_get.call_args
        self.assertEqual(args[0], URL)
        self.assertFalse(kwargs["allow_redirects"])
        self.assertTrue(kwargs["stream"])
        self.assertEqual(kwargs["timeout"], 5)
        self.assertIn("BattleZone", kwargs["headers"]["User-Agent"])

    @patch(GET)
    def test_download_refuses_another_host_scheme_or_port(self, mock_get):
        """Only https on the default port of the allowed host is ever fetched"""
        for url in (
            "https://169.254.169.254/latest/meta-data/",
            "https://evil.example/a.jpg",
            f"https://{HOST}.evil.example/a.jpg",
            f"http://{HOST}/a.jpg",
            f"https://{HOST}:8443/a.jpg",
            "file:///etc/passwd",
        ):
            with self.subTest(url=url):
                with self.assertRaises(CardImageRefused):
                    self.sut.download(url, host=HOST)

        mock_get.assert_not_called()

    @patch(GET)
    def test_download_refuses_the_backslash_of_the_qa_proof(self, mock_get):
        """urlsplit reads the allowed host after the backslash; requests would
        connect to the address before it. Never fetched"""
        for url in (
            f"https://127.0.0.1:18931\\@{HOST}/x.jpg",
            f"https://evil.com\\@{HOST}/x.jpg",
        ):
            with self.subTest(url=url):
                with self.assertRaises(CardImageRefused):
                    self.sut.download(url, host=HOST)

        mock_get.assert_not_called()

    @patch(GET)
    def test_download_refuses_an_at_sign_a_space_or_a_port(self, mock_get):
        """User info, an @ or a space in the path, or a port, even on the right host"""
        for url in (
            f"https://evil.com@{HOST}/x.jpg",
            f"https://{HOST}/x@y.jpg",
            f"https://{HOST}/a b.jpg",
            f"https://{HOST}:18931/x.jpg",
        ):
            with self.subTest(url=url):
                with self.assertRaises(CardImageRefused):
                    self.sut.download(url, host=HOST)

        mock_get.assert_not_called()

    @patch(GET)
    def test_download_refuses_a_location_that_leaves_the_host(self, mock_get):
        """Each hop is checked like the first address: a backslash, an @ or a
        port in the Location stops before the second request"""
        for location in (
            f"https://127.0.0.1:18931\\@{HOST}/x.jpg",
            f"https://evil.com@{HOST}/x.jpg",
            f"https://{HOST}:18931/x.jpg",
            "//127.0.0.1:18931/x.jpg",
        ):
            with self.subTest(location=location):
                mock_get.reset_mock()
                mock_get.return_value = _response(302, headers={"location": location})

                with self.assertRaises(CardImageRefused):
                    self.sut.download(URL, host=HOST)

                mock_get.assert_called_once()

    @patch(GET)
    def test_download_follows_a_redirect_on_the_same_host(self, mock_get):
        """A redirect that stays on the host is followed, relative or absolute"""
        mock_get.side_effect = [
            _response(301, headers={"location": "/images/cards_small/1.jpg"}),
            _response(body=JPEG),
        ]

        self.assertEqual(self.sut.download(URL, host=HOST), JPEG)
        self.assertEqual(mock_get.call_args.args[0], f"https://{HOST}/images/cards_small/1.jpg")

    @patch(GET)
    def test_download_does_not_follow_a_redirect_to_another_host(self, mock_get):
        """A redirect off the host is refused before the second request"""
        mock_get.return_value = _response(302, headers={"location": "http://10.0.0.1/admin"})

        with self.assertRaises(CardImageRefused):
            self.sut.download(URL, host=HOST)

        mock_get.assert_called_once()

    @patch(GET)
    def test_download_gives_up_after_three_redirects(self, mock_get):
        """A redirect loop on the host ends after three hops"""
        mock_get.return_value = _response(302, headers={"location": URL})

        with self.assertRaises(CardImageRefused):
            self.sut.download(URL, host=HOST)

        self.assertEqual(mock_get.call_count, 4)

    @patch(GET)
    def test_download_refuses_a_declared_size_over_1_mb(self, mock_get):
        """A Content-Length over the limit is refused before reading"""
        response = _response(body=JPEG, headers={"content-length": str(MAX_BYTES + 1)})
        mock_get.return_value = response

        with self.assertRaises(CardImageRefused):
            self.sut.download(URL, host=HOST)

        response.iter_content.assert_not_called()

    @patch(GET)
    def test_download_aborts_a_body_that_passes_1_mb(self, mock_get):
        """With no Content-Length, the read stops at the chunk that passes the
        limit and the rest is never pulled"""
        chunk = b"0" * (512 * 1024)
        pulled = []

        def chunks():
            for _ in range(10):
                pulled.append(1)
                yield chunk

        mock_get.return_value = _response(chunks=chunks())

        with self.assertRaises(CardImageRefused):
            self.sut.download(URL, host=HOST)

        self.assertEqual(len(pulled), 3)

    @patch(GET)
    def test_download_takes_exactly_1_mb(self, mock_get):
        """The limit itself is accepted"""
        mock_get.return_value = _response(
            chunks=[b"0" * MAX_BYTES], headers={"content-length": str(MAX_BYTES)}
        )

        self.assertEqual(len(self.sut.download(URL, host=HOST)), MAX_BYTES)

    @patch(GET)
    def test_download_when_the_cdn_fails(self, mock_get):
        """A server error reaches the caller"""
        mock_get.return_value = _response(500)

        with self.assertRaises(requests.HTTPError):
            self.sut.download(URL, host=HOST)
