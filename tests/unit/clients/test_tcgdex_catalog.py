"""
@module: test_tcgdex_catalog

The whole catalog of Pokémon from TCGdex (BP-61): English by GraphQL pages,
Portuguese by one REST list completed from the English cards.
"""

from datetime import date
from unittest import TestCase
from unittest.mock import patch

import requests

from application.domain.enums.card_game import CardGame
from infrastructure.clients import tcgdex_client
from infrastructure.clients.tcgdex_client import CATALOG_PAGE, MAX_CATALOG_PAGES, TcgdexClient

from tests.unit.clients import test_card_clients as samples

_response = samples._response  # pylint: disable=protected-access
SEND = "infrastructure.clients.tcgdex_client._SESSION"


def _en(index: int, **fields) -> dict:
    """An English card as the GraphQL answers it."""
    return {
        "id": f"sv01-{index}",
        "name": f"Sprigatito {index}",
        "image": f"https://assets.tcgdex.net/en/sv/sv01/{index}",
        "category": "Pokemon",
        "set": {"id": "sv01", "name": "Scarlet & Violet"},
        **fields,
    }


SERIE = {"id": "tcgp", "sets": [{"id": "A1"}, {"id": "B2a"}]}
# The day each edition of the tests came out: `sv01` has one, the others have none.
DAYS = {"sv01": date(2023, 3, 31), "B2a": None}


class TestIterCatalogEn(TestCase):
    """TcgdexClient.iter_catalog_en"""

    def setUp(self):
        # The editions of Pocket are asked of the REST once, before the first page.
        patcher = patch(f"{SEND}.get", return_value=_response(200, SERIE))
        self.series = patcher.start()
        self.addCleanup(patcher.stop)
        # The dates of the editions are asked of the GraphQL too: their own tests below.
        dates = patch.object(TcgdexClient, "_release_dates", return_value=DAYS)
        dates.start()
        self.addCleanup(dates.stop)

    @patch(f"{SEND}.post")
    def test_it_pages_until_the_empty_page(self, mock_post):
        """A short page is not the end: the next one is asked for, and the empty
        one stops it"""
        full = [_en(index) for index in range(CATALOG_PAGE)]
        mock_post.side_effect = [
            _response(200, {"data": {"cards": full}}),
            _response(200, {"data": {"cards": [_en(CATALOG_PAGE)]}}),
            _response(200, {"data": {"cards": []}}),
        ]
        english = {}

        pages = list(TcgdexClient().iter_catalog_en(english))

        self.assertEqual([len(page) for page in pages], [CATALOG_PAGE, 1])
        self.assertEqual(
            [call.kwargs["json"]["variables"] for call in mock_post.call_args_list],
            [{"page": number, "size": CATALOG_PAGE} for number in (1, 2, 3)],
        )
        self.assertEqual(len(english), CATALOG_PAGE + 1)

    @patch(f"{SEND}.post")
    def test_a_server_that_cuts_the_page_size_still_gives_everything(self, mock_post):
        """TCGdex answering 5000 to a page of 10000: all 12000 cards come, in 3
        pages and the empty one"""
        everything = [_en(index) for index in range(12000)]

        def graphql(unused_url, json=None, **_):  # pylint: disable=redefined-outer-name
            page = json["variables"]["page"]
            return _response(200, {"data": {"cards": everything[(page - 1) * 5000 : page * 5000]}})

        mock_post.side_effect = graphql
        english = {}

        pages = list(TcgdexClient().iter_catalog_en(english))

        self.assertEqual(sum(len(page) for page in pages), 12000)
        self.assertEqual(len(english), 12000)
        self.assertEqual(mock_post.call_count, 4)

    @patch(f"{SEND}.post")
    def test_a_server_that_ignores_the_page_hits_the_ceiling(self, mock_post):
        """The same cards forever: ValueError after MAX_CATALOG_PAGES requests, not
        a loop with the lock held"""
        mock_post.return_value = _response(200, {"data": {"cards": [_en(1)]}})

        with self.assertRaises(ValueError):
            list(TcgdexClient().iter_catalog_en({}))

        self.assertEqual(mock_post.call_count, MAX_CATALOG_PAGES)

    @patch(f"{SEND}.post")
    def test_it_asks_for_the_fields_of_a_card_in_id_order_with_a_long_timeout(self, mock_post):
        """One GraphQL query holds what a stored card needs; the answer of a page is
        megabytes, so the timeout is longer than a search's"""
        mock_post.return_value = _response(200, {"data": {"cards": []}})

        list(TcgdexClient().iter_catalog_en({}))

        query = mock_post.call_args.kwargs["json"]["query"]
        self.assertIn('filters: { name: "" }', query)
        self.assertIn("id name image category regulationMark set { id name }", query)
        self.assertIn('sort: { field: "id", order: "ASC" }', query)
        self.assertTrue(query.rstrip().endswith("}"))
        self.assertEqual(mock_post.call_args.kwargs["timeout"], 60)
        self.assertEqual(mock_post.call_args.args[0], "https://api.tcgdex.net/v2/graphql")

    @patch(f"{SEND}.post")
    def test_it_translates_like_the_search_and_keeps_the_card_with_no_picture(self, mock_post):
        """/low.webp, no Pocket card (by its picture, or by its edition when it has
        none), and the card with no picture kept with an empty address; every card
        is in `english`, the ones of Pocket marked, which completes the Portuguese ones"""
        pocket = _en(2, id="A1-94", image="https://assets.tcgdex.net/en/tcgp/A1/094")
        pocket_blank = _en(4, id="B2a-1", image=None, set={"id": "B2a", "name": "Pocket"})
        no_image = _en(3, image=None)
        mock_post.side_effect = [
            _response(200, {"data": {"cards": [_en(1), pocket, no_image, pocket_blank]}}),
            _response(200, {"data": {"cards": []}}),
        ]
        english = {}

        (page,) = list(TcgdexClient().iter_catalog_en(english))

        self.assertEqual(
            [(card.game, card.lang, card.api_id, card.image_url) for card in page],
            [
                (CardGame.POKEMON, "en", "sv01-1",
                 "https://assets.tcgdex.net/en/sv/sv01/1/low.webp"),
                (CardGame.POKEMON, "en", "sv01-3", ""),
            ],
        )
        self.assertEqual(set(english), {"sv01-1", "A1-94", "sv01-3", "B2a-1"})
        self.assertEqual(
            {card_id for card_id, card in english.items() if card.get("pocket")},
            {"A1-94", "B2a-1"},
        )

    @patch(f"{SEND}.post")
    def test_the_editions_of_pocket_are_asked_once_from_the_serie(self, mock_post):
        """One request before the pages, to the serie of Pocket; no such serie (404)
        leaves only the picture to tell Pocket by"""
        mock_post.return_value = _response(200, {"data": {"cards": []}})

        list(TcgdexClient().iter_catalog_en({}))

        self.series.assert_called_once()
        self.assertEqual(self.series.call_args.args[0], "https://api.tcgdex.net/v2/en/series/tcgp")

        self.series.return_value = _response(404)
        mock_post.side_effect = [
            _response(
                200, {"data": {"cards": [_en(1, set={"id": "B2a", "name": "x"}, image=None)]}}
            ),
            _response(200, {"data": {"cards": []}}),
        ]

        with self.assertLogs("infrastructure.clients.tcgdex_client", "WARNING") as logs:
            (page,) = list(TcgdexClient().iter_catalog_en({}))

        self.assertEqual([card.api_id for card in page], ["sv01-1"])
        self.assertIn("en/series/tcgp", logs.output[0])
        self.assertIn("Pocket cards with no picture will enter", logs.output[0])

    @patch(f"{SEND}.post")
    def test_a_serie_that_is_there_says_nothing(self, mock_post):
        """The warning is for the missing serie only"""
        mock_post.return_value = _response(200, {"data": {"cards": []}})

        with self.assertNoLogs("infrastructure.clients.tcgdex_client", "WARNING"):
            list(TcgdexClient().iter_catalog_en({}))

    @patch(f"{SEND}.post")
    def test_every_card_carries_the_day_of_its_edition(self, mock_post):
        """On the Card and on the raw card kept for the Portuguese list; an edition the
        table does not know leaves None"""
        mock_post.side_effect = [
            _response(
                200,
                {"data": {"cards": [_en(1), _en(2, set={"id": "zzz", "name": "x"})]}},
            ),
            _response(200, {"data": {"cards": []}}),
        ]
        english = {}

        (page,) = list(TcgdexClient().iter_catalog_en(english))

        self.assertEqual([(c.api_id, c.released_on) for c in page],
                         [("sv01-1", date(2023, 3, 31)), ("sv01-2", None)])
        self.assertEqual(english["sv01-1"]["released_on"], date(2023, 3, 31))
        self.assertIsNone(english["sv01-2"]["released_on"])

    @patch(f"{SEND}.post")
    def test_the_regulation_mark_comes_with_the_card_and_none_when_it_has_none(self, mock_post):
        """From the same query: the letter, and None for a card with no mark or an empty one"""
        mock_post.side_effect = [
            _response(
                200,
                {
                    "data": {
                        "cards": [
                            _en(1, regulationMark="H"),
                            _en(2),
                            _en(3, regulationMark=""),
                            _en(4, regulationMark=None),
                        ]
                    }
                },
            ),
            _response(200, {"data": {"cards": []}}),
        ]

        (page,) = list(TcgdexClient().iter_catalog_en({}))

        self.assertEqual([c.regulation_mark for c in page], ["H", None, None, None])

    @patch(f"{SEND}.post")
    def test_a_mark_that_is_not_one_letter_is_none_and_the_card_stays(self, mock_post):
        """"None", "ABCDEFG", a sharp s: no mark, and no card lost; a lower case letter is
        the capital"""
        junk = ["None", "ABCDEFG", "ß", "★", "12", "g"]
        mock_post.side_effect = [
            _response(
                200,
                {"data": {"cards": [_en(i, regulationMark=mark) for i, mark in enumerate(junk)]}},
            ),
            _response(200, {"data": {"cards": []}}),
        ]
        english = {}

        (page,) = list(TcgdexClient().iter_catalog_en(english))

        self.assertEqual(len(page), 6)
        self.assertEqual([c.regulation_mark for c in page], [None, None, None, None, None, "G"])

        self.assertEqual(mock_post.call_count, 2)  # the editions are patched: pages only

    @patch(f"{SEND}.post")
    def test_a_graphql_error_stops_it(self, mock_post):
        """`data: null` is a ValueError, and nothing after it is requested"""
        mock_post.return_value = _response(200, {"data": None})

        with self.assertRaises(ValueError):
            list(TcgdexClient().iter_catalog_en({}))

        self.assertEqual(mock_post.call_count, 1)

    @patch(f"{SEND}.post")
    def test_it_is_lazy(self, mock_post):
        """No request is made until the first page is asked for"""
        iterator = TcgdexClient().iter_catalog_en({})

        mock_post.assert_not_called()
        self.assertIsNotNone(iterator)

    def test_the_pace_is_the_one_of_the_client(self):
        """Every request goes through `_send`, so it is spaced like a search"""
        with patch.object(tcgdex_client, "_PACE") as pace, patch(f"{SEND}.post") as mock_post:
            mock_post.return_value = _response(200, {"data": {"cards": []}})

            list(TcgdexClient().iter_catalog_en({}))

        # The serie of Pocket and the first page.
        self.assertEqual(pace.wait.call_count, 2)


class TestReleaseDates(TestCase):
    """The editions of TCGdex with the day each came out, in one request"""

    def setUp(self):
        patcher = patch(f"{SEND}.get", return_value=_response(200, {"id": "tcgp", "sets": []}))
        patcher.start()
        self.addCleanup(patcher.stop)

    @patch(f"{SEND}.post")
    def test_the_editions_are_asked_once_before_the_first_page(self, mock_post):
        """One request for the 220 editions, the first of the run after the Pocket serie"""
        mock_post.side_effect = [
            _response(200, {"data": {"sets": [{"id": "base1", "releaseDate": "1999-01-09"}]}}),
            _response(200, {"data": {"cards": []}}),
        ]

        list(TcgdexClient().iter_catalog_en({}))

        queries = [call.kwargs["json"]["query"] for call in mock_post.call_args_list]
        self.assertEqual(queries[0], "{ sets { id releaseDate } }")
        self.assertIn("cards(", queries[1])
        self.assertEqual(mock_post.call_args_list[0].kwargs["timeout"], 60)
        self.assertEqual(len(queries), 2)

    @patch(f"{SEND}.post")
    def test_the_days_by_id_and_none_for_an_edition_with_no_date_or_a_odd_one(self, mock_post):
        """2014xy 2014-05-23, sv08 2024-11-08; null, missing and rubbish are None"""
        mock_post.return_value = _response(
            200,
            {
                "data": {
                    "sets": [
                        {"id": "2014xy", "releaseDate": "2014-05-23"},
                        {"id": "sv08", "releaseDate": "2024-11-08"},
                        {"id": "none", "releaseDate": None},
                        {"id": "missing"},
                        {"id": "odd", "releaseDate": "soon"},
                    ]
                }
            },
        )

        self.assertEqual(
            TcgdexClient()._release_dates(),  # pylint: disable=protected-access
            {
                "2014xy": date(2014, 5, 23),
                "sv08": date(2024, 11, 8),
                "none": None,
                "missing": None,
                "odd": None,
            },
        )

    @patch(f"{SEND}.post")
    def test_no_editions_a_graphql_error_and_a_failing_api_all_stop_the_run(self, mock_post):
        """The dates are what the import picks the print by: a run without them is no run"""
        for response, error in (
            (_response(200, {"data": {"sets": []}}), ValueError),
            (_response(200, {"data": None}), ValueError),
            (_response(404), requests.RequestException),
            (_response(500), requests.RequestException),
        ):
            with self.subTest(response=response.status_code):
                mock_post.return_value = response

                with self.assertRaises(error):
                    list(TcgdexClient().iter_catalog_en({}))

        self.assertEqual(mock_post.call_args.kwargs["json"]["query"], "{ sets { id releaseDate } }")


class TestGetCatalogPt(TestCase):
    """TcgdexClient.get_catalog_pt"""

    @patch(f"{SEND}.get")
    def test_one_request_completed_from_the_english_cards(self, mock_get):
        """Name and picture from the list; type, set and English name from the
        English card of the id; the English picture where Portuguese has none"""
        mock_get.return_value = _response(
            200,
            [
                {"id": "sv01-1", "localId": "1", "name": "Sprigatito PT",
                 "image": "https://assets.tcgdex.net/pt/sv/sv01/1"},
                {"id": "sv01-2", "localId": "2", "name": "Floragato PT"},
            ],
        )
        english = {"sv01-1": _en(1), "sv01-2": _en(2, name="Floragato")}

        cards = TcgdexClient().get_catalog_pt(english)

        self.assertEqual(
            [
                (c.lang, c.api_id, c.name, c.name_en, c.type, c.set_name, c.image_url)
                for c in cards
            ],
            [
                ("pt", "sv01-1", "Sprigatito PT", "Sprigatito 1", "Pokemon", "Scarlet & Violet",
                 "https://assets.tcgdex.net/pt/sv/sv01/1/low.webp"),
                ("pt", "sv01-2", "Floragato PT", "Floragato", "Pokemon", "Scarlet & Violet",
                 "https://assets.tcgdex.net/en/sv/sv01/2/low.webp"),
            ],
        )
        self.assertEqual(mock_get.call_count, 1)
        self.assertEqual(mock_get.call_args.args[0], "https://api.tcgdex.net/v2/pt/cards")
        self.assertEqual(mock_get.call_args.kwargs["timeout"], 60)

    @patch(f"{SEND}.get")
    def test_it_leaves_pocket_out_and_keeps_the_card_with_no_picture_at_all(self, mock_get):
        """A Pocket picture, or a Pocket twin, is out; a card with a picture in neither
        language stays, with an empty address and the type and set of its twin"""
        mock_get.return_value = _response(
            200,
            [
                {"id": "A1-94", "name": "Pocket", "image": "https://assets.tcgdex.net/pt/tcgp/A"},
                {"id": "B2a-1", "name": "Pocket sem imagem"},
                {"id": "none-1", "name": "Sem imagem"},
            ],
        )
        english = {
            "none-1": _en(1, image=None),
            "B2a-1": {**_en(2, image=None), "pocket": True},
        }

        (card,) = TcgdexClient().get_catalog_pt(english)

        self.assertEqual(
            (card.api_id, card.name, card.image_url, card.type, card.set_name),
            ("none-1", "Sem imagem", "", "Pokemon", "Scarlet & Violet"),
        )

    @patch(f"{SEND}.get")
    def test_the_portuguese_card_takes_the_clean_mark_of_its_twin(self, mock_get):
        """A twin with "None" gives none; one with "h" gives H"""
        mock_get.return_value = _response(
            200,
            [
                {"id": "sv01-1", "name": "Um", "image": "https://assets.tcgdex.net/pt/x/1"},
                {"id": "sv01-2", "name": "Dois", "image": "https://assets.tcgdex.net/pt/x/2"},
            ],
        )
        english = {
            "sv01-1": {**_en(1), "regulationMark": "None"},
            "sv01-2": {**_en(2), "regulationMark": "h"},
        }

        cards = TcgdexClient().get_catalog_pt(english)

        self.assertEqual([c.regulation_mark for c in cards], [None, "H"])

    @patch(f"{SEND}.get")
    def test_the_regulation_mark_comes_from_the_english_twin(self, mock_get):
        """A Portuguese card plays with the mark of its English card; with no twin, none"""
        mock_get.return_value = _response(
            200,
            [
                {"id": "sv01-1", "name": "Um", "image": "https://assets.tcgdex.net/pt/x/1"},
                {"id": "sv01-2", "name": "Dois", "image": "https://assets.tcgdex.net/pt/x/2"},
                {"id": "x-9", "name": "Tres", "image": "https://assets.tcgdex.net/pt/x/9"},
            ],
        )
        english = {"sv01-1": {**_en(1), "regulationMark": "G"}, "sv01-2": _en(2)}

        cards = TcgdexClient().get_catalog_pt(english)

        self.assertEqual([c.regulation_mark for c in cards], ["G", None, None])

    @patch(f"{SEND}.get")
    def test_the_day_comes_from_the_english_twin(self, mock_get):
        """A Portuguese card is of the edition of its English card; with no twin, none"""
        mock_get.return_value = _response(
            200,
            [
                {"id": "sv01-1", "name": "Um", "image": "https://assets.tcgdex.net/pt/x/1"},
                {"id": "x-9", "name": "Dois", "image": "https://assets.tcgdex.net/pt/x/9"},
            ],
        )
        english = {"sv01-1": {**_en(1), "released_on": date(2023, 3, 31)}}

        cards = TcgdexClient().get_catalog_pt(english)

        self.assertEqual(
            [(c.api_id, c.released_on) for c in cards],
            [("sv01-1", date(2023, 3, 31)), ("x-9", None)],
        )

    @patch(f"{SEND}.get")
    def test_a_card_with_no_english_twin_is_kept_with_what_the_list_has(self, mock_get):
        """No type and no set, as in the search, and no English name"""
        mock_get.return_value = _response(
            200, [{"id": "x-1", "name": "Sozinho", "image": "https://assets.tcgdex.net/pt/x/1"}]
        )

        (card,) = TcgdexClient().get_catalog_pt({})

        self.assertEqual((card.type, card.set_name, card.name_en), ("", "", None))

    @patch(f"{SEND}.get")
    def test_no_list_is_an_error(self, mock_get):
        """A 404 would otherwise be a synchronization of zero cards"""
        mock_get.return_value = _response(404)

        with self.assertRaisesRegex(ValueError, "no Portuguese catalog"):
            TcgdexClient().get_catalog_pt({})

    @patch(f"{SEND}.get")
    def test_a_failing_api_reaches_the_caller(self, mock_get):
        """A 500 is a RequestException"""
        mock_get.return_value = _response(500)

        with self.assertRaises(requests.RequestException):
            TcgdexClient().get_catalog_pt({})
