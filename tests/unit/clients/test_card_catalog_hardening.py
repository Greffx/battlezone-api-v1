"""
@module: test_card_catalog_hardening

BP-74, Emenda 2: what a catalog download must survive. A card the database cannot hold (item 8),
a promo with no picture over the card (item 5), a line with no end and an address outside Scryfall
(item 10), the pace and the size of the reads (item 15), and the lots of the clients (item 14).
"""

import gzip
import json
import threading
import tracemalloc
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, call, patch

import requests

from application.domain.enums.card_game import CardGame
from infrastructure.clients import scryfall_client, ygoprodeck_client
from infrastructure.clients.card_clients import default_clients
from infrastructure.clients.card_results import (
    MAX_FIELD_LENGTH,
    MAX_IMAGE_URL_LENGTH,
    CardList,
    is_storable,
    to_cards,
)
from infrastructure.clients.digimon_client import DigimonClient
from infrastructure.clients.lorcast_client import LorcastClient
from infrastructure.clients.optcg_client import OptcgClient
from infrastructure.clients.riftcodex_client import RiftcodexClient
from infrastructure.clients.scryfall_client import MAX_LINE_BYTES, ScryfallClient
from infrastructure.clients.tcgdex_client import TcgdexClient
from infrastructure.clients.ygoprodeck_client import CHUNK_BYTES, YgoprodeckClient

from tests.unit.clients.test_card_catalog_clients import (
    _answer,
    _flat,
    _jsonl_gz,
    _optcg_card,
    _scryfall_card,
    _stream,
    _ygo_card,
)


# The real one, taken before any test patches it.
real_get = requests.get


def _item(**fields) -> dict:
    """An item as `_translate` below reads it."""
    return {
        "api_id": "1",
        "name": "Card",
        "name_en": None,
        "image_url": "https://images.example/1.jpg",
        "type": "Type",
        "set_name": "Set",
        **fields,
    }


def _cards(items):
    """The cards `to_cards` keeps of these items."""
    return to_cards(CardGame.MAGIC, items, dict)


class TestToCardsKeepsOnlyWhatTheDatabaseHolds(TestCase):
    """Item 8: one card that makes a write fail stopped the whole game, every day"""

    def test_a_nul_or_a_lone_surrogate_in_any_field_discards_the_card(self):
        """api_id, name, name_en, type, set_name: each one, with each of the two characters"""
        for field in ("api_id", "name", "name_en", "type", "set_name"):
            for bad in ("a\x00b", "a\ud800b", "\udfff"):
                with self.subTest(field=field, bad=bad):
                    self.assertEqual(_cards([_item(**{field: bad})]), [])

    def test_a_tab_or_a_line_break_is_a_text_like_any_other_in_the_type_and_the_set(self):
        """Only the two characters that PostgreSQL or UTF-8 refuse are discarded there; in the id,
        the name and the English name of Magic the deck request refuses every control character
        (Emenda 7, B1: see test_storable_control_characters)"""
        cards = _cards([_item(type="Two\tWords\nHere", set_name="A\rB")])

        self.assertEqual(len(cards), 1)

    def test_501_characters_in_the_id_or_a_name_are_discarded_and_500_are_kept(self):
        """The btree of the game and name, and of the game and id, refuse an entry past 2,704
        bytes: 500 characters of 4 bytes are 2,000. The 500 are kept in Pokémon: a Magic card
        has a shorter limit on its English name (see test_oracle_name_limit)"""
        self.assertEqual(MAX_FIELD_LENGTH, 500)

        for field in ("api_id", "name", "name_en"):
            with self.subTest(field=field):
                self.assertEqual(_cards([_item(**{field: "x" * 501})]), [])
                self.assertEqual(
                    len(to_cards(CardGame.POKEMON, [_item(**{field: "x" * 500})], dict)), 1
                )

    def test_the_type_and_the_set_are_limited_to_500_characters_and_the_picture_to_2000(self):
        """The three have no index, but a field a thousand times longer than any real one is
        not a card: 501 characters of type or set, 2,001 of the picture address are discarded,
        and the exact limits are kept"""
        prefix = "https://images.example/"
        long_url = prefix + "x" * (MAX_IMAGE_URL_LENGTH - len(prefix))

        self.assertEqual(MAX_IMAGE_URL_LENGTH, 2000)
        self.assertEqual(len(long_url), 2000)
        self.assertEqual(
            len(_cards([_item(type="x" * 500, set_name="y" * 500, image_url=long_url)])), 1
        )

        for field, value in (
            ("type", "x" * 501),
            ("set_name", "y" * 501),
            ("image_url", long_url + "x"),
        ):
            with self.subTest(field=field):
                self.assertEqual(_cards([_item(**{field: value})]), [])

    def test_the_discarded_are_counted_and_logged_once_however_many_they_are(self):
        """1,000 bad cards are one line of log, not a thousand, and `skipped` says 1,000; the
        first one is named so the log can be followed"""
        items = [_item(api_id=f"bad-{index}", name="x\x00") for index in range(1000)]
        items.append(_item(api_id="good"))

        with self.assertLogs("infrastructure.clients.card_results", "INFO") as logs:
            cards = _cards(items)

        self.assertEqual([card.api_id for card in cards], ["good"])
        self.assertEqual(cards.skipped, 1000)
        self.assertEqual(len(logs.output), 1)
        self.assertIn("Skipped 1000 magic cards, the first 'bad-0'", logs.output[0])

    def test_every_way_of_being_left_out_is_counted(self):
        """An item with a field missing, an address that is not https, an empty address where
        it is not allowed, a NUL and an id too long: five items, five skipped"""

        def translate(item):
            if item == "missing":
                raise KeyError("name")

            return item

        items = [
            "missing",
            _item(api_id="a", image_url="http://insecure.example/a.png"),
            _item(api_id="b", image_url=""),
            _item(api_id="c", name="a\x00"),
            _item(api_id="d" * 501),
            _item(api_id="ok"),
        ]

        cards = to_cards(CardGame.MAGIC, items, translate)

        self.assertEqual([card.api_id for card in cards], ["ok"])
        self.assertEqual(cards.skipped, 5)

    def test_nothing_discarded_is_no_log_and_a_zero(self):
        """The quiet case of every search"""
        with self.assertNoLogs("infrastructure.clients.card_results", "INFO"):
            cards = _cards([_item(api_id="a"), _item(api_id="b")])

        self.assertEqual(cards.skipped, 0)

    def test_a_bad_card_among_three_leaves_the_other_two_and_says_so(self):
        """One in the middle: the others pass, and the log has the discard"""
        items = [_item(api_id="a"), _item(api_id="b", name="x\x00"), _item(api_id="c")]

        with self.assertLogs("infrastructure.clients.card_results", "INFO") as logs:
            cards = _cards(items)

        self.assertEqual([card.api_id for card in cards], ["a", "c"])
        self.assertEqual(len(logs.output), 1)
        self.assertIn("Skipped 1 magic cards, the first 'b'", logs.output[0])

    def test_the_rule_is_the_one_of_the_search_by_the_api_too(self):
        """A NUL in a card of a search used to make the save of that term fail"""
        self.assertFalse(is_storable(_cards_one(name="a\x00")))
        self.assertTrue(is_storable(_cards_one(name="a")))


def _cards_one(**fields):
    """A Card with these fields changed."""
    from application.domain.models.card import Card  # pylint: disable=import-outside-toplevel

    return Card(game=CardGame.MAGIC, **_item(**fields))


class TestAPromoWithNoPictureNeverReplacesTheCard(TestCase):
    """Item 5: OP01-025 is in the sets with a picture and in the promos without one"""

    def _printings(self, sets, promos):
        """What the catalog keeps when the sets list and the promos list answer these."""
        with patch("infrastructure.clients.optcg_client._PACE"):
            with patch("infrastructure.clients.optcg_client.requests.get") as get:
                get.side_effect = [_answer(sets), _answer([]), _answer(promos)]

                return _flat(OptcgClient().iter_catalog())

    def test_the_one_with_a_picture_stays_whichever_list_comes_first(self):
        """Sets first, promos first: the picture wins in both"""
        with_picture = _optcg_card("OP01-025", card_name="Roronoa Zoro (025)")
        without = _optcg_card("OP01-025", card_name="Zoro Promo", card_image=None)

        for sets, promos in (([with_picture], [without]), ([without], [with_picture])):
            with self.subTest(first="sets" if sets[0] is with_picture else "promos"):
                [card] = self._printings(sets, promos)

                self.assertEqual(card.name, "Roronoa Zoro (025)")
                self.assertTrue(card.image_url)

    def test_two_with_no_picture_leave_one(self):
        """The last, by the rule of the lists"""
        first = _optcg_card("OP01-025", card_name="First", card_image=None)
        second = _optcg_card("OP01-025", card_name="Second", card_image=None)

        [card] = self._printings([first], [second])

        self.assertEqual((card.name, card.image_url), ("Second", ""))

    def test_two_with_a_picture_leave_the_last_in_the_place_of_the_first(self):
        """As the search: the promo list answers again and wins, the card keeps its place"""
        sets = [_optcg_card("OP01-025", card_name="Sets"), _optcg_card("OP01-030")]
        promos = [_optcg_card("OP01-025", card_name="Promos")]

        cards = self._printings(sets, promos)

        self.assertEqual([(c.api_id, c.name) for c in cards][0], ("OP01-025", "Promos"))
        self.assertEqual(len(cards), 2)

    def test_a_promo_with_no_picture_and_no_other_card_is_kept(self):
        """The catalog keeps the card with no picture when nothing better is there"""
        [card] = self._printings([], [_optcg_card("P-001", card_image=None)])

        self.assertEqual((card.api_id, card.image_url), ("P-001", ""))


@patch("infrastructure.clients.scryfall_client._PACE")
@patch("infrastructure.clients.scryfall_client.requests.get")
class TestScryfallDownloadIsBoundedAndChecked(TestCase):
    """Item 10"""

    ENTRY = {"jsonl_download_uri": "https://data.scryfall.io/oracle-cards/oracle.jsonl.gz"}

    @staticmethod
    def _file(data: bytes):
        """A response whose raw body is these bytes."""
        return _answer(raw=SimpleNamespace(read=BytesIO(data).read))

    def test_a_line_with_no_end_is_an_error_and_the_memory_stays_small(self, mock_get, unused_pace):
        """A .gz of a few KB that holds 400 MB of one line used to be read whole (842 MB of
        memory); a line past 1 MB is an error, and the process never holds more than that"""
        bomb = gzip.compress(b"a" * (40 * 1024 * 1024))
        self.assertLess(len(bomb), 100 * 1024)
        mock_get.side_effect = [_answer(self.ENTRY), self._file(bomb)]

        tracemalloc.start()

        try:
            with self.assertRaisesRegex(ValueError, "longer than"):
                list(ScryfallClient().iter_catalog())

            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()

        self.assertLess(peak, 20 * 1024 * 1024)
        self.assertEqual(MAX_LINE_BYTES, 1024 * 1024)

    def test_a_line_of_exactly_the_limit_is_read_and_one_byte_more_is_not(
        self, unused_get, unused_pace
    ):
        """The edge of the bound, the line break counted: MAX_LINE_BYTES bytes pass, one more
        is refused"""
        # The literal first: with a limit of 10 GB the lines below would be built in memory.
        self.assertEqual(MAX_LINE_BYTES, 1_048_576)
        empty = len(json.dumps({"p": ""}).encode()) + 1

        def line(size):
            return json.dumps({"p": "x" * (size - empty)}).encode() + b"\n"

        self.assertEqual(len(line(1_048_576)), 1_048_576)
        self.assertEqual(
            len(list(scryfall_client._json_lines(BytesIO(line(1_048_576))))), 1  # pylint: disable=protected-access
        )

        with self.assertRaises(ValueError):
            list(scryfall_client._json_lines(BytesIO(line(1_048_576 + 1))))  # pylint: disable=protected-access

    def test_a_blank_line_in_the_middle_is_skipped(self, mock_get, unused_pace):
        """A line break too many does not stop the file"""
        data = gzip.compress(
            json.dumps(_scryfall_card(1)).encode()
            + b"\n\n   \n"
            + json.dumps(_scryfall_card(2)).encode()
            + b"\n"
        )
        mock_get.side_effect = [_answer(self.ENTRY), self._file(data)]

        cards = _flat(ScryfallClient().iter_catalog())

        self.assertEqual([card.api_id for card in cards], ["id-1", "id-2"])

    def test_the_extras_count_as_discarded_and_are_not_stored(self, mock_get, unused_pace):
        """2,500 lines, 1,200 of them tokens and the like: the lots are cut before the extras go,
        so `skipped` carries them and the ceiling of the service counts them; the cards are the
        1,300 that are not extras"""
        extras = ("token", "emblem", "art_series", "planar")
        cards = [
            _scryfall_card(index, layout=extras[index % 4] if index % 25 < 12 else "normal")
            for index in range(2500)
        ]
        wanted = sum(card["layout"] in extras for card in cards)
        mock_get.side_effect = [_answer(self.ENTRY), self._file(_jsonl_gz(cards))]

        lots = list(ScryfallClient().iter_catalog())

        self.assertEqual(wanted, 1200)
        self.assertEqual(sum(lot.skipped for lot in lots), 1200)
        self.assertEqual(sum(len(lot) for lot in lots), 1300)
        self.assertEqual([len(lot) + lot.skipped for lot in lots], [1000, 1000, 500])
        extra_ids = {card["id"] for card in cards if card["layout"] in extras}
        self.assertFalse(extra_ids & {c.api_id for lot in lots for c in lot})

    def test_a_file_of_only_extras_reaches_the_ceiling_and_stores_nothing(
        self, mock_get, unused_pace
    ):
        """The source of the hacker: tokens without end. Every lot is empty with `skipped` of a
        thousand, and the service stops the load at the ceiling with no card written"""
        # pylint: disable=import-outside-toplevel
        from application.services.card_catalog_service import (
            CATALOG_CEILING_FACTOR,
            CATALOG_MIN_SIZE,
            CardCatalogService,
        )

        tokens = [_scryfall_card(index, layout="token") for index in range(1000)]
        repo = MagicMock()
        repo.get_catalog.return_value = {}
        repo.get_catalog_sizes.return_value = {}
        repo.try_lock_catalog.return_value = True
        repo.delete_stale_cards.return_value = 0
        repo.last_card_id.return_value = 5
        data = _jsonl_gz(tokens * 100)
        mock_get.side_effect = [_answer(self.ENTRY), self._file(data)]
        ceiling = CATALOG_CEILING_FACTOR * CATALOG_MIN_SIZE[CardGame.MAGIC]["en"]

        with self.assertRaisesRegex(ValueError, f"more than {ceiling} cards"):
            CardCatalogService(
                repo=repo, clients={CardGame.MAGIC: ScryfallClient()}
            ).sync_game(CardGame.MAGIC)

        self.assertTrue(all(not c.args[1] for c in repo.save_cards.call_args_list))
        repo.mark_catalog_synced.assert_not_called()

    def test_an_address_outside_scryfall_is_never_fetched(self, mock_get, unused_pace):
        """An http address, a host of someone else, a host that only starts like Scryfall's"""
        for url in (
            "http://127.0.0.1/oracle.jsonl.gz",
            "https://evil.example/oracle.jsonl.gz",
            "https://data.scryfall.io.evil.com/oracle.jsonl.gz",
            "https://notscryfall.io/oracle.jsonl.gz",
            "https://data.scryfall.io@evil.example/oracle.jsonl.gz",
        ):
            with self.subTest(url=url):
                mock_get.reset_mock()
                mock_get.side_effect = [_answer({"jsonl_download_uri": url})]

                with self.assertRaisesRegex(ValueError, "outside scryfall.io"):
                    list(ScryfallClient().iter_catalog())

                self.assertEqual(mock_get.call_count, 1)

    def test_the_domain_and_its_subdomains_are_fetched_and_a_redirect_is_not_followed(
        self, mock_get, unused_pace
    ):
        """scryfall.io itself and data.scryfall.io are fine; the file is asked for without
        following a redirect, and a redirect answer is an error"""
        data = _jsonl_gz([_scryfall_card(1)])

        for url in ("https://scryfall.io/f.gz", "https://data.scryfall.io/f.gz"):
            with self.subTest(url=url):
                mock_get.reset_mock()
                mock_get.side_effect = [
                    _answer({"jsonl_download_uri": url}), self._file(data)
                ]

                self.assertEqual(len(_flat(ScryfallClient().iter_catalog())), 1)
                self.assertIs(mock_get.call_args_list[1].kwargs["allow_redirects"], False)

        redirect = self._file(data)
        redirect.status_code = 302
        mock_get.side_effect = [_answer(self.ENTRY), redirect]

        with self.assertRaisesRegex(ValueError, "302"):
            list(ScryfallClient().iter_catalog())

    def test_a_failed_bulk_data_is_an_http_error(self, mock_get, unused_pace):
        """The entry's own 500 is not a missing field"""
        mock_get.side_effect = [_answer(status=500)]

        with self.assertRaises(requests.HTTPError):
            list(ScryfallClient().iter_catalog())

    def test_a_file_served_with_content_encoding_gzip_is_read(self, mock_get, unused_pace):
        """A real HTTP server that says `Content-Encoding: gzip` on a .gz: the connection must not
        decode it before `GzipFile`. This passes with no `decode_content = False` line at all,
        because `requests` opens `raw` undecoded: the line and its comment were taken out"""
        body = _jsonl_gz([_scryfall_card(1), _scryfall_card(2)])

        class Handler(BaseHTTPRequestHandler):
            """Serves the file with a content-encoding header."""

            def do_GET(self):  # pylint: disable=invalid-name
                """Answer the file."""
                self.send_response(200)
                self.send_header("Content-Type", "application/gzip")
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                """No noise."""

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_port}/oracle.jsonl.gz"
        entry = _answer({"jsonl_download_uri": url})
        mock_get.side_effect = lambda target, timeout, **kwargs: (
            entry
            if target == scryfall_client.BULK_URL
            else real_get(target, timeout=timeout, **kwargs)
        )

        with patch.object(scryfall_client, "https_host", return_value="data.scryfall.io"):
            cards = _flat(ScryfallClient().iter_catalog())

        self.assertEqual([card.api_id for card in cards], ["id-1", "id-2"])


class TestThePaceAndTheSizeOfTheReads(TestCase):
    """Item 15: the calls of the catalog wait for their turn, and the file is read in pieces"""

    @patch("infrastructure.clients.ygoprodeck_client._PACE")
    @patch("infrastructure.clients.ygoprodeck_client.requests.get")
    def test_yugioh_waits_for_its_turn_and_reads_in_pieces_of_64_kb(self, mock_get, pace):
        """One wait, before the request; the pieces asked of the stream are 64 KB (the 20 requests
        a second that get the server blocked for an hour)"""
        response = _answer(pieces=_stream({"data": [_ygo_card(1)]}))
        mock_get.return_value = response

        list(YgoprodeckClient().iter_catalog("en"))

        pace.wait.assert_called_once_with()
        response.iter_content.assert_called_once_with(CHUNK_BYTES)
        self.assertEqual(CHUNK_BYTES, 64 * 1024)
        self.assertEqual(ygoprodeck_client.MIN_INTERVAL_SECONDS, 0.1)

    @patch("infrastructure.clients.optcg_client._PACE")
    @patch("infrastructure.clients.optcg_client.requests.get")
    def test_one_piece_waits_before_each_of_its_three_lists(self, mock_get, pace):
        """Three waits for three requests"""
        mock_get.side_effect = [_answer([]), _answer([]), _answer([])]

        list(OptcgClient().iter_catalog())

        self.assertEqual(pace.wait.call_args_list, [call(), call(), call()])

    @patch("infrastructure.clients.riftcodex_client._PACE")
    @patch("infrastructure.clients.riftcodex_client.requests.get")
    def test_riftbound_waits_before_each_page(self, mock_get, pace):
        """One wait for each page, the empty one included"""
        mock_get.side_effect = [_answer({"items": []})]

        list(RiftcodexClient().iter_catalog())

        pace.wait.assert_called_once_with()


class TestEveryClientHandsOverLotsOfAThousand(TestCase):
    """Item 14: the service stores the lots as they come, so each client cuts its own"""

    def test_digimon_cuts_its_one_answer(self):
        """4586 cards come in five lots"""
        items = [
            {"name": f"D{i}", "type": "Digimon", "id": f"BT1-{i:03}", "set_name": ["BT-01"]}
            for i in range(2001)
        ]
        with patch("infrastructure.clients.digimon_client._PACE"):
            with patch("infrastructure.clients.digimon_client.requests.get") as get:
                get.return_value = _answer(items)

                lots = list(DigimonClient().iter_catalog())

        self.assertEqual([len(lot) for lot in lots], [1000, 1000, 1])

    def test_pokemon_cuts_a_page_of_ten_thousand_and_the_portuguese_list(self):
        """The English page and the Portuguese list are cut into lots of a thousand"""
        client = TcgdexClient()
        cards = [MagicMock(api_id=str(i)) for i in range(2500)]

        def english(store):
            store["x"] = {}
            yield CardList(cards)

        with patch.object(TcgdexClient, "iter_catalog_en", side_effect=english):
            with patch.object(TcgdexClient, "get_catalog_pt", return_value=cards[:1500]):
                self.assertEqual([len(lot) for lot in client.iter_catalog("en")], [1000, 1000, 500])
                self.assertEqual([len(lot) for lot in client.iter_catalog("pt")], [1000, 500])

    def test_lorcana_yields_nothing_for_a_set_with_no_new_name(self):
        """A set is a lot at most, and an empty one is no lot"""
        with patch("infrastructure.clients.lorcast_client._PACE"):
            with patch("infrastructure.clients.lorcast_client.requests.get") as get:
                get.side_effect = [_answer({"results": [{"code": "1"}]}), _answer([])]

                self.assertEqual(list(LorcastClient().iter_catalog()), [])


class TestTheClientsOfTheSevenGames(TestCase):
    """Item 15: the table of clients is one, and it is the right type for every game"""

    def test_the_table_is_the_right_client_for_each_game(self):
        """A client of Magic for Lorcana would load the wrong catalog under the wrong name"""
        expected = {
            CardGame.POKEMON: TcgdexClient,
            CardGame.MAGIC: ScryfallClient,
            CardGame.YUGIOH: YgoprodeckClient,
            CardGame.LORCANA: LorcastClient,
            CardGame.ONE_PIECE: OptcgClient,
            CardGame.RIFTBOUND: RiftcodexClient,
            CardGame.DIGIMON: DigimonClient,
        }

        clients = default_clients()

        self.assertEqual(set(clients), set(CardGame))
        for game, kind in expected.items():
            with self.subTest(game=game):
                self.assertIs(type(clients[game]), kind)

    def test_both_services_take_the_same_table(self):
        """The catalog job and the search build their clients from it, with no arguments"""
        # pylint: disable=import-outside-toplevel,protected-access
        from application.services.card_catalog_service import CardCatalogService
        from application.services.cards_service import CardsService

        for service in (CardCatalogService(repo=MagicMock()), CardsService(repo=MagicMock())):
            with self.subTest(service=type(service).__name__):
                self.assertEqual(
                    {game: type(client) for game, client in service._clients.items()},
                    {game: type(client) for game, client in default_clients().items()},
                )
