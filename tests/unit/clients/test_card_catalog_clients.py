"""
@module: test_card_catalog_clients

BP-74: the whole catalog of each game, as its client reads it from the API. The HTTP is
replaced by a fake server, so no test touches the network; the payloads are cut from what the
APIs answered on 07/11/2026.
"""

import gzip
import io
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

import requests

from application.domain.enums.card_game import CardGame
from infrastructure.clients import (
    digimon_client,
    lorcast_client,
    optcg_client,
    riftcodex_client,
    scryfall_client,
    ygoprodeck_client,
)
from infrastructure.clients.card_image_client import USER_AGENT
from infrastructure.clients.card_results import CATALOG_LOT_SIZE, in_lots, iter_json_array
from infrastructure.clients.digimon_client import DigimonClient
from infrastructure.clients.lorcast_client import LorcastClient
from infrastructure.clients.optcg_client import OptcgClient
from infrastructure.clients.riftcodex_client import RiftcodexClient
from infrastructure.clients.scryfall_client import ScryfallClient
from infrastructure.clients.tcgdex_client import TcgdexClient
from infrastructure.clients.ygoprodeck_client import YgoprodeckClient


def _answer(body=None, status: int = 200, *, text: str = "", pieces=None, raw=None):
    """A fake requests response; also the context manager `requests.get(stream=True)` is."""
    response = MagicMock()
    response.status_code = status
    response.json.return_value = body
    response.text = text
    response.iter_content.return_value = pieces or []
    response.raw = raw
    response.__enter__.return_value = response

    if status >= 400:
        response.raise_for_status.side_effect = requests.HTTPError(str(status))

    return response


def _flat(lots) -> list:
    """The cards of a catalog, lot after lot."""
    return [card for lot in lots for card in lot]


class TestIterJsonArray(TestCase):
    """The reader of a big answer: one item at a time, in whatever pieces it arrives"""

    BODY = json.dumps(
        {"data": [{"id": 1, "name": "Ação"}, {"id": 2, "name": "]},{"}, {"id": 3}], "x": 1},
        ensure_ascii=False,
    ).encode("utf-8")

    def test_it_yields_every_item_whatever_the_size_of_the_pieces(self):
        """One byte at a time cuts the keys, the strings and the two-byte letters; a
        bracket inside a string is no end of the array"""
        expected = [{"id": 1, "name": "Ação"}, {"id": 2, "name": "]},{"}, {"id": 3}]

        for size in (1, 2, 3, 7, 64, len(self.BODY)):
            with self.subTest(size=size):
                pieces = [self.BODY[start : start + size] for start in range(0, len(self.BODY), size)]

                self.assertEqual(list(iter_json_array(pieces, "data")), expected)

    def test_other_keys_before_the_array_are_skipped(self):
        """The array is found by its name"""
        body = b'{"meta": {"total": 3}, "data": [1, 2]}'

        self.assertEqual(list(iter_json_array([body], "data")), [1, 2])

    def test_an_empty_array_is_no_items_and_not_an_error(self):
        """A catalog with no card is the floor's to refuse, not the reader's"""
        self.assertEqual(list(iter_json_array([b'{"data": []}'], "data")), [])

    def test_an_answer_cut_short_raises_instead_of_ending_quietly(self):
        """The connection dropped halfway: the items so far come, then the error"""
        body = b'{"data": [{"id": 1}, {"id": 2}, {"id'
        seen = []

        with self.assertRaisesRegex(ValueError, "ended before the array 'data'"):
            for item in iter_json_array([body[:20], body[20:]], "data"):
                seen.append(item)

        self.assertEqual(seen, [{"id": 1}, {"id": 2}])

    def test_an_answer_with_no_such_array_raises(self):
        """A 200 with an error object is not an empty catalog"""
        with self.assertRaises(ValueError):
            list(iter_json_array([b'{"error": "rate limited"}'], "data"))


class TestInLots(TestCase):
    """The cut of a stream into the lots of a commit"""

    def test_it_cuts_in_order_and_keeps_the_rest(self):
        """2 lots of 3 and one of 1"""
        self.assertEqual(list(in_lots(range(7), 3)), [[0, 1, 2], [3, 4, 5], [6]])

    def test_no_items_is_no_lot(self):
        """Nothing to commit"""
        self.assertEqual(list(in_lots([], 3)), [])

    def test_a_lot_is_a_thousand_by_default(self):
        """The size of a commit"""
        self.assertEqual(CATALOG_LOT_SIZE, 1000)
        self.assertEqual([len(lot) for lot in in_lots(range(2001))], [1000, 1000, 1])


def _scryfall_card(index: int, **fields) -> dict:
    """A card of the oracle file."""
    return {
        "id": f"id-{index}",
        "name": f"Card {index}",
        "layout": "normal",
        "type_line": "Creature",
        "set_name": "Set",
        "image_uris": {"normal": f"https://cards.scryfall.io/normal/{index}.jpg"},
        **fields,
    }


def _jsonl_gz(cards: list) -> bytes:
    """The file as Scryfall serves it: one JSON object a line, gzipped."""
    return gzip.compress(("\n".join(json.dumps(card) for card in cards) + "\n").encode("utf-8"))


@patch("infrastructure.clients.scryfall_client._PACE")
@patch("infrastructure.clients.scryfall_client.requests.get")
class TestScryfallCatalog(TestCase):
    """ScryfallClient.iter_catalog"""

    ENTRY = {"jsonl_download_uri": "https://data.scryfall.io/oracle-cards/oracle.jsonl.gz"}

    def _serve(self, mock_get, cards: list, entry=None, raw=None):
        """The two answers: the bulk-data entry, then the file."""
        mock_get.side_effect = [
            _answer(self.ENTRY if entry is None else entry),
            _answer(raw=raw or SimpleNamespace(read=io.BytesIO(_jsonl_gz(cards)).read)),
        ]

    def test_it_asks_the_entry_then_downloads_the_file_as_a_stream(self, mock_get, _pace):
        """Two requests; the file with the User-Agent, as a stream, and never unzipped by
        the connection (it is gzip on its own)"""
        self._serve(mock_get, [_scryfall_card(1)])

        cards = _flat(ScryfallClient().iter_catalog())

        self.assertEqual([card.api_id for card in cards], ["id-1"])
        entry, download = mock_get.call_args_list
        self.assertEqual(entry.args[0], "https://api.scryfall.com/bulk-data/oracle_cards")
        self.assertEqual(entry.kwargs["headers"]["User-Agent"], USER_AGENT)
        self.assertEqual(download.args[0], self.ENTRY["jsonl_download_uri"])
        self.assertTrue(download.kwargs["stream"])
        self.assertEqual(download.kwargs["headers"]["User-Agent"], USER_AGENT)

    def test_the_card_is_the_one_the_search_makes(self, mock_get, _pace):
        """Same fields as the search of the game, in English, one row per card"""
        item = _scryfall_card(
            1,
            card_faces=[{"type_line": "Front"}, {"type_line": "Back"}],
            type_line=None,
            image_uris=None,
        )
        item["card_faces"][0]["image_uris"] = {"normal": "https://cards.scryfall.io/n/f.jpg"}
        self._serve(mock_get, [item])

        [card] = _flat(ScryfallClient().iter_catalog())

        [searched] = scryfall_client.to_cards(CardGame.MAGIC, [item], scryfall_client._translate)  # pylint: disable=protected-access
        self.assertEqual(card, searched)
        self.assertEqual(
            (card.name, card.type, card.lang, card.image_url, card.name_en),
            ("Card 1", "Front", "en", "https://cards.scryfall.io/n/f.jpg", None),
        )

    def test_the_extra_cards_stay_out_and_the_card_with_no_picture_stays_in(self, mock_get, _pace):
        """Tokens, emblems and art cards are not for a deck; a card with no picture is,
        with an empty address"""
        extras = [_scryfall_card(i, layout=layout) for i, layout in enumerate(
            sorted(scryfall_client.EXTRA_LAYOUTS), start=10)]
        blank = _scryfall_card(2, image_uris=None)
        self._serve(mock_get, [_scryfall_card(1), *extras, blank, _scryfall_card(3, layout="saga")])

        cards = _flat(ScryfallClient().iter_catalog())

        self.assertEqual([card.api_id for card in cards], ["id-1", "id-2", "id-3"])
        self.assertEqual(cards[1].image_url, "")

    def test_the_extras_are_the_ones_the_search_hides(self, _get, _pace):
        """The list measured on 07/11/2026"""
        self.assertEqual(
            scryfall_client.EXTRA_LAYOUTS,
            {"art_series", "token", "double_faced_token", "emblem", "planar", "scheme",
             "vanguard", "front_card"},
        )

    def test_it_yields_in_lots_of_a_thousand(self, mock_get, _pace):
        """2001 cards are 3 lots, so no commit grows with the file"""
        self._serve(mock_get, [_scryfall_card(i) for i in range(2001)])

        self.assertEqual(
            [len(lot) for lot in ScryfallClient().iter_catalog()], [1000, 1000, 1]
        )

    def test_a_card_with_a_field_missing_is_skipped_and_the_others_go_on(self, mock_get, _pace):
        """One bad card must not empty the catalog"""
        broken = _scryfall_card(2)
        del broken["set_name"]
        self._serve(mock_get, [_scryfall_card(1), broken, _scryfall_card(3)])

        cards = _flat(ScryfallClient().iter_catalog())

        self.assertEqual([card.api_id for card in cards], ["id-1", "id-3"])

    def test_the_entry_without_the_jsonl_file_is_an_error(self, mock_get, _pace):
        """Scryfall changed the shape: nothing is downloaded and nothing is recorded"""
        self._serve(mock_get, [], entry={"download_uri": "https://x/y.json"})

        with self.assertRaisesRegex(ValueError, "JSON Lines"):
            list(ScryfallClient().iter_catalog())

        self.assertEqual(mock_get.call_count, 1)

    def test_a_download_that_is_cut_short_is_an_error(self, mock_get, _pace):
        """A gzip that ends in the middle must not look like a small catalog"""
        whole = _jsonl_gz([_scryfall_card(i) for i in range(50)])
        self._serve(mock_get, [], raw=SimpleNamespace(read=io.BytesIO(whole[: len(whole) // 2]).read))

        with self.assertRaises((EOFError, OSError, ValueError)):
            list(ScryfallClient().iter_catalog())

    def test_a_failed_download_raises(self, mock_get, _pace):
        """A 500 from the CDN"""
        mock_get.side_effect = [_answer(self.ENTRY), _answer(status=500)]

        with self.assertRaises(requests.HTTPError):
            list(ScryfallClient().iter_catalog())

    def test_only_english_is_in_the_file(self, mock_get, _pace):
        """The Portuguese of Magic stays with the API"""
        with self.assertRaises(ValueError):
            list(ScryfallClient().iter_catalog("pt"))

        mock_get.assert_not_called()


def _ygo_card(index: int, **fields) -> dict:
    """A card of cardinfo.php."""
    return {
        "id": index,
        "name": f"Card {index}",
        "type": "Effect Monster",
        "card_sets": [{"set_name": "Set"}],
        "card_images": [{"image_url_small": f"https://images.ygoprodeck.com/s/{index}.jpg"}],
        **fields,
    }


def _stream(body: dict, size: int = 5000) -> list:
    """The body of an answer in pieces."""
    data = json.dumps(body).encode("utf-8")

    return [data[start : start + size] for start in range(0, len(data), size)]


@patch("infrastructure.clients.ygoprodeck_client._PACE")
@patch("infrastructure.clients.ygoprodeck_client.requests.get")
class TestYgoprodeckCatalog(TestCase):
    """YgoprodeckClient.iter_catalog"""

    def test_english_is_one_request_with_no_filter_read_as_a_stream(self, mock_get, _pace):
        """cardinfo.php alone is the whole game"""
        mock_get.return_value = _answer(pieces=_stream({"data": [_ygo_card(1), _ygo_card(2)]}))

        cards = _flat(YgoprodeckClient().iter_catalog("en"))

        self.assertEqual([card.api_id for card in cards], ["1", "2"])
        mock_get.assert_called_once()
        args, kwargs = mock_get.call_args
        self.assertEqual(args[0], "https://db.ygoprodeck.com/api/v7/cardinfo.php")
        self.assertEqual(kwargs["params"], {})
        self.assertTrue(kwargs["stream"])
        self.assertEqual(kwargs["headers"]["User-Agent"], USER_AGENT)

    def test_portuguese_asks_the_language_and_keeps_the_english_name_beside(self, mock_get, _pace):
        """The card is the one the Portuguese search makes: the name in Portuguese, the
        English one in name_en, the picture of the English edition"""
        item = _ygo_card(7, name="Mago Negro", name_en="Dark Magician")
        mock_get.return_value = _answer(pieces=_stream({"data": [item]}))

        [card] = _flat(YgoprodeckClient().iter_catalog("pt"))

        self.assertEqual(mock_get.call_args.kwargs["params"], {"language": "pt"})
        [searched] = ygoprodeck_client.to_cards(
            CardGame.YUGIOH, [item], ygoprodeck_client._translate, lang="pt"  # pylint: disable=protected-access
        )
        self.assertEqual(card, searched)
        self.assertEqual((card.name, card.name_en, card.lang), ("Mago Negro", "Dark Magician", "pt"))

    def test_a_card_with_no_picture_or_no_set_stays_in(self, mock_get, _pace):
        """An empty address and an empty set"""
        blank = _ygo_card(2, card_images=[{}], card_sets=None)
        mock_get.return_value = _answer(pieces=_stream({"data": [blank]}))

        [card] = _flat(YgoprodeckClient().iter_catalog("en"))

        self.assertEqual((card.image_url, card.set_name), ("", ""))

    def test_it_yields_in_lots_of_a_thousand(self, mock_get, _pace):
        """No lot grows with the file"""
        mock_get.return_value = _answer(
            pieces=_stream({"data": [_ygo_card(i) for i in range(1001)]}, 4096)
        )

        self.assertEqual([len(lot) for lot in YgoprodeckClient().iter_catalog("en")], [1000, 1])

    def test_an_answer_cut_short_is_an_error(self, mock_get, _pace):
        """The connection dropped"""
        body = json.dumps({"data": [_ygo_card(i) for i in range(10)]}).encode("utf-8")
        mock_get.return_value = _answer(pieces=[body[: len(body) // 2]])

        with self.assertRaises(ValueError):
            list(YgoprodeckClient().iter_catalog("en"))

    def test_a_failed_answer_raises(self, mock_get, _pace):
        """A 500, or the block of the hour"""
        mock_get.return_value = _answer(status=500)

        with self.assertRaises(requests.HTTPError):
            list(YgoprodeckClient().iter_catalog("en"))


def _lorcast_card(index: int, **fields) -> dict:
    """A card of a set of Lorcast."""
    return {
        "id": f"crd_{index}",
        "name": f"Card {index}",
        "version": None,
        "image_uris": {"digital": {"small": f"https://cards.lorcast.io/{index}.avif"}},
        "type": ["Character"],
        "set": {"name": "The First Chapter"},
        **fields,
    }


@patch("infrastructure.clients.lorcast_client._PACE")
@patch("infrastructure.clients.lorcast_client.requests.get")
class TestLorcastCatalog(TestCase):
    """LorcastClient.iter_catalog"""

    def test_it_asks_the_sets_then_the_cards_of_each(self, mock_get, _pace):
        """1 + one request per set, a lot for each set"""
        mock_get.side_effect = [
            _answer({"results": [{"code": "1"}, {"code": "P1"}, {"code": "a/b"}]}),
            _answer([_lorcast_card(1), _lorcast_card(2)]),
            _answer([_lorcast_card(3)]),
            _answer([_lorcast_card(4)]),
        ]

        lots = list(LorcastClient().iter_catalog())

        self.assertEqual([[card.api_id for card in lot] for lot in lots],
                         [["crd_1", "crd_2"], ["crd_3"], ["crd_4"]])
        self.assertEqual(
            [call.args[0] for call in mock_get.call_args_list],
            [
                "https://api.lorcast.com/v0/sets",
                "https://api.lorcast.com/v0/sets/1/cards",
                "https://api.lorcast.com/v0/sets/P1/cards",
                "https://api.lorcast.com/v0/sets/a%2Fb/cards",
            ],
        )
        self.assertEqual(mock_get.call_args.kwargs["headers"]["User-Agent"], USER_AGENT)

    def test_the_card_is_the_one_the_search_makes(self, mock_get, _pace):
        """The name with the version, the small picture, the types joined"""
        item = _lorcast_card(1, name="Elsa", version="Snow Queen", type=["Character", "Floodborn"])
        mock_get.side_effect = [_answer({"results": [{"code": "1"}]}), _answer([item])]

        [card] = _flat(LorcastClient().iter_catalog())

        [searched] = lorcast_client.to_cards(CardGame.LORCANA, [item], lorcast_client._translate)  # pylint: disable=protected-access
        self.assertEqual(card, searched)
        self.assertEqual((card.name, card.type), ("Elsa - Snow Queen", "Character Floodborn"))

    def test_a_card_with_no_picture_stays_in_the_catalog_and_out_of_the_search(
        self, mock_get, _pace
    ):
        """The empty address only the catalog keeps"""
        item = _lorcast_card(1, image_uris=None)
        mock_get.side_effect = [_answer({"results": [{"code": "1"}]}), _answer([item])]

        [card] = _flat(LorcastClient().iter_catalog())

        self.assertEqual(card.image_url, "")
        mock_get.side_effect = [_answer({"results": [item]})]
        self.assertEqual(LorcastClient().search("card"), [])

    def test_a_set_answered_with_anything_but_a_list_is_an_error(self, mock_get, _pace):
        """An error object is not a set with no card"""
        mock_get.side_effect = [_answer({"results": [{"code": "1"}]}), _answer({"error": "x"})]

        with self.assertRaises(ValueError):
            list(LorcastClient().iter_catalog())

    def test_a_failed_set_raises_and_the_ones_before_were_yielded(self, mock_get, _pace):
        """The job keeps what came and does not record the language"""
        mock_get.side_effect = [
            _answer({"results": [{"code": "1"}, {"code": "2"}]}),
            _answer([_lorcast_card(1)]),
            _answer(status=500),
        ]
        seen = []

        with self.assertRaises(requests.HTTPError):
            for lot in LorcastClient().iter_catalog():
                seen.extend(lot)

        self.assertEqual(len(seen), 1)

    def test_only_english_exists(self, mock_get, _pace):
        """Lorcast has no other language"""
        with self.assertRaises(ValueError):
            list(LorcastClient().iter_catalog("pt"))

        mock_get.assert_not_called()


def _optcg_card(code: str, **fields) -> dict:
    """A printing of optcgapi."""
    return {
        "card_image_id": code,
        "card_name": f"Name {code}",
        "card_image": f"https://optcgapi.com/media/{code}.jpg",
        "card_type": "Character",
        "set_name": "Romance Dawn",
        **fields,
    }


@patch("infrastructure.clients.optcg_client._PACE")
@patch("infrastructure.clients.optcg_client.requests.get")
class TestOptcgCatalog(TestCase):
    """OptcgClient.iter_catalog"""

    def test_it_reads_the_three_whole_lists(self, mock_get, _pace):
        """sets, starter decks and promos: three requests, one lot of cards in their order"""
        mock_get.side_effect = [
            _answer([_optcg_card("OP01-001"), _optcg_card("OP01-001_p1")]),
            _answer([_optcg_card("ST01-001")]),
            _answer([_optcg_card("P-001")]),
        ]

        lots = list(OptcgClient().iter_catalog())

        self.assertEqual(
            [[card.api_id for card in lot] for lot in lots],
            [["OP01-001", "OP01-001_p1", "ST01-001", "P-001"]],
        )
        self.assertEqual(
            [call.args[0] for call in mock_get.call_args_list],
            [
                "https://optcgapi.com/api/allSetCards/",
                "https://optcgapi.com/api/allSTCards/",
                "https://optcgapi.com/api/allPromos/",
            ],
        )
        self.assertEqual(mock_get.call_args.kwargs["headers"]["User-Agent"], USER_AGENT)

    def test_a_printing_in_two_lists_is_one_card_the_last_list_wins_in_the_first_place(
        self, mock_get, _pace
    ):
        """As the search joins the three lists: the promo list answers the printing of the
        starter deck again, with its own set, and the card keeps its place"""
        mock_get.side_effect = [
            _answer([_optcg_card("OP01-001"), _optcg_card("ST01-002", set_name="Sets")]),
            _answer([_optcg_card("ST01-001")]),
            _answer([_optcg_card("ST01-002", set_name="Promos")]),
        ]

        cards = _flat(OptcgClient().iter_catalog())

        self.assertEqual([c.api_id for c in cards], ["OP01-001", "ST01-002", "ST01-001"])
        self.assertEqual(cards[1].set_name, "Promos")

    def test_more_than_a_thousand_printings_are_lots_of_a_thousand(self, mock_get, _pace):
        """No commit grows with the lists"""
        mock_get.side_effect = [
            _answer([_optcg_card(f"OP01-{i:03}") for i in range(1001)]), _answer([]), _answer([])
        ]

        self.assertEqual([len(lot) for lot in OptcgClient().iter_catalog()], [1000, 1])

    def test_the_card_is_the_one_the_search_makes_and_the_code_is_the_id(self, mock_get, _pace):
        """The printing keeps its image id as the api_id, which the import by code reads"""
        item = _optcg_card("OP01-001_p1")
        mock_get.side_effect = [_answer([item]), _answer([]), _answer([])]

        [card] = _flat(OptcgClient().iter_catalog())

        [searched] = optcg_client.to_cards(CardGame.ONE_PIECE, [item], optcg_client._translate)  # pylint: disable=protected-access
        self.assertEqual(card, searched)
        self.assertEqual(card.api_id, "OP01-001_p1")

    def test_a_printing_with_no_picture_stays_in(self, mock_get, _pace):
        """card_image null: the empty address, which the search never kept"""
        item = _optcg_card("OP07-037", card_image=None)
        mock_get.side_effect = [_answer([]), _answer([]), _answer([item])]

        [card] = _flat(OptcgClient().iter_catalog())

        self.assertEqual(card.image_url, "")
        mock_get.side_effect = [_answer([item]), _answer([]), _answer([])]
        self.assertEqual(OptcgClient().search("name"), [])

    def test_a_list_that_is_gone_is_an_error_and_not_an_empty_list(self, mock_get, _pace):
        """The 404 the searches take for 'no match' must not make a smaller catalog complete"""
        mock_get.side_effect = [_answer([_optcg_card("OP01-001")]), _answer(status=404)]

        with self.assertRaises(requests.HTTPError):
            list(OptcgClient().iter_catalog())

    def test_a_list_that_is_not_a_list_is_an_error(self, mock_get, _pace):
        """A 200 with an error object"""
        mock_get.side_effect = [_answer({"detail": "x"})]

        with self.assertRaises(ValueError):
            list(OptcgClient().iter_catalog())

    def test_only_english_exists(self, mock_get, _pace):
        """optcgapi has no other language"""
        with self.assertRaises(ValueError):
            list(OptcgClient().iter_catalog("pt"))

        mock_get.assert_not_called()


def _rift_card(index: int, **fields) -> dict:
    """A card of Riftcodex."""
    return {
        "id": f"rift-{index}",
        "name": f"Card {index}",
        "media": {"image_url": f"https://cmsassets.rgpub.io/{index}.png?accountingTag=RB"},
        "classification": {"type": "Unit"},
        "set": {"label": "Unleashed"},
        **fields,
    }


@patch("infrastructure.clients.riftcodex_client._PACE")
@patch("infrastructure.clients.riftcodex_client.requests.get")
class TestRiftcodexCatalog(TestCase):
    """RiftcodexClient.iter_catalog"""

    def test_it_pages_until_the_empty_page(self, mock_get, _pace):
        """100 a page, the most /cards takes; the page past the last is empty"""
        mock_get.side_effect = [
            _answer({"items": [_rift_card(1), _rift_card(2)], "pages": 2}),
            _answer({"items": [_rift_card(3)], "pages": 2}),
            _answer({"items": [], "pages": 2}),
        ]

        lots = list(RiftcodexClient().iter_catalog())

        self.assertEqual([len(lot) for lot in lots], [2, 1])
        self.assertEqual(
            [(call.args[0], call.kwargs["params"]) for call in mock_get.call_args_list],
            [("https://api.riftcodex.com/cards", {"size": 100, "page": page}) for page in (1, 2, 3)],
        )
        self.assertEqual(mock_get.call_args.kwargs["headers"]["User-Agent"], USER_AGENT)

    def test_the_card_is_the_one_the_search_makes(self, mock_get, _pace):
        """The thumbnail of the picture, the type of the classification, the label of the set"""
        item = _rift_card(1)
        mock_get.side_effect = [_answer({"items": [item]}), _answer({"items": []})]

        [card] = _flat(RiftcodexClient().iter_catalog())

        [searched] = riftcodex_client.to_cards(
            CardGame.RIFTBOUND, [item], riftcodex_client._translate  # pylint: disable=protected-access
        )
        self.assertEqual(card, searched)
        self.assertIn("w=300", card.image_url)

    def test_a_card_with_no_picture_stays_in(self, mock_get, _pace):
        """Empty address; the search drops it"""
        item = _rift_card(1, media={"image_url": None})
        mock_get.side_effect = [_answer({"items": [item]}), _answer({"items": []})]

        [card] = _flat(RiftcodexClient().iter_catalog())

        self.assertEqual(card.image_url, "")
        mock_get.side_effect = [_answer({"items": [item]})]
        self.assertEqual(RiftcodexClient().search("card"), [])

    def test_a_server_that_ignores_the_page_hits_the_ceiling(self, mock_get, _pace):
        """The same page forever: 50 pages and an error, with nothing recorded as complete"""
        mock_get.return_value = _answer({"items": [_rift_card(1)]})

        with self.assertRaisesRegex(ValueError, "after 50 pages"):
            list(RiftcodexClient().iter_catalog())

        self.assertEqual(mock_get.call_count, 50)

    def test_a_failed_page_raises(self, mock_get, _pace):
        """A 422 for a size above 100, a 500"""
        mock_get.return_value = _answer(status=422)

        with self.assertRaises(requests.HTTPError):
            list(RiftcodexClient().iter_catalog())

    def test_only_english_exists(self, mock_get, _pace):
        """Riftcodex has no other language"""
        with self.assertRaises(ValueError):
            list(RiftcodexClient().iter_catalog("pt"))

        mock_get.assert_not_called()


DIGIMON_CARD = {
    "name": "Agumon",
    "type": "Digimon",
    "id": "BT1-010",
    "set_name": ["BT-01: Booster New Evolution"],
}


@patch("infrastructure.clients.digimon_client._PACE")
@patch("infrastructure.clients.digimon_client.requests.get")
class TestDigimonCatalog(TestCase):
    """DigimonClient.iter_catalog"""

    def test_it_is_the_search_with_no_name_in_one_request(self, mock_get, _pace):
        """getAllCards has only the name and the number of a card; the search with only the
        series has every field"""
        mock_get.return_value = _answer([DIGIMON_CARD])

        [lot] = list(DigimonClient().iter_catalog())

        args, kwargs = mock_get.call_args
        self.assertEqual(args[0], "https://digimoncard.io/api-public/search")
        self.assertEqual(kwargs["params"], {"series": "Digimon Card Game"})
        self.assertEqual(kwargs["timeout"], 60)
        self.assertEqual(kwargs["headers"]["User-Agent"], USER_AGENT)
        [searched] = digimon_client.to_cards(
            CardGame.DIGIMON, [DIGIMON_CARD], digimon_client._translate  # pylint: disable=protected-access
        )
        self.assertEqual(lot, [searched])
        self.assertEqual(lot[0].set_name, "BT-01: Booster New Evolution")

    def test_an_answer_that_is_not_a_list_is_an_error(self, mock_get, _pace):
        """A 200 with an error object must not be stored as a complete, empty catalog"""
        mock_get.return_value = _answer({"error": "Invalid query parameters."})

        with self.assertRaises(ValueError):
            list(DigimonClient().iter_catalog())

    def test_a_failed_answer_raises(self, mock_get, _pace):
        """The block of an hour, a 500"""
        mock_get.return_value = _answer(status=429)

        with self.assertRaises(requests.HTTPError):
            list(DigimonClient().iter_catalog())

    def test_only_english_exists(self, mock_get, _pace):
        """digimoncard.io has no other language"""
        with self.assertRaises(ValueError):
            list(DigimonClient().iter_catalog("pt"))

        mock_get.assert_not_called()


class TestTcgdexCatalogByLanguage(TestCase):
    """TcgdexClient.iter_catalog: the same call as every client, English before Portuguese"""

    def test_english_fills_what_portuguese_reads(self):
        """The English run keeps its cards and the Portuguese list is completed from them"""
        client = TcgdexClient()

        def english(cards):
            cards["sv-1"] = {"id": "sv-1"}
            yield ["en page"]

        with patch.object(TcgdexClient, "iter_catalog_en", side_effect=english):
            with patch.object(TcgdexClient, "get_catalog_pt", return_value=["pt list"]) as pt:
                self.assertEqual(list(client.iter_catalog("en")), [["en page"]])
                self.assertEqual(list(client.iter_catalog("pt")), [["pt list"]])

        pt.assert_called_once_with({"sv-1": {"id": "sv-1"}})

    def test_portuguese_before_english_and_other_languages_are_errors(self):
        """Nothing to complete the Portuguese list from, and no such catalog"""
        with self.assertRaises(ValueError):
            list(TcgdexClient().iter_catalog("pt"))

        with self.assertRaises(ValueError):
            list(TcgdexClient().iter_catalog("fr"))

    def test_a_new_english_run_forgets_the_last_one(self):
        """A client kept between runs does not complete Portuguese from old cards"""
        client = TcgdexClient()

        def english(cards):
            cards[f"new-{len(cards)}"] = {}
            yield []

        with patch.object(TcgdexClient, "iter_catalog_en", side_effect=english):
            list(client.iter_catalog("en"))
            list(client.iter_catalog("en"))

        with patch.object(TcgdexClient, "get_catalog_pt", return_value=[]) as pt:
            list(client.iter_catalog("pt"))

        pt.assert_called_once_with({"new-0": {}})
