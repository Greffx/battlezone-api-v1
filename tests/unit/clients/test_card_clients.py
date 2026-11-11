"""
@module: test_card_clients

The six card API clients of the deck builder. The sample payloads are cut from
what each API answered on 23/10/2026, plus one bad card each that has to be
skipped without taking the others down.
"""

import threading
import time
from unittest import TestCase
from unittest.mock import MagicMock, patch

import requests

from application.domain.enums.card_game import CardGame
from infrastructure.clients.card_image_client import USER_AGENT
from infrastructure.clients.card_results import CardList, Pace, is_image_url
from infrastructure.clients.lorcast_client import LorcastClient
from infrastructure.clients.optcg_client import OptcgClient
from infrastructure.clients.riftcodex_client import RiftcodexClient, thumbnail
from infrastructure.clients.scryfall_client import ScryfallClient
from infrastructure.clients.tcgdex_client import TcgdexClient
from infrastructure.clients.ygoprodeck_client import MIN_INTERVAL_SECONDS, YgoprodeckClient


def _response(status_code: int, payload=None) -> MagicMock:
    """Build a fake requests response with the given status and body."""
    response = MagicMock()
    response.status_code = status_code
    response.json.return_value = payload
    # The body is read through `capped`: no declared length, and nothing left to read.
    response.headers = {}
    response.iter_content.return_value = []

    if status_code >= 400:
        response.raise_for_status.side_effect = requests.HTTPError(str(status_code))

    return response


def _fields(card) -> tuple:
    """The fields the search answers, in one comparable tuple."""
    return (card.game, card.api_id, card.name, card.image_url, card.type, card.set_name)


class TestUserAgent(TestCase):
    """Every call of every card client names BattleZone: Scryfall answers 400
    generic_user_agent to the default User-Agent of requests"""

    def _calls(self, module: str, search) -> list:
        """Run a search with the HTTP of the module patched, every call answered
        as "nothing found" (YGOPRODeck says it with 400, the others with 404)."""
        # TCGdex calls through the session it keeps alive, the others through requests.
        http = "_SESSION" if module == "tcgdex_client" else "requests"

        with patch(f"infrastructure.clients.{module}.{http}.get") as mock_get, patch(
            f"infrastructure.clients.{module}.{http}.post"
        ) as mock_post:
            mock_get.return_value = _response(400 if module == "ygoprodeck_client" else 404)
            mock_post.return_value = _response(200, {"data": {"cards": []}})
            search()

        return mock_get.call_args_list + mock_post.call_args_list

    def test_every_client_sends_the_user_agent(self):
        """Each request, in English and in Portuguese, carries our User-Agent"""
        tcgdex_pt_get = _response(200, [{"id": "x", "name": "Pikachu"}])
        searches = {
            "scryfall_client": [lambda: ScryfallClient().search("bolt"),
                                lambda: ScryfallClient().search("raio", lang="pt")],
            "ygoprodeck_client": [lambda: YgoprodeckClient().search("dark"),
                                  lambda: YgoprodeckClient().search("mago", lang="pt")],
            "tcgdex_client": [lambda: TcgdexClient().search("pikachu")],
            "optcg_client": [lambda: OptcgClient().search("luffy")],
        }

        for module, calls in searches.items():
            for search in calls:
                with self.subTest(module=module):
                    made = self._calls(module, search)

                    self.assertTrue(made)
                    for made_call in made:
                        self.assertEqual(made_call.kwargs["headers"]["User-Agent"], USER_AGENT)

        for module, client in (
            ("lorcast_client", LorcastClient),
            ("riftcodex_client", RiftcodexClient),
        ):
            with self.subTest(module=module), patch(
                f"infrastructure.clients.{module}.requests.get"
            ) as mock_get:
                mock_get.return_value = _response(200, {"results": [], "items": []})
                client().search("elsa")

                self.assertEqual(mock_get.call_args.kwargs["headers"]["User-Agent"], USER_AGENT)

        with patch("infrastructure.clients.tcgdex_client._SESSION.get") as mock_get, patch(
            "infrastructure.clients.tcgdex_client._SESSION.post"
        ) as mock_post:
            mock_get.return_value = tcgdex_pt_get
            mock_post.return_value = _response(200, {"data": {}})
            TcgdexClient().search("pikachu", lang="pt")

            for made_call in mock_get.call_args_list + mock_post.call_args_list:
                self.assertEqual(made_call.kwargs["headers"]["User-Agent"], USER_AGENT)

    def test_the_user_agent_names_battlezone(self):
        """Not the generic one of requests"""
        self.assertTrue(USER_AGENT.startswith("BattleZone/"))
        self.assertNotIn("python-requests", USER_AGENT)

    @patch("infrastructure.clients.scryfall_client.requests.get")
    def test_scryfall_keeps_the_accept_header(self, mock_get):
        """Scryfall also asks for Accept: both go"""
        mock_get.return_value = _response(404)

        ScryfallClient().search("bolt")

        self.assertEqual(
            mock_get.call_args.kwargs["headers"],
            {"Accept": "application/json", "User-Agent": USER_AGENT},
        )


class TestCardList(TestCase):
    """The list of cards that an API answered"""

    def test_it_keeps_what_it_was_told_about_completeness_and_skipped_items(self):
        """A plain list is incomplete with nothing skipped; the two can be set at birth"""
        self.assertEqual((CardList().complete, CardList().skipped), (False, 0))

        cards = CardList(complete=True, skipped=3)

        self.assertEqual((cards.complete, cards.skipped), (True, 3))


class TestIsImageUrl(TestCase):
    """The image rule every client shares"""

    def test_is_image_url(self):
        """Only an https address with a host is an image the decklist accepts"""
        self.assertTrue(is_image_url("https://cards.scryfall.io/normal/a.jpg"))
        self.assertTrue(is_image_url("HTTPS://cards.scryfall.io/a.jpg"))
        self.assertFalse(is_image_url("http://cards.scryfall.io/a.jpg"))
        self.assertFalse(is_image_url("javascript:alert(1)"))
        self.assertFalse(is_image_url("https://"))
        self.assertFalse(is_image_url("https://[broken"))
        self.assertFalse(is_image_url(""))
        self.assertFalse(is_image_url(None))

    def test_is_image_url_follows_the_download_rule(self):
        """The search refuses what the download would: a backslash, an @, a
        space or another port"""
        for url in (
            "https://evil.com\\@cards.scryfall.io/x.jpg",
            "https://evil.com@cards.scryfall.io/x.jpg",
            "https://cards.scryfall.io/a b.jpg",
            "https://cards.scryfall.io:8443/a.jpg",
        ):
            with self.subTest(url=url):
                self.assertFalse(is_image_url(url))


class TestScryfallClient(TestCase):
    """Magic"""

    BOLT = {
        "id": "f58dba4f-1abb-47a3-a684-29c32bab95c0",
        "name": "Emeritus of Conflict // Lightning Bolt",
        "set_name": "Secrets of Strixhaven",
        "card_faces": [
            {
                "type_line": "Creature — Human Wizard",
                "image_uris": {"normal": "https://cards.scryfall.io/normal/front/f/5/f58.jpg"},
            },
            {"type_line": "Instant"},
        ],
    }
    SHOCK = {
        "id": "s1",
        "name": "Shock",
        "type_line": "Instant",
        "set_name": "Alpha",
        "image_uris": {"normal": "https://cards.scryfall.io/normal/s1.jpg"},
    }

    @patch("infrastructure.clients.scryfall_client.requests.get")
    def test_search_translates_and_skips_the_bad_card(self, mock_get):
        """A two-faced card takes the image and type of its first face; a card
        with no image is skipped"""
        no_image = {"id": "x", "name": "No art", "type_line": "Instant", "set_name": "A"}
        mock_get.return_value = _response(200, {"data": [self.BOLT, no_image, self.SHOCK]})

        cards = ScryfallClient().search("bolt")

        self.assertEqual(
            [_fields(card) for card in cards],
            [
                (CardGame.MAGIC, self.BOLT["id"], self.BOLT["name"],
                 "https://cards.scryfall.io/normal/front/f/5/f58.jpg",
                 "Creature — Human Wizard", "Secrets of Strixhaven"),
                (CardGame.MAGIC, "s1", "Shock", "https://cards.scryfall.io/normal/s1.jpg",
                 "Instant", "Alpha"),
            ],
        )
        args, kwargs = mock_get.call_args
        self.assertEqual(args[0], "https://api.scryfall.com/cards/search")
        self.assertEqual(kwargs["params"], {"q": "bolt"})
        self.assertEqual(kwargs["timeout"], 10)

    @patch("infrastructure.clients.scryfall_client.requests.get")
    def test_search_in_portuguese(self, mock_get):
        """Only Portuguese printings, by their printed name and the id of that
        printing; a face carries the printed name of a two-faced card"""
        printed = {
            "id": "416352d6-bc39-4881-9b85-cf08b98bf473",
            "lang": "pt",
            "name": "Barbed Lightning",
            "printed_name": "Relâmpago Farpado",
            "type_line": "Instant",
            "set_name": "Darksteel",
            "image_uris": {"normal": "https://cards.scryfall.io/normal/front/4/1/4163.jpg"},
        }
        faced = {
            **self.BOLT,
            "card_faces": [
                {**self.BOLT["card_faces"][0], "printed_name": "Emérito do Conflito"},
                self.BOLT["card_faces"][1],
            ],
        }
        mock_get.return_value = _response(200, {"data": [printed, faced]})

        cards = ScryfallClient().search("relampago", lang="pt")

        self.assertEqual(
            [(card.api_id, card.name, card.name_en, card.lang) for card in cards],
            [
                ("416352d6-bc39-4881-9b85-cf08b98bf473", "Relâmpago Farpado",
                 "Barbed Lightning", "pt"),
                (self.BOLT["id"], "Emérito do Conflito", self.BOLT["name"], "pt"),
            ],
        )
        self.assertEqual(cards[0].image_url, "https://cards.scryfall.io/normal/front/4/1/4163.jpg")
        self.assertEqual(
            mock_get.call_args.kwargs["params"],
            {"q": "lang:pt relampago", "include_multilingual": "true"},
        )

    @patch("infrastructure.clients.scryfall_client.requests.get")
    def test_search_in_english_is_marked_en(self, mock_get):
        """The English search keeps the plain query and marks its cards en"""
        mock_get.return_value = _response(200, {"data": [self.SHOCK]})

        cards = ScryfallClient().search("shock")

        self.assertEqual([(card.lang, card.name_en) for card in cards], [("en", None)])
        self.assertEqual(mock_get.call_args.kwargs["params"], {"q": "shock"})

    @patch("infrastructure.clients.scryfall_client.requests.get")
    def test_search_with_no_card(self, mock_get):
        """Scryfall answers 404 when nothing matches: an empty answer, not an outage"""
        mock_get.return_value = _response(404)

        self.assertEqual(ScryfallClient().search("zzqq"), [])

    @patch("infrastructure.clients.scryfall_client.requests.get")
    def test_search_when_the_api_fails(self, mock_get):
        """A server error reaches the caller"""
        mock_get.return_value = _response(500)

        with self.assertRaises(requests.HTTPError):
            ScryfallClient().search("bolt")


class TestYgoprodeckClient(TestCase):
    """Yu-Gi-Oh!"""

    DARK_MAGICIAN = {
        "id": 46986414,
        "name": "Dark Magician",
        "type": "Normal Monster",
        "card_images": [
            {"image_url_small": "https://images.ygoprodeck.com/images/cards_small/46986414.jpg"}
        ],
        "card_sets": [{"set_name": "2016 Mega-Tins"}],
    }

    @patch("infrastructure.clients.ygoprodeck_client.requests.get")
    def test_search_translates_and_skips_the_bad_card(self, mock_get):
        """The numeric id becomes text; a card with an http image is skipped and
        one with no set keeps an empty set"""
        http_image = {
            **self.DARK_MAGICIAN,
            "id": 1,
            "card_images": [{"image_url_small": "http://images.ygoprodeck.com/1.jpg"}],
        }
        no_set = {**self.DARK_MAGICIAN, "id": 2}
        del no_set["card_sets"]
        mock_get.side_effect = [
            _response(200, {"data": [self.DARK_MAGICIAN, http_image, no_set]}),
            _response(400),
        ]

        cards = YgoprodeckClient().search("dark magician")

        self.assertEqual(
            [_fields(card) for card in cards],
            [
                (CardGame.YUGIOH, "46986414", "Dark Magician",
                 "https://images.ygoprodeck.com/images/cards_small/46986414.jpg",
                 "Normal Monster", "2016 Mega-Tins"),
                (CardGame.YUGIOH, "2", "Dark Magician",
                 "https://images.ygoprodeck.com/images/cards_small/46986414.jpg",
                 "Normal Monster", ""),
            ],
        )
        args, kwargs = mock_get.call_args_list[0]
        self.assertEqual(args[0], "https://db.ygoprodeck.com/api/v7/cardinfo.php")
        self.assertEqual(kwargs["params"], {"fname": "dark magician", "num": 60, "offset": 0})
        self.assertEqual(kwargs["timeout"], 10)

    @patch("infrastructure.clients.ygoprodeck_client.requests.get")
    def test_search_in_portuguese(self, mock_get):
        """language=pt changes only the name: same id, same English picture"""
        curtain = {
            **self.DARK_MAGICIAN,
            "id": 99789342,
            "name": "Cortina de Mago Negro",
            "name_en": "Dark Magic Curtain",
            "type": "Spell Card",
            "card_images": [
                {"image_url_small": "https://images.ygoprodeck.com/images/cards_small/99789342.jpg"}
            ],
        }
        mock_get.return_value = _response(200, {"data": [curtain]})

        cards = YgoprodeckClient().search("mago negro", lang="pt")

        self.assertEqual(
            [(card.api_id, card.name, card.name_en, card.image_url, card.lang)
             for card in cards],
            [
                ("99789342", "Cortina de Mago Negro", "Dark Magic Curtain",
                 "https://images.ygoprodeck.com/images/cards_small/99789342.jpg", "pt"),
            ],
        )
        self.assertEqual(
            mock_get.call_args.kwargs["params"],
            {"fname": "mago negro", "num": 60, "offset": 0, "language": "pt"},
        )

    @patch("infrastructure.clients.ygoprodeck_client.requests.get")
    def test_search_in_english_sends_no_language(self, mock_get):
        """The English search is the one it always was, and a card with no
        Portuguese name stays in English"""
        mock_get.side_effect = [
            _response(200, {"data": [self.DARK_MAGICIAN]}),
            _response(200, {"data": []}),
        ]

        cards = YgoprodeckClient().search("dark magician")

        self.assertEqual([(card.lang, card.name_en) for card in cards], [("en", None)])
        self.assertNotIn("language", mock_get.call_args_list[0].kwargs["params"])

    @patch("infrastructure.clients.ygoprodeck_client.requests.get")
    def test_an_english_search_brings_the_portuguese_names(self, mock_get):
        """One call by id, the ids of the result joined by commas, with
        language=pt: who has a Portuguese name comes back in Portuguese with the
        English name beside it; the others stay in English. The answer comes in
        its own order (as on 27/10/2026), so it is matched by id"""
        girl = {**self.DARK_MAGICIAN, "id": 38033121, "name": "Dark Magician Girl"}
        rare = {**self.DARK_MAGICIAN, "id": 5, "name": "Dark Magician Rare"}
        mock_get.side_effect = [
            _response(200, {"data": [self.DARK_MAGICIAN, girl, rare]}),
            _response(
                200,
                {
                    "data": [
                        {"id": 38033121, "name": "Pequena Maga Negra",
                         "name_en": "Dark Magician Girl"},
                        {"id": 46986414, "name": "Mago Negro", "name_en": "Dark Magician"},
                    ]
                },
            ),
        ]

        cards = YgoprodeckClient().search("dark magician")

        self.assertEqual(
            [(card.api_id, card.name, card.name_en, card.lang) for card in cards],
            [
                ("46986414", "Mago Negro", "Dark Magician", "pt"),
                ("38033121", "Pequena Maga Negra", "Dark Magician Girl", "pt"),
                ("5", "Dark Magician Rare", None, "en"),
            ],
        )
        self.assertEqual(mock_get.call_count, 2)
        translation = mock_get.call_args_list[1]
        self.assertEqual(translation.args[0], "https://db.ygoprodeck.com/api/v7/cardinfo.php")
        self.assertEqual(
            translation.kwargs["params"], {"id": "46986414,38033121,5", "language": "pt"}
        )
        self.assertEqual(translation.kwargs["headers"]["User-Agent"], USER_AGENT)
        self.assertEqual(translation.kwargs["timeout"], 10)

    @patch("infrastructure.clients.ygoprodeck_client.requests.get")
    def test_a_failed_translation_leaves_the_english_cards(self, mock_get):
        """The Portuguese names are a bonus: an outage, a refusal or a broken
        body leaves the English answer as it was"""
        for failure in (
            requests.ConnectionError("down"),
            _response(500),
            # An error status is a failure even when the body looks like an answer.
            _response(500, {"data": [{"id": 46986414, "name": "Mago Negro"}]}),
            _response(400),
            _response(200, {"error": "x"}),
            _response(200, None),
        ):
            with self.subTest(failure=failure):
                mock_get.reset_mock()
                mock_get.side_effect = [_response(200, {"data": [self.DARK_MAGICIAN]}), failure]

                cards = YgoprodeckClient().search("dark magician")

                self.assertEqual(
                    [(card.name, card.lang) for card in cards], [("Dark Magician", "en")]
                )

    @patch("infrastructure.clients.ygoprodeck_client.requests.get")
    def test_no_translation_call_in_portuguese_or_with_no_card(self, mock_get):
        """The Portuguese search needs none, and nothing found asks nothing more"""
        mock_get.return_value = _response(200, {"data": [self.DARK_MAGICIAN]})
        YgoprodeckClient().search("mago negro", lang="pt")
        self.assertEqual(mock_get.call_count, 1)

        mock_get.reset_mock()
        mock_get.return_value = _response(400)
        self.assertEqual(YgoprodeckClient().search("zzqq"), [])
        self.assertEqual(mock_get.call_count, 1)

        # Cards answered but all skipped (no picture): nothing to translate.
        mock_get.reset_mock()
        no_image = {**self.DARK_MAGICIAN, "card_images": []}
        mock_get.return_value = _response(200, {"data": [no_image]})
        self.assertEqual(YgoprodeckClient().search("dark magician"), [])
        self.assertEqual(mock_get.call_count, 1)

    @patch("infrastructure.clients.ygoprodeck_client.requests.get")
    def test_search_with_no_card(self, mock_get):
        """YGOPRODeck answers 400 when nothing matches: an empty answer"""
        mock_get.return_value = _response(400)

        self.assertEqual(YgoprodeckClient().search("zzqq"), [])

    @patch("infrastructure.clients.ygoprodeck_client.requests.get")
    def test_search_when_the_api_fails(self, mock_get):
        """A server error reaches the caller"""
        mock_get.return_value = _response(503)

        with self.assertRaises(requests.HTTPError):
            YgoprodeckClient().search("dark")


class TestTcgdexClient(TestCase):
    """Pokémon"""

    PIKACHU = {
        "id": "fut2020-1",
        "name": "Pikachu on the Ball",
        "image": "https://assets.tcgdex.net/en/swsh/fut2020/1",
        "category": "Pokemon",
        "set": {"name": "Pokémon Futsal 2020"},
    }

    @patch("infrastructure.clients.tcgdex_client._SESSION.post")
    def test_search_translates_and_skips_pocket_and_no_image(self, mock_post):
        """The image gets /low.webp; Pocket cards and cards with no image are out"""
        pocket = {
            **self.PIKACHU, "id": "A1-94", "image": "https://assets.tcgdex.net/en/tcgp/A1/094"
        }
        no_image = {**self.PIKACHU, "id": "x", "image": None}
        mock_post.return_value = _response(
            200, {"data": {"cards": [pocket, self.PIKACHU, no_image]}}
        )

        cards = TcgdexClient().search("pikachu")

        self.assertEqual(
            [_fields(card) for card in cards],
            [
                (CardGame.POKEMON, "fut2020-1", "Pikachu on the Ball",
                 "https://assets.tcgdex.net/en/swsh/fut2020/1/low.webp",
                 "Pokemon", "Pokémon Futsal 2020"),
            ],
        )
        args, kwargs = mock_post.call_args
        self.assertEqual(args[0], "https://api.tcgdex.net/v2/graphql")
        self.assertEqual(kwargs["json"]["variables"], {"name": "pikachu"})
        self.assertIn("cards(filters: { name: $name })", kwargs["json"]["query"])
        self.assertEqual(kwargs["timeout"], 10)

    @patch("infrastructure.clients.tcgdex_client._SESSION.post")
    @patch("infrastructure.clients.tcgdex_client._SESSION.get")
    def test_search_in_portuguese(self, mock_get, mock_post):
        """Name and picture from /v2/pt/cards; type and set from the English card
        of the same id, whose picture fills in a Portuguese card with none; a
        card with no picture in either language is skipped"""
        mock_get.return_value = _response(
            200,
            [
                {"id": "cel25-5", "localId": "5", "name": "Pikachu",
                 "image": "https://assets.tcgdex.net/pt/swsh/cel25/5"},
                {"id": "swsh1-65", "localId": "65", "name": "Pikachu e Zekrom"},
                {"id": "30th-c-014", "localId": "014", "name": "Pikachu"},
            ],
        )
        mock_post.return_value = _response(
            200,
            {
                "data": {
                    "c0": {"id": "cel25-5", "name": "Pikachu",
                           "image": "https://assets.tcgdex.net/en/swsh/cel25/5",
                           "category": "Pokemon", "set": {"name": "Celebrations"}},
                    "c1": {"id": "swsh1-65", "name": "Pikachu & Zekrom-GX",
                           "image": "https://assets.tcgdex.net/en/swsh/swsh1/65",
                           "category": "Pokemon", "set": {"name": "Sword & Shield"}},
                    "c2": {"id": "30th-c-014", "image": None,
                           "category": "Pokemon", "set": {"name": "30th"}},
                }
            },
        )

        cards = TcgdexClient().search("pikachu", lang="pt")

        self.assertEqual(
            [_fields(card) + (card.lang,) for card in cards],
            [
                (CardGame.POKEMON, "cel25-5", "Pikachu",
                 "https://assets.tcgdex.net/pt/swsh/cel25/5/low.webp",
                 "Pokemon", "Celebrations", "pt"),
                (CardGame.POKEMON, "swsh1-65", "Pikachu e Zekrom",
                 "https://assets.tcgdex.net/en/swsh/swsh1/65/low.webp",
                 "Pokemon", "Sword & Shield", "pt"),
            ],
        )
        self.assertEqual(mock_get.call_args.args[0], "https://api.tcgdex.net/v2/pt/cards")
        self.assertEqual(mock_get.call_args.kwargs["params"], {"name": "pikachu"})
        self.assertEqual(
            [card.name_en for card in cards], ["Pikachu", "Pikachu & Zekrom-GX"]
        )
        query = mock_post.call_args.kwargs["json"]["query"]
        self.assertIn('c0: card(id: "cel25-5") { id name image category set { name } }', query)
        self.assertIn('c2: card(id: "30th-c-014")', query)

    @patch("infrastructure.clients.tcgdex_client._SESSION.post")
    @patch("infrastructure.clients.tcgdex_client._SESSION.get")
    def test_search_in_portuguese_with_no_card(self, mock_get, mock_post):
        """Nothing in Portuguese answers empty without the English lookup"""
        mock_get.return_value = _response(200, [])

        self.assertEqual(TcgdexClient().search("zzqq", lang="pt"), [])
        mock_post.assert_not_called()

    @patch("infrastructure.clients.tcgdex_client._SESSION.post")
    @patch("infrastructure.clients.tcgdex_client._SESSION.get")
    def test_search_in_portuguese_skips_pocket_and_escapes_the_ids(self, mock_get, mock_post):
        """A Pocket card is out, in either language, and an id is quoted for GraphQL"""
        mock_get.return_value = _response(
            200,
            [
                {"id": "A1-94", "name": "Pikachu",
                 "image": "https://assets.tcgdex.net/pt/tcgp/A1/094"},
                {"id": 'x") { id } y: card(id: "z', "name": "Pikachu"},
            ],
        )
        mock_post.return_value = _response(
            200,
            {"data": {"c0": {"id": 'x") { id } y: card(id: "z',
                             "image": "https://assets.tcgdex.net/en/tcgp/A1/094",
                             "category": "Pokemon", "set": {"name": "Pocket"}}}},
        )

        self.assertEqual(TcgdexClient().search("pikachu", lang="pt"), [])
        self.assertIn(
            'card(id: "x\\") { id } y: card(id: \\"z")',
            mock_post.call_args.kwargs["json"]["query"],
        )

    @patch("infrastructure.clients.tcgdex_client._SESSION.post")
    @patch("infrastructure.clients.tcgdex_client._SESSION.get")
    def test_search_in_portuguese_keeps_the_first_60(self, mock_get, mock_post):
        """shortcut: only the first 60 Portuguese cards are completed and kept"""
        mock_get.return_value = _response(
            200,
            [{"id": f"s-{index}", "name": "Pikachu",
              "image": f"https://assets.tcgdex.net/pt/swsh/s/{index}"} for index in range(100)],
        )
        mock_post.return_value = _response(200, {"data": {}})

        cards = TcgdexClient().search("pikachu", lang="pt")

        self.assertEqual(len(cards), 60)
        self.assertNotIn("c60:", mock_post.call_args.kwargs["json"]["query"])

    @patch("infrastructure.clients.tcgdex_client._SESSION.post")
    def test_search_with_a_graphql_error(self, mock_post):
        """A GraphQL error answers 200 with no data: the caller sees a ValueError (a 502)"""
        mock_post.return_value = _response(200, {"data": None, "errors": [{"message": "x"}]})

        with self.assertRaises(ValueError):
            TcgdexClient().search("pikachu")


class TestLorcastClient(TestCase):
    """Lorcana"""

    ELSA = {
        "id": "crd_a6f3c215973844fc8ae5cbc2a4ea388f",
        "name": "Elsa",
        "version": "Concerned Sister",
        "type": ["Character"],
        "set": {"name": "Winterspell"},
        "image_uris": {
            "digital": {
                "small": "https://cards.lorcast.io/card/digital/small/crd_a6.avif",
                "normal": "https://cards.lorcast.io/card/digital/normal/crd_a6.avif",
            }
        },
    }

    @patch("infrastructure.clients.lorcast_client.requests.get")
    def test_search_translates_and_skips_the_bad_card(self, mock_get):
        """The version joins the name, the small picture is kept; a card missing
        its images is skipped"""
        no_images = {**self.ELSA, "id": "x"}
        del no_images["image_uris"]
        no_version = {**self.ELSA, "id": "y", "version": None, "type": ["Action", "Song"]}
        mock_get.return_value = _response(200, {"results": [self.ELSA, no_images, no_version]})

        cards = LorcastClient().search("elsa")

        self.assertEqual(
            [_fields(card) for card in cards],
            [
                (CardGame.LORCANA, self.ELSA["id"], "Elsa - Concerned Sister",
                 "https://cards.lorcast.io/card/digital/small/crd_a6.avif",
                 "Character", "Winterspell"),
                (CardGame.LORCANA, "y", "Elsa",
                 "https://cards.lorcast.io/card/digital/small/crd_a6.avif",
                 "Action Song", "Winterspell"),
            ],
        )
        args, kwargs = mock_get.call_args
        self.assertEqual(args[0], "https://api.lorcast.com/v0/cards/search")
        self.assertEqual(kwargs["params"], {"q": "elsa"})
        self.assertEqual(kwargs["timeout"], 10)


class TestOptcgClient(TestCase):
    """One Piece"""

    LUFFY = {
        "card_name": "Monkey.D.Luffy (024)",
        "card_type": "Character",
        "set_name": "Romance Dawn",
        "card_image_id": "OP01-024",
        "card_image": "https://optcgapi.com/media/static/Card_Images/OP01-024.jpg",
    }

    @patch("infrastructure.clients.optcg_client.requests.get")
    def test_search_asks_the_three_lists_and_skips_the_bad_card(self, mock_get):
        """sets, decks and promos are each searched by name; a promo with no image
        is skipped, and a printing in two lists comes once"""
        starter = {**self.LUFFY, "card_image_id": "ST01-012", "set_name": "Starter Deck 1"}
        promo = {**self.LUFFY, "card_image_id": "P-700", "card_image": None}
        repeated = {**self.LUFFY, "set_name": "Romance Dawn (reprint)"}
        mock_get.side_effect = [
            _response(200, [self.LUFFY]),
            _response(200, [starter, repeated]),
            _response(200, [promo]),
        ]

        cards = OptcgClient().search("luffy")

        self.assertEqual(
            [_fields(card) for card in cards],
            [
                (CardGame.ONE_PIECE, "OP01-024", "Monkey.D.Luffy (024)",
                 self.LUFFY["card_image"], "Character", "Romance Dawn (reprint)"),
                (CardGame.ONE_PIECE, "ST01-012", "Monkey.D.Luffy (024)",
                 self.LUFFY["card_image"], "Character", "Starter Deck 1"),
            ],
        )
        self.assertEqual(
            [call.args[0] for call in mock_get.call_args_list],
            [
                "https://optcgapi.com/api/sets/filtered/",
                "https://optcgapi.com/api/decks/filtered/",
                "https://optcgapi.com/api/promos/filtered/",
            ],
        )
        for call in mock_get.call_args_list:
            self.assertEqual(call.kwargs["params"], {"card_name": "luffy"})
            self.assertEqual(call.kwargs["timeout"], 10)

    @patch("infrastructure.clients.optcg_client.requests.get")
    def test_search_with_a_list_that_has_no_card(self, mock_get):
        """A list with nothing answers 404 and the other lists still count"""
        mock_get.side_effect = [_response(404), _response(200, [self.LUFFY]), _response(404)]

        self.assertEqual([card.api_id for card in OptcgClient().search("luffy")], ["OP01-024"])

    @patch("infrastructure.clients.optcg_client.requests.get")
    def test_search_when_a_list_fails(self, mock_get):
        """A server error on any of the lists fails the search"""
        mock_get.side_effect = [_response(200, [self.LUFFY]), _response(500)]

        with self.assertRaises(requests.HTTPError):
            OptcgClient().search("luffy")


class TestRiftcodexClient(TestCase):
    """Riftbound"""

    JINX = {
        "id": "69bc5befd308c64675ca89c4",
        "name": "Jinx - Rebel",
        "classification": {"type": "Unit"},
        "set": {"label": "Riftbound Promotional Cards"},
        "media": {
            "image_url": "https://cmsassets.rgpub.io/sanity/images/a7fe-744x1039.png"
            "?accountingTag=RB"
        },
    }

    def test_thumbnail_keeps_the_other_params(self):
        """The thumbnail asks 300 px in webp and keeps what the address carried"""
        self.assertEqual(
            thumbnail("https://cdn.example/a.png?accountingTag=RB&w=1000"),
            "https://cdn.example/a.png?accountingTag=RB&w=300&fm=webp",
        )

    @patch("infrastructure.clients.riftcodex_client.requests.get")
    def test_search_translates_and_skips_the_bad_card(self, mock_get):
        """The image becomes the thumbnail; a card with no media is skipped"""
        no_media = {**self.JINX, "id": "x", "media": None}
        mock_get.return_value = _response(200, {"items": [no_media, self.JINX]})

        cards = RiftcodexClient().search("jinx")

        self.assertEqual(
            [_fields(card) for card in cards],
            [
                (CardGame.RIFTBOUND, "69bc5befd308c64675ca89c4", "Jinx - Rebel",
                 "https://cmsassets.rgpub.io/sanity/images/a7fe-744x1039.png"
                 "?accountingTag=RB&w=300&fm=webp",
                 "Unit", "Riftbound Promotional Cards"),
            ],
        )
        args, kwargs = mock_get.call_args
        self.assertEqual(args[0], "https://api.riftcodex.com/cards/name")
        self.assertEqual(kwargs["params"], {"fuzzy": "jinx"})
        self.assertEqual(kwargs["timeout"], 10)

    @patch("infrastructure.clients.riftcodex_client.requests.get")
    def test_search_when_the_api_is_unreachable(self, mock_get):
        """A connection failure reaches the caller as a RequestException"""
        mock_get.side_effect = requests.ConnectionError("no route to host")

        with self.assertRaises(requests.RequestException):
            RiftcodexClient().search("jinx")


class TestYgoprodeckPace(TestCase):
    """Calls to YGOPRODeck are spaced, the server blocks past 20 per second"""

    @patch("infrastructure.clients.ygoprodeck_client._PACE", Pace(0.1))
    @patch("infrastructure.clients.card_results.time.sleep")
    @patch("infrastructure.clients.card_results.time.monotonic")
    @patch("infrastructure.clients.ygoprodeck_client.requests.get")
    def test_back_to_back_calls_wait_out_the_interval(self, mock_get, mock_clock, mock_sleep):
        """A call 0.03 s after the last one sleeps the 0.07 s left; one after
        the interval does not sleep"""
        mock_get.return_value = _response(400)
        # Each call reads the clock once: the turn is reserved from that reading.
        mock_clock.side_effect = [1000.0, 1000.03, 1000.5]

        for _ in range(3):
            YgoprodeckClient().search("dark")

        self.assertEqual(mock_get.call_count, 3)
        self.assertEqual(mock_sleep.call_count, 1)
        self.assertAlmostEqual(mock_sleep.call_args.args[0], 0.07)

    @patch("infrastructure.clients.ygoprodeck_client._PACE", Pace(0.1))
    @patch("infrastructure.clients.ygoprodeck_client.requests.get")
    def test_two_threads_at_once_keep_the_interval(self, mock_get):
        """Two searches started together from two threads are spaced too: the
        wait is measured and stamped under one lock"""
        real_clock = time.monotonic
        started = []

        def slow_clock() -> float:
            # A slow clock read hands the other thread the turn mid-measure,
            # which is where two unlocked calls would both see no wait.
            moment = real_clock()
            time.sleep(0.02)
            return moment

        def answer(*_, **__):
            started.append(real_clock())
            return _response(400)

        mock_get.side_effect = answer
        barrier = threading.Barrier(2)
        errors = []

        def search():
            try:
                barrier.wait()
                YgoprodeckClient().search("dark")
            except Exception as exc:  # pylint: disable=broad-exception-caught
                errors.append(exc)

        with patch("infrastructure.clients.card_results.time.monotonic", slow_clock):
            threads = [threading.Thread(target=search) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=5)

        self.assertEqual(errors, [])
        self.assertEqual(len(started), 2)
        first, second = sorted(started)
        self.assertGreaterEqual(second - first, MIN_INTERVAL_SECONDS - 0.005)


class TestRealPaces(TestCase):
    """The pace of each client as it ships, not one swapped in by the test:
    two calls in a row leave the API at least the interval apart"""

    def _gap(self, target: str, call, answer) -> float:
        """Seconds between two calls in a row, as the HTTP mock saw them."""
        sent = []

        def record(*_, **__):
            sent.append(time.monotonic())
            return answer

        with patch(target, side_effect=record):
            call()
            call()

        return sent[1] - sent[0]

    def test_every_client_keeps_its_interval(self):
        """YGOPRODeck 0.1 s, Lorcast 0.1 s, OPTCG 0.1 s, Riftcodex 0.1 s"""
        for name, target, call, answer in (
            (
                "ygoprodeck",
                "infrastructure.clients.ygoprodeck_client.requests.get",
                lambda: YgoprodeckClient().search("dark"),
                _response(400),
            ),
            (
                "lorcast",
                "infrastructure.clients.lorcast_client.requests.get",
                lambda: LorcastClient().search("elsa"),
                _response(200, {"results": []}),
            ),
            (
                "optcg",
                "infrastructure.clients.optcg_client.requests.get",
                lambda: OptcgClient().search("luffy"),
                _response(404),
            ),
            (
                "riftcodex",
                "infrastructure.clients.riftcodex_client.requests.get",
                lambda: RiftcodexClient().search("jinx"),
                _response(200, {"items": []}),
            ),
        ):
            with self.subTest(client=name):
                self.assertGreaterEqual(self._gap(target, call, answer), 0.095)
