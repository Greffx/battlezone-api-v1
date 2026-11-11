"""
@module: test_card_legality_clients

The calls that read what a card API says about the legality of a card, for the
format check of a decklist.
"""

from unittest import TestCase
from unittest.mock import MagicMock, patch

import requests

from application.domain.models.card_legality import MagicCard, PokemonPrinting, YugiohCard
from infrastructure.clients.card_image_client import USER_AGENT
from infrastructure.clients.card_results import chunks
from infrastructure.clients.scryfall_client import ScryfallClient
from infrastructure.clients.tcgdex_client import TcgdexClient
from infrastructure.clients.ygoprodeck_client import YgoprodeckClient

SESSION = "infrastructure.clients.tcgdex_client._SESSION"
SCRYFALL_POST = "infrastructure.clients.scryfall_client.requests.post"
YGO_GET = "infrastructure.clients.ygoprodeck_client.requests.get"

LIGHTNING_BOLT = "7673784e-db4b-43a1-8d55-1bb9fc1e284f"
OKO = "3462a3d0-5552-49fa-9eb7-100960c55891"


def _response(status_code: int, payload=None) -> MagicMock:
    """A fake requests response."""
    response = MagicMock()
    response.status_code = status_code
    response.json.return_value = payload
    # The body is read through `capped`: no declared length, and nothing left to read.
    response.headers = {}
    response.iter_content.return_value = []

    if status_code >= 400:
        response.raise_for_status.side_effect = requests.HTTPError(str(status_code))

    return response


class TestChunks(TestCase):
    """chunks cuts a list in order"""

    def test_cuts_in_pieces_of_at_most_the_size(self):
        """Seven by three is 3, 3, 1; none is none"""
        self.assertEqual(chunks(list(range(7)), 3), [[0, 1, 2], [3, 4, 5], [6]])
        self.assertEqual(chunks([], 3), [])
        self.assertEqual(chunks([1, 2], 2), [[1, 2]])


class TestTcgdexLegality(TestCase):
    """TCGdex: the printings and the names legal in a format"""

    @patch(SESSION)
    def test_get_printings_asks_one_request_and_reads_the_facts(self, session):
        """One aliased card per id; mark, type, energy type and legal flags are kept;
        an id TCGdex has no card of (null) is left out"""
        session.post.return_value = _response(
            200,
            {
                "data": {
                    "c0": {
                        "id": "svp-101",
                        "name": "Pikachu",
                        "category": "Pokemon",
                        "regulationMark": "G",
                        "energyType": None,
                        "legal": {"standard": False, "expanded": True},
                    },
                    "c1": None,
                    "c2": {
                        "id": "mee-002",
                        "name": "Fire Energy",
                        "category": "Energy",
                        "regulationMark": None,
                        "energyType": "Normal",
                        "legal": {"standard": True, "expanded": True},
                    },
                }
            },
        )

        found = TcgdexClient().get_printings(["svp-101", "nope-1", "mee-002"])

        self.assertEqual(
            found,
            {
                "svp-101": PokemonPrinting(
                    api_id="svp-101",
                    name="Pikachu",
                    category="Pokemon",
                    mark="G",
                    legal={"standard": False, "expanded": True},
                ),
                "mee-002": PokemonPrinting(
                    api_id="mee-002",
                    name="Fire Energy",
                    category="Energy",
                    energy_type="Normal",
                    legal={"standard": True, "expanded": True},
                ),
            },
        )
        session.post.assert_called_once()
        query = session.post.call_args.kwargs["json"]["query"]
        self.assertIn('c0: card(id: "svp-101")', query)
        self.assertIn('c2: card(id: "mee-002")', query)
        for field in ("regulationMark", "energyType", "category", "legal { standard expanded }"):
            self.assertIn(field, query)
        self.assertEqual(session.post.call_args.kwargs["headers"]["User-Agent"], USER_AGENT)

    @patch(SESSION)
    def test_get_printings_splits_a_long_list_in_requests(self, session):
        """Fifty-one ids go in two requests, fifty and one; fifty go in one"""
        session.post.return_value = _response(200, {"data": {}})

        TcgdexClient().get_printings([f"x-{n}" for n in range(51)])

        queries = [call.kwargs["json"]["query"] for call in session.post.call_args_list]
        sizes = [query.count(": card(id:") for query in queries]
        self.assertEqual(sizes, [50, 1])

        session.post.reset_mock()
        TcgdexClient().get_printings([f"x-{n}" for n in range(50)])

        self.assertEqual(session.post.call_count, 1)

    @patch(SESSION)
    def test_get_printings_without_ids_asks_nothing(self, session):
        """An empty list is no request"""
        self.assertEqual(TcgdexClient().get_printings([]), {})
        session.post.assert_not_called()

    @patch(SESSION)
    def test_get_printings_when_the_api_fails(self, session):
        """A failed request raises, for the service to answer 502"""
        session.post.return_value = _response(500)

        with self.assertRaises(requests.HTTPError):
            TcgdexClient().get_printings(["svp-101"])

    @patch(SESSION)
    def test_get_legal_names_keeps_the_names_with_a_legal_printing(self, session):
        """Whole names only (the API matches names that contain the term), and
        the flag of the asked format"""
        session.post.return_value = _response(
            200,
            {
                "data": {
                    "n0": [
                        {"name": "Ultra Ball", "legal": {"standard": False, "expanded": True}},
                        {"name": "Ultra Ball", "legal": {"standard": True, "expanded": True}},
                    ],
                    "n1": [
                        {"name": "Boss's Orders", "legal": {"standard": False, "expanded": True}},
                        {"name": "The Boss's Way", "legal": {"standard": True, "expanded": True}},
                    ],
                    "n2": None,
                }
            },
        )

        legal = TcgdexClient().get_legal_names(["Ultra Ball", "Boss's Orders", "Zzz"], "standard")

        self.assertEqual(legal, {"ultra ball"})
        query = session.post.call_args.kwargs["json"]["query"]
        self.assertIn('n0: cards(filters: { name: "Ultra Ball" })', query)

        expanded = TcgdexClient().get_legal_names(["Ultra Ball", "Boss's Orders"], "expanded")
        self.assertEqual(expanded, {"ultra ball", "boss's orders"})

    @patch(SESSION)
    def test_get_legal_names_escapes_the_name_in_the_query(self, session):
        """A quote or a backslash in a name cannot break out of the string"""
        session.post.return_value = _response(200, {"data": {"n0": []}})

        TcgdexClient().get_legal_names(['A "B" \\ C'], "standard")

        query = session.post.call_args.kwargs["json"]["query"]
        self.assertIn(r'name: "A \"B\" \\ C"', query)

    @patch(SESSION)
    def test_get_legal_names_splits_a_long_list_in_requests(self, session):
        """More names than the batch go in more requests"""
        session.post.return_value = _response(200, {"data": {}})

        TcgdexClient().get_legal_names([f"Card {n}" for n in range(51)], "standard")

        queries = [call.kwargs["json"]["query"] for call in session.post.call_args_list]
        sizes = [query.count(": cards(filters") for query in queries]
        self.assertEqual(sizes, [50, 1])
        self.assertTrue(all("legal { standard expanded }" in query for query in queries))

        session.post.reset_mock()
        TcgdexClient().get_legal_names([f"Card {n}" for n in range(50)], "standard")

        self.assertEqual(session.post.call_count, 1)


class TestScryfallLegality(TestCase):
    """Scryfall: the legalities of printings by id, 75 at a time"""

    @patch(SCRYFALL_POST)
    def test_get_legalities_reads_name_and_statuses_by_id(self, post):
        """The English name and the status of each format, keyed by the id asked"""
        post.return_value = _response(
            200,
            {
                "data": [
                    {
                        "id": OKO,
                        "name": "Oko, Thief of Crowns",
                        "printed_name": "Oko, Ladrao de Coroas",
                        "legalities": {"modern": "banned"},
                    },
                    {
                        "id": LIGHTNING_BOLT,
                        "name": "Lightning Bolt",
                        "legalities": {"modern": "legal"},
                    },
                ],
                "not_found": [],
            },
        )

        found = ScryfallClient().get_legalities([OKO, LIGHTNING_BOLT])

        self.assertEqual(
            found,
            {
                OKO: MagicCard(
                    api_id=OKO, name="Oko, Thief of Crowns", legalities={"modern": "banned"}
                ),
                LIGHTNING_BOLT: MagicCard(
                    api_id=LIGHTNING_BOLT, name="Lightning Bolt", legalities={"modern": "legal"}
                ),
            },
        )
        self.assertEqual(
            post.call_args.kwargs["json"],
            {"identifiers": [{"id": OKO}, {"id": LIGHTNING_BOLT}]},
        )
        self.assertEqual(post.call_args.kwargs["headers"]["User-Agent"], USER_AGENT)
        self.assertTrue(post.call_args.args[0].endswith("/cards/collection"))

    @patch(SCRYFALL_POST)
    def test_an_id_that_is_not_a_uuid_is_not_sent(self, post):
        """Scryfall refuses the whole request on it with 400, so it is left out
        and the card reads as unknown; a list of only such ids asks nothing"""
        post.return_value = _response(200, {"data": []})

        not_ids = ["89631139", "11111111-2222-4444-4444-555555555555", f"x{OKO}", f"{OKO}x"]

        self.assertEqual(ScryfallClient().get_legalities(not_ids), {})
        post.assert_not_called()

        ScryfallClient().get_legalities(["89631139", OKO])

        self.assertEqual(post.call_args.kwargs["json"], {"identifiers": [{"id": OKO}]})

    @patch(SCRYFALL_POST)
    def test_more_than_seventy_five_ids_go_in_more_requests(self, post):
        """The limit of /cards/collection is 75 identifiers"""
        post.return_value = _response(200, {"data": []})
        ids = [f"00000000-0000-4000-8000-{n:012d}" for n in range(76)]

        ScryfallClient().get_legalities(ids)

        self.assertEqual(
            [len(call.kwargs["json"]["identifiers"]) for call in post.call_args_list], [75, 1]
        )

    @patch(SCRYFALL_POST)
    def test_every_request_keeps_the_pace(self, post):
        """Each batch waits for the pace of Scryfall"""
        post.return_value = _response(200, {"data": []})
        ids = [f"00000000-0000-4000-8000-{n:012d}" for n in range(76)]

        with patch("infrastructure.clients.scryfall_client._PACE") as pace:
            ScryfallClient().get_legalities(ids)

        self.assertEqual(pace.wait.call_count, 2)

    @patch(SCRYFALL_POST)
    def test_when_the_api_fails(self, post):
        """A failed request raises"""
        post.return_value = _response(503)

        with self.assertRaises(requests.HTTPError):
            ScryfallClient().get_legalities([OKO])


class TestYgoprodeckBanlist(TestCase):
    """YGOPRODeck: the TCG banlist status of cards by id"""

    @patch(YGO_GET)
    def test_get_banlist_reads_the_status_and_the_artwork_ids(self, get):
        """A card with no banlist_info is unrestricted; an alternate artwork id
        answers the same card"""
        get.return_value = _response(
            200,
            {
                "data": [
                    {
                        "id": 55144522,
                        "name": "Pot of Greed",
                        "banlist_info": {"ban_tcg": "Forbidden"},
                        "card_images": [{"id": 55144522}, {"id": 55144523}],
                    },
                    {"id": 89631139, "name": "Blue-Eyes White Dragon", "card_images": []},
                ]
            },
        )

        found = YgoprodeckClient().get_banlist(["55144523", "89631139"])

        pot = YugiohCard(api_id="55144522", name="Pot of Greed", ban_tcg="Forbidden")
        self.assertEqual(
            found,
            {
                "55144522": pot,
                "55144523": pot,
                "89631139": YugiohCard(api_id="89631139", name="Blue-Eyes White Dragon"),
            },
        )
        self.assertEqual(get.call_args.kwargs["params"], {"id": "55144523,89631139"})
        self.assertEqual(get.call_args.kwargs["headers"]["User-Agent"], USER_AGENT)

    @patch(YGO_GET)
    def test_none_of_the_ids_is_a_card(self, get):
        """400 is an answer: nothing found, not an outage"""
        get.return_value = _response(400)

        self.assertEqual(YgoprodeckClient().get_banlist(["1"]), {})

    @patch(YGO_GET)
    def test_a_long_list_goes_in_more_requests(self, get):
        """The ids of the address are 50 at most"""
        get.return_value = _response(200, {"data": []})

        YgoprodeckClient().get_banlist([str(n) for n in range(51)])

        sizes = [len(call.kwargs["params"]["id"].split(",")) for call in get.call_args_list]
        self.assertEqual(sizes, [50, 1])

        get.reset_mock()
        YgoprodeckClient().get_banlist([str(n) for n in range(50)])

        self.assertEqual(get.call_count, 1)

    @patch(YGO_GET)
    def test_when_the_api_fails(self, get):
        """A 500 raises, for the service to answer 502"""
        get.return_value = _response(500)

        with self.assertRaises(requests.HTTPError):
            YgoprodeckClient().get_banlist(["1"])


class TestTcgdexNoData(TestCase):
    """B8: a GraphQL error answers 200 with data null; that is a failure, not a bug"""

    @patch(SESSION)
    def test_a_null_data_is_a_value_error_for_every_call(self, session):
        """The three calls raise ValueError, which the service answers as a 502"""
        session.post.return_value = _response(200, {"data": None, "errors": [{"message": "x"}]})

        for call in (
            lambda: TcgdexClient().get_printings(["svp-101"]),
            lambda: TcgdexClient().get_legal_names(["Ultra Ball"], "standard"),
            lambda: TcgdexClient().search("pikachu"),
        ):
            with self.subTest(call=call), self.assertRaises(ValueError):
                call()

    @patch(SESSION)
    def test_a_data_that_is_not_an_object_is_one_too(self, session):
        """A list or a text where the object should be"""
        for data in ([], "x", 3):
            with self.subTest(data=data):
                session.post.return_value = _response(200, {"data": data})

                with self.assertRaises(ValueError):
                    TcgdexClient().get_printings(["svp-101"])
