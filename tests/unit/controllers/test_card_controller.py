"""
@module: test_card_controller
"""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from api.validation.user_auth import get_current_user
from application.domain.enums.card_game import CardGame
from application.domain.models.card import Card
from application.domain.models.user import User
from main import app
from utils.exceptions.common_exceptions import BadGatewayException, NotFoundException

from tests.helpers import service_mock
from tests.unit.unit_support import ApiTestCase

LOGGED_USER = User(
    id=1,
    name="Matheus",
    email="matheus@example.com",
    phone="5551999999999",
    status=True,
)

CARD = Card(
    game=CardGame.MAGIC,
    api_id="s1",
    name="Shock",
    image_url="https://cards.scryfall.io/normal/s1.jpg",
    type="Instant",
    set_name="Alpha",
)


class TestCardController(ApiTestCase):
    """Test class for the cards controller"""

    overrides = {get_current_user: lambda: LOGGED_USER}

    @patch("api.controllers.card_controller.CardsService")
    def test_search_cards(self, mock_service_cls):
        """The cards answer camel cased, with the set as `set`"""
        service = service_mock(mock_service_cls, search=[CARD])

        response = self.client.get("/cards/search", params={"game": "magic", "q": " Shock "})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            [
                {
                    "apiId": "s1",
                    "name": "Shock",
                    "imageUrl": "https://cards.scryfall.io/normal/s1.jpg",
                    "type": "Instant",
                    "set": "Alpha",
                }
            ],
        )
        service.search.assert_called_once_with(game=CardGame.MAGIC, query="Shock")

    @patch("api.controllers.card_controller.CardsService")
    def test_search_cards_refuses_a_bad_query(self, mock_service_cls):
        """A term under 3 or over 60 characters once trimmed, or a game outside
        the enum, answers 422 without searching"""
        service = service_mock(mock_service_cls, search=[])

        for params in (
            {"game": "magic", "q": "ab"},
            {"game": "magic", "q": "  ab  "},
            {"game": "magic", "q": "a" * 61},
            {"game": "chess", "q": "shock"},
            {"game": "magic"},
            {"q": "shock"},
        ):
            with self.subTest(params=params):
                self.assertEqual(self.client.get("/cards/search", params=params).status_code, 422)

        service.search.assert_not_called()

    @patch("api.controllers.card_controller.CardsService")
    def test_search_cards_at_the_length_limits(self, mock_service_cls):
        """3 and 60 characters are accepted"""
        service_mock(mock_service_cls, search=[])

        for query in ("abc", "a" * 60):
            with self.subTest(length=len(query)):
                response = self.client.get("/cards/search", params={"game": "magic", "q": query})
                self.assertEqual(response.status_code, 200)

    @patch("api.controllers.card_controller.CardsService")
    def test_search_cards_when_the_api_is_down(self, mock_service_cls):
        """The outage answers 502 with the reason the screen reads"""
        service_mock(
            mock_service_cls,
            search=BadGatewayException("unavailable", reason="card_api_unavailable"),
        )

        response = self.client.get("/cards/search", params={"game": "magic", "q": "shock"})

        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json()["resultData"]["reason"], "card_api_unavailable")

    def test_search_cards_requires_login(self):
        """Without a token the route answers 401: it is not an open proxy"""
        app.dependency_overrides.clear()

        response = self.client.get("/cards/search", params={"game": "magic", "q": "shock"})

        self.assertEqual(response.status_code, 401)


class TestCardImageRoute(ApiTestCase):
    """GET /cards/{game}/{api_id}/image, public like the art of a tournament"""

    @patch("api.controllers.card_controller.CardImagesService")
    def test_get_card_image(self, mock_service_cls):
        """The stored file is served without a token"""
        with TemporaryDirectory() as folder:
            path = Path(folder) / "46986414.webp"
            path.write_bytes(b"RIFF\x00\x00\x00\x00WEBP")
            service = service_mock(mock_service_cls, find=path)

            response = self.client.get("/cards/yugioh/46986414/image")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "image/webp")
        service.find.assert_called_once_with(game=CardGame.YUGIOH, api_id="46986414")

    @patch("api.controllers.card_controller.CardImagesService")
    def test_get_card_image_types(self, mock_service_cls):
        """Each stored format is served with its own type, AVIF included"""
        for extension, media_type in (
            ("jpg", "image/jpeg"),
            ("png", "image/png"),
            ("webp", "image/webp"),
            ("avif", "image/avif"),
        ):
            with self.subTest(extension=extension), TemporaryDirectory() as folder:
                path = Path(folder) / f"1.{extension}"
                path.write_bytes(b"0")
                service_mock(mock_service_cls, find=path)

                response = self.client.get("/cards/lorcana/1/image")

                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers["content-type"], media_type)

    @patch("api.controllers.card_controller.CardImagesService")
    def test_get_card_image_not_stored(self, mock_service_cls):
        """No file answers 404"""
        service_mock(mock_service_cls, find=NotFoundException("Card image not found."))

        self.assertEqual(self.client.get("/cards/yugioh/1/image").status_code, 404)

    def test_get_card_image_of_an_unknown_game(self):
        """A game outside the enum answers 422"""
        self.assertEqual(self.client.get("/cards/chess/1/image").status_code, 422)
