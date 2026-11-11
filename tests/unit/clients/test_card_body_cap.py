"""
@module: test_card_body_cap

BP-74, Emenda 4, item 2: an answer of a card API that is read whole is read up to 20 MiB, and
longer than that is an error before it fills the memory of the process.
"""

import gzip
import threading
import tracemalloc
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
from unittest import TestCase
from unittest.mock import MagicMock, patch

import requests

from infrastructure.clients.card_results import MAX_BODY_BYTES, capped
from infrastructure.clients.digimon_client import DigimonClient
from infrastructure.clients.lorcast_client import LorcastClient
from infrastructure.clients.optcg_client import OptcgClient
from infrastructure.clients.riftcodex_client import RiftcodexClient
from infrastructure.clients.scryfall_client import ScryfallClient
from infrastructure.clients.tcgdex_client import TcgdexClient

MIB = 1024 * 1024
PIECE = 64 * 1024


def _body(headers=None, pieces=None) -> MagicMock:
    """A response whose body has not been read: its headers and the pieces `iter_content` gives."""
    response = MagicMock()
    response.status_code = 200
    response.headers = headers or {}
    response.iter_content.side_effect = lambda size: iter(pieces if pieces is not None else [])

    return response


def _huge() -> MagicMock:
    """A response with no Content-Length and 21 MiB of body, which is what chunked looks like."""
    return _body(pieces=[b"x" * MIB] * 21)


class TestCapped(TestCase):
    """The reader of an answer with a limit"""

    def test_the_limit_is_20_mib(self):
        """4.5 times the biggest answer of the catalogs (Digimon, 4.4 MB)"""
        self.assertEqual(MAX_BODY_BYTES, 20 * 1024 * 1024)

    def test_a_content_length_over_the_limit_is_refused_before_a_byte_is_read(self):
        """21 MiB declared: nothing is asked of `iter_content`, and the connection is closed"""
        response = _body({"Content-Length": str(21 * MIB)}, [b"x"])

        with self.assertRaisesRegex(ValueError, "longer than 20971520 bytes"):
            capped(response)

        response.iter_content.assert_not_called()
        response.close.assert_called_once_with()

    def test_exactly_the_limit_declared_passes(self):
        """The edge: 20 MiB is fine, 20 MiB and one byte is not"""
        response = _body({"Content-Length": str(MAX_BODY_BYTES)}, [b"x" * PIECE] * 320)

        self.assertIs(capped(response), response)

        response = _body({"Content-Length": str(MAX_BODY_BYTES + 1)}, [])

        with self.assertRaises(ValueError):
            capped(response)

    def test_a_body_with_no_length_is_counted_as_it_comes_and_refused_past_the_limit(self):
        """21 MiB in pieces of 64 KiB: at most the limit and one piece is read, then the error"""
        read = []

        def pieces():
            for _ in range(21 * 16):
                read.append(PIECE)

                yield b"x" * PIECE

        response = MagicMock()
        response.headers = {}
        response.iter_content.side_effect = lambda size: pieces()

        with self.assertRaises(ValueError):
            capped(response)

        self.assertEqual(sum(read), MAX_BODY_BYTES + PIECE)
        response.iter_content.assert_called_once_with(PIECE)
        response.close.assert_called_once_with()

    def test_a_body_of_tiny_pieces_costs_its_size_and_not_a_python_object_for_each(self):
        """A MiB in pieces of 3 bytes (350,000 of them, 40 bytes of object each in a list): the
        buffer holds the body and not the pieces, under 6 MiB at the peak, and the body is whole"""
        response = MagicMock()
        response.headers = {}
        # A new object each, as the sockets give them (a literal repeated would be one object).
        response.iter_content.side_effect = lambda size: (
            bytes(bytearray(b"abc")) for _ in range(350_000)
        )

        tracemalloc.start()
        try:
            capped(response)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()

        self.assertEqual(response._content, b"abc" * 350_000)  # pylint: disable=protected-access
        self.assertLess(peak, 6 * MIB)

    def test_exactly_the_limit_in_pieces_passes_and_is_not_closed(self):
        """20 MiB read: the answer is returned whole, and an answer that was read to the end
        has nothing to close"""
        response = _body(pieces=[b"x" * PIECE] * 320)

        self.assertIs(capped(response), response)
        response.close.assert_not_called()

    def test_the_answer_returned_has_its_body_in_place(self):
        """A real `requests` response: `.json()`, `.text` and `.content` work as on any other"""
        real = requests.Response()
        real.status_code = 200
        real.raw = BytesIO(b'{"name": "Ac\xc3\xa7\xc3\xa3o"}')

        answer = capped(real)

        self.assertEqual(answer.json(), {"name": "Acção"})
        self.assertEqual(answer.content, b'{"name": "Ac\xc3\xa7\xc3\xa3o"}')

    def test_the_decoded_bytes_are_the_ones_counted(self):
        """A small body that inflates to megabytes (a compressed bomb) is stopped by what it
        becomes, and not by the few KB it was: a local server with `Content-Encoding: gzip`"""
        bomb = gzip.compress(b"\0" * (3 * MIB))
        self.assertLess(len(bomb), 10_000)

        class Handler(BaseHTTPRequestHandler):
            """Serves the bomb."""

            def do_GET(self):  # pylint: disable=invalid-name
                """Answer it."""
                self.send_response(200)
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Content-Length", str(len(bomb)))
                self.end_headers()
                self.wfile.write(bomb)

            def log_message(self, *args):  # pylint: disable=arguments-differ
                """No noise."""

        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_port}/"

        with self.assertRaises(ValueError):
            capped(requests.get(url, stream=True, timeout=10), limit=MIB)

        self.assertEqual(len(capped(requests.get(url, stream=True, timeout=10)).content), 3 * MIB)


class TestEveryPointThatReadsAnAnswerWholeIsCapped(TestCase):
    """One test for each place a client calls an API and parses the body: a 21 MiB answer is a
    ValueError, the call is made with `stream=True`, and the connection is closed"""

    def _refuses(self, target: str, action, method: str = "get"):
        """Run `action` with the HTTP of the module answering 21 MiB and check it was refused."""
        response = _huge()

        module = target.rsplit(".", 1)[0]

        with patch(f"{module}._PACE"), patch(
            f"{target}.{method}", return_value=response
        ) as mock_http:
            with self.assertRaises(ValueError):
                action()

        self.assertIs(mock_http.call_args.kwargs["stream"], True)
        response.close.assert_called_once_with()

    def test_lorcana_search_and_catalog(self):
        """`LorcastClient._get`, the point of the search and of the catalog"""
        target = "infrastructure.clients.lorcast_client.requests"
        self._refuses(target, lambda: LorcastClient().search("elsa"))
        self._refuses(target, lambda: list(LorcastClient().iter_catalog()))

    def test_digimon_search_and_catalog(self):
        """`DigimonClient._get`"""
        target = "infrastructure.clients.digimon_client.requests"
        self._refuses(target, lambda: DigimonClient().search("agumon"))
        self._refuses(target, lambda: list(DigimonClient().iter_catalog()))

    def test_one_piece_name_search(self):
        """`OptcgClient._search_catalog`"""
        self._refuses(
            "infrastructure.clients.optcg_client.requests", lambda: OptcgClient().search("luffy")
        )

    def test_one_piece_card_by_code(self):
        """`OptcgClient._get`"""
        self._refuses(
            "infrastructure.clients.optcg_client.requests",
            lambda: OptcgClient().get_card("OP01-001"),
        )

    def test_one_piece_catalog_lists(self):
        """The loop of the three lists of `iter_catalog`"""
        self._refuses(
            "infrastructure.clients.optcg_client.requests",
            lambda: list(OptcgClient().iter_catalog()),
        )

    def test_riftbound_search_and_catalog(self):
        """The two calls of `RiftcodexClient`"""
        target = "infrastructure.clients.riftcodex_client.requests"
        self._refuses(target, lambda: RiftcodexClient().search("jinx"))
        self._refuses(target, lambda: list(RiftcodexClient().iter_catalog()))

    def test_pokemon_get_and_graphql(self):
        """`tcgdex_client._send`, the one point of the REST calls and of GraphQL"""
        target = "infrastructure.clients.tcgdex_client._SESSION"
        self._refuses(target, lambda: TcgdexClient().list_set_ids())
        self._refuses(target, lambda: TcgdexClient().get_printings(["sv06-128"]), method="post")

    def test_magic_bulk_data_entry(self):
        """The `entry` of the bulk data of Scryfall, the line the catalog added"""
        self._refuses(
            "infrastructure.clients.scryfall_client.requests",
            lambda: list(ScryfallClient().iter_catalog()),
        )

    def test_magic_bulk_entry_with_a_bad_status_is_the_failure_of_the_api_not_of_the_size(self):
        """A 503 with a body past the limit is `HTTPError` (the API is down, 502 to the player),
        and not the `ValueError` of a size: the status is looked at before the body is read"""
        response = _huge()
        response.raise_for_status.side_effect = requests.HTTPError("503")

        with patch("infrastructure.clients.scryfall_client._PACE"), patch(
            "infrastructure.clients.scryfall_client.requests.get", return_value=response
        ):
            with self.assertRaises(requests.HTTPError):
                list(ScryfallClient().iter_catalog())

        response.iter_content.assert_not_called()

    def test_an_answer_inside_the_limit_is_parsed_as_before(self):
        """The cap changes nothing for the real sizes: Lorcana's list of sets is read"""
        real = requests.Response()
        real.status_code = 200
        real.raw = BytesIO(b'{"results": []}')

        with patch("infrastructure.clients.lorcast_client._PACE"), patch(
            "infrastructure.clients.lorcast_client.requests.get", return_value=real
        ):
            self.assertEqual(LorcastClient().search("elsa"), [])
