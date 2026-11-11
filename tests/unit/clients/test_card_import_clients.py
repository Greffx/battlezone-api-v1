"""
@module: test_card_import_clients

The calls the import of BP-58 changed: One Piece by card code, and Lorcana by
"Name - Version" as an export writes it.
"""

from unittest import TestCase
from unittest.mock import MagicMock, patch

import requests

from application.domain.enums.card_game import CardGame
from infrastructure.clients.card_image_client import USER_AGENT
from infrastructure.clients.lorcast_client import LorcastClient
from infrastructure.clients.optcg_client import OptcgClient

OPTCG_GET = "infrastructure.clients.optcg_client.requests.get"
LORCAST_GET = "infrastructure.clients.lorcast_client.requests.get"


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


class TestOptcgCardByCode(TestCase):
    """optcgapi.com: one printing by its card code"""

    @staticmethod
    def _item(image_id: str, name: str = "Nami", card_type: str = "Character") -> dict:
        """A card of the API."""
        return {
            "card_image_id": image_id,
            "card_name": name,
            "card_image": f"https://optcgapi.com/media/static/Card_Images/{image_id}.jpg",
            "card_type": card_type,
            "set_name": "Romance Dawn",
        }

    @patch(OPTCG_GET)
    def test_the_printing_whose_image_id_is_the_code(self, get):
        """The parallel comes first in the answer and is not the one asked"""
        get.return_value = _response(
            200, [self._item("OP01-016_p1", "Nami (Parallel)"), self._item("OP01-016")]
        )

        card = OptcgClient().get_card("OP01-016")

        self.assertEqual(
            (card.game, card.api_id, card.name), (CardGame.ONE_PIECE, "OP01-016", "Nami")
        )
        self.assertEqual(get.call_args.args[0], "https://optcgapi.com/api/sets/card/OP01-016/")
        self.assertEqual(get.call_args.kwargs["headers"]["User-Agent"], USER_AGENT)

    @patch(OPTCG_GET)
    def test_the_code_is_quoted_in_the_path(self, get):
        """A slash or a dot in the code cannot become another path"""
        get.return_value = _response(404)

        OptcgClient().get_card("OP01/../x")

        self.assertEqual(
            get.call_args_list[0].args[0], "https://optcgapi.com/api/sets/card/OP01%2F..%2Fx/"
        )

    @patch(OPTCG_GET)
    def test_every_call_by_code_keeps_the_pace(self, get):
        """get_card waits for the pace before each list it asks"""
        get.return_value = _response(404)

        with patch("infrastructure.clients.optcg_client._PACE") as pace:
            OptcgClient().get_card("OP99-999")

        self.assertEqual(pace.wait.call_count, 3)

    @patch(OPTCG_GET)
    def test_the_leader_keeps_its_type(self, get):
        """card_type Leader is what the import sets apart"""
        get.return_value = _response(200, [self._item("OP01-001", "Roronoa Zoro", "Leader")])

        self.assertEqual(OptcgClient().get_card("OP01-001").type, "Leader")

    @patch(OPTCG_GET)
    def test_a_starter_deck_card_is_found_in_the_next_list(self, get):
        """sets answers 404, decks has it"""
        get.side_effect = [
            _response(404),
            _response(200, [self._item("ST01-001", "Luffy", "Leader")]),
        ]

        card = OptcgClient().get_card("ST01-001")

        self.assertEqual(card.api_id, "ST01-001")
        self.assertEqual(
            [call.args[0] for call in get.call_args_list],
            [
                "https://optcgapi.com/api/sets/card/ST01-001/",
                "https://optcgapi.com/api/decks/card/ST01-001/",
            ],
        )

    @patch(OPTCG_GET)
    def test_a_promo_with_only_other_printings_takes_the_first(self, get):
        """P-001 has no plain printing: it is P-001_pr12"""
        get.side_effect = [
            _response(404),
            _response(404),
            _response(
                200, [self._item("P-001_pr12", "Luffy"), self._item("P-001_pr13", "Luffy 2")]
            ),
        ]

        card = OptcgClient().get_card("P-001")

        self.assertEqual(card.api_id, "P-001_pr12")
        self.assertTrue(get.call_args.args[0].endswith("/promos/card/P-001/"))

    @patch(OPTCG_GET)
    def test_no_list_has_the_code(self, get):
        """404 in the three lists: None"""
        get.return_value = _response(404)

        self.assertIsNone(OptcgClient().get_card("OP99-999"))
        self.assertEqual(get.call_count, 3)

    @patch(OPTCG_GET)
    def test_when_the_api_fails(self, get):
        """A 500 raises"""
        get.return_value = _response(500)

        with self.assertRaises(requests.HTTPError):
            OptcgClient().get_card("OP01-001")


class TestLorcastDash(TestCase):
    """Lorcast: the dash of an exported name is no part of the search"""

    @patch(LORCAST_GET)
    def test_the_dash_of_name_and_version_is_a_space(self, get):
        """The export writes the dash; the search sent has none"""
        get.return_value = _response(200, {"results": []})

        for query, sent in (
            ("Elsa - Snow Queen", "Elsa Snow Queen"),
            ("Mickey Mouse - Brave Little Tailor", "Mickey Mouse Brave Little Tailor"),
            ("elsa  -  snow queen", "elsa snow queen"),
            ("Elsa", "Elsa"),
            ("Mickey-Mouse", "Mickey-Mouse"),
            ("Maleficent - Monstrous Dragon", "Maleficent Monstrous Dragon"),
            ("A - B - C", "A B C"),
        ):
            with self.subTest(query=query):
                LorcastClient().search(query)

                self.assertEqual(get.call_args.kwargs["params"], {"q": sent})

    @patch(LORCAST_GET)
    def test_the_card_keeps_its_name_and_version(self, get):
        """The answer is still "Name - Version", which is what a line names"""
        get.return_value = _response(
            200,
            {
                "results": [
                    {
                        "id": "crd_285",
                        "name": "Elsa",
                        "version": "Snow Queen",
                        "image_uris": {"digital": {"small": "https://cards.lorcast.io/a.avif"}},
                        "type": ["Character"],
                        "set": {"name": "Fabled"},
                    }
                ]
            },
        )

        cards = LorcastClient().search("Elsa - Snow Queen")

        self.assertEqual([card.name for card in cards], ["Elsa - Snow Queen"])
        self.assertTrue(cards[0].is_named("Elsa - Snow Queen"))
