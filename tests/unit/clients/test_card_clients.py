"""
@module: test_card_clients

The six card API clients of the deck builder. The sample payloads are cut from
what each API answered on 23/10/2026, plus one bad card each that has to be
skipped without taking the others down.
"""

from unittest import TestCase
from unittest.mock import MagicMock, patch

import requests

from application.domain.enums.card_game import CardGame
from infrastructure.clients.card_results import is_image_url
from infrastructure.clients.lorcast_client import LorcastClient
from infrastructure.clients.optcg_client import OptcgClient
from infrastructure.clients.riftcodex_client import RiftcodexClient, thumbnail
from infrastructure.clients.scryfall_client import ScryfallClient
from infrastructure.clients.tcgdex_client import TcgdexClient
from infrastructure.clients.ygoprodeck_client import YgoprodeckClient


def _response(status_code: int, payload=None) -> MagicMock:
    """Build a fake requests response with the given status and body."""
    response = MagicMock()
    response.status_code = status_code
    response.json.return_value = payload

    if status_code >= 400:
        response.raise_for_status.side_effect = requests.HTTPError(str(status_code))

    return response


def _fields(card) -> tuple:
    """The fields the search answers, in one comparable tuple."""
    return (card.game, card.api_id, card.name, card.image_url, card.type, card.set_name)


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
        mock_get.return_value = _response(200, {"data": [self.DARK_MAGICIAN, http_image, no_set]})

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
        args, kwargs = mock_get.call_args
        self.assertEqual(args[0], "https://db.ygoprodeck.com/api/v7/cardinfo.php")
        self.assertEqual(kwargs["params"], {"fname": "dark magician", "num": 60, "offset": 0})
        self.assertEqual(kwargs["timeout"], 10)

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

    @patch("infrastructure.clients.tcgdex_client.requests.post")
    def test_search_translates_and_skips_pocket_and_no_image(self, mock_post):
        """The image gets /low.webp; Pocket cards and cards with no image are out"""
        pocket = {**self.PIKACHU, "id": "A1-94", "image": "https://assets.tcgdex.net/en/tcgp/A1/094"}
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

    @patch("infrastructure.clients.tcgdex_client.requests.post")
    def test_search_with_a_graphql_error(self, mock_post):
        """A GraphQL error answers 200 with no data: the caller sees a failure"""
        mock_post.return_value = _response(200, {"data": None, "errors": [{"message": "x"}]})

        with self.assertRaises(TypeError):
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
