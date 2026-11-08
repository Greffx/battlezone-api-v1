"""
@module: test_card_controller
"""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from api.validation.user_auth import get_current_user
from application.domain.enums.card_game import CardGame
from application.domain.enums.decklist_section import DecklistSection
from application.domain.models.card import Card
from application.domain.models.decklist import DecklistCard
from application.domain.models.decklist_import import DecklistImport, ImportLine
from application.domain.models.user import User
from main import app
from utils.exceptions.common_exceptions import (
    BadGatewayException,
    NotFoundException,
    UnprocessableException,
)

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

IMPORT_TEXT = "Side\n4 Shock\nShok"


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
                    "oracleName": "shock",
                }
            ],
        )
        service.search.assert_called_once_with(game=CardGame.MAGIC, query="Shock", offset=0)

    @patch("api.controllers.card_controller.CardsService")
    def test_search_cards_takes_the_offset_of_the_page(self, mock_service_cls):
        """0 to 600 is accepted and reaches the service; the answer is still the list"""
        service = service_mock(mock_service_cls, search=[CARD])

        for offset in (0, 60, 120, 600):
            with self.subTest(offset=offset):
                response = self.client.get(
                    "/cards/search", params={"game": "magic", "q": "shock", "offset": offset}
                )

                self.assertEqual(response.status_code, 200)
                self.assertEqual(len(response.json()), 1)
                self.assertEqual(service.search.call_args.kwargs["offset"], offset)

    @patch("api.controllers.card_controller.CardsService")
    def test_search_cards_refuses_an_offset_out_of_range(self, mock_service_cls):
        """Under 0, over 600 or not a number is a 422 and no search"""
        service = service_mock(mock_service_cls, search=[])

        for offset in (-1, 601, 6000, "abc", "1.5"):
            with self.subTest(offset=offset):
                response = self.client.get(
                    "/cards/search", params={"game": "magic", "q": "shock", "offset": offset}
                )

                self.assertEqual(response.status_code, 422)

        service.search.assert_not_called()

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
    def test_search_cards_refuses_a_control_character_in_the_term_instead_of_a_500(
        self, mock_service_cls
    ):
        """A NUL, a tab or a line break inside the term answers 422 with a message in
        Portuguese: PostgreSQL cannot hold the NUL, and the search used to be a 500 (it fails
        the same on main)"""
        service = service_mock(mock_service_cls, search=[])

        for query in ("%00abc", "abc%00", "ab%00c", "pika%09chu", "a%0Abc", "a%0Bbc", "dra%1f"):
            with self.subTest(query=query):
                response = self.client.get(f"/cards/search?game=pokemon&q={query}")

                self.assertEqual(response.status_code, 422)
                detail = response.json()["detail"][0]["msg"]
                self.assertIn(
                    "O termo tem tab, quebra de linha ou outro caractere de controle; "
                    "apague e digite de novo.",
                    detail,
                )
                self.assertNotIn("no meio", detail)
                # The English phrase of `refuse_control` does not leak through.
                self.assertNotIn("control character", detail)

        service.search.assert_not_called()
        self.assertEqual(
            self.client.get("/cards/search", params={"game": "pokemon", "q": "abc"}).status_code,
            200,
        )

    @patch("api.controllers.card_controller.CardsService")
    def test_search_cards_trims_a_tab_or_a_line_break_at_the_ends(self, mock_service_cls):
        """The ends are trimmed before the refusal, as they were on main: a pasted term with
        a line break after it still searches"""
        service = service_mock(mock_service_cls, search=[])

        for query in ("pikachu%0A", "%09pikachu", "pikachu%09", "pikachu%0D%0A"):
            with self.subTest(query=query):
                response = self.client.get(f"/cards/search?game=pokemon&q={query}")

                self.assertEqual(response.status_code, 200)
                self.assertEqual(service.search.call_args.kwargs["query"], "pikachu")

        self.assertEqual(
            self.client.get("/cards/search?game=pokemon&q=%0A%0A").status_code, 422
        )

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


class TestCardImportRoute(ApiTestCase):
    """Test class for the import of a pasted list"""

    overrides = {get_current_user: lambda: LOGGED_USER}

    @patch("api.controllers.card_controller.CardsService")
    def test_import_cards(self, mock_service_cls):
        """The cards found answer as a decklist takes them, and the lines not
        found with their number and name"""
        service = service_mock(
            mock_service_cls,
            import_list=DecklistImport(
                cards=[
                    DecklistCard(
                        api_id="s1",
                        name="Shock",
                        image_url="https://cards.scryfall.io/normal/s1.jpg",
                        section=DecklistSection.SIDE,
                        qty=4,
                    )
                ],
                not_found=[ImportLine(line=2, name="Shok", qty=1, section=DecklistSection.MAIN)],
            ),
        )

        response = self.client.post(
            "/cards/import", json={"game": "magic", "text": IMPORT_TEXT}
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            response.json(),
            {
                "cards": [
                    {
                        "apiId": "s1",
                        "name": "Shock",
                        "imageUrl": "https://cards.scryfall.io/normal/s1.jpg",
                        "section": "side",
                        "qty": 4,
                        "oracleName": None,
                    }
                ],
                "notFound": [{"line": 2, "name": "Shok"}],
            },
        )
        service.import_list.assert_called_once_with(
            game=CardGame.MAGIC, text=IMPORT_TEXT
        )

    @patch("api.controllers.card_controller.CardsService")
    def test_import_cards_refuses_a_bad_body(self, mock_service_cls):
        """No game, an unknown game or no text is a 422"""
        for body in ({"text": "Shock"}, {"game": "chess", "text": "Shock"}, {"game": "magic"}):
            with self.subTest(body=body):
                self.assertEqual(self.client.post("/cards/import", json=body).status_code, 422)

        mock_service_cls.assert_not_called()

    @patch("api.controllers.card_controller.CardsService")
    def test_import_cards_leaves_the_size_to_the_service(self, mock_service_cls):
        """A long text reaches the service, whose refusal carries a reason"""
        service_mock(
            mock_service_cls,
            import_list=UnprocessableException(
                "Too long.", reason="import_text_too_long", details={"limit": 20480}
            ),
        )

        response = self.client.post(
            "/cards/import", json={"game": "magic", "text": "x" * (20 * 1024 + 1)}
        )

        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json()["resultData"]["reason"], "import_text_too_long")

    @patch("api.controllers.card_controller.CardsService")
    def test_import_cards_refusals_carry_their_reason(self, mock_service_cls):
        """A bad line answers 422 with the reason and the line; the API down, 502"""
        service_mock(
            mock_service_cls,
            import_list=UnprocessableException(
                "Line 3 asks for 0 copies.", reason="import_bad_quantity", details={"line": 3}
            ),
        )
        response = self.client.post("/cards/import", json={"game": "magic", "text": "0 A"})

        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["resultData"]["reason"], "import_bad_quantity")
        self.assertEqual(response.json()["resultData"]["details"], {"line": 3})

        service_mock(
            mock_service_cls,
            import_list=BadGatewayException("down", reason="card_api_unavailable"),
        )
        response = self.client.post("/cards/import", json={"game": "magic", "text": "A"})
        self.assertEqual(response.status_code, 502)

    @patch("api.controllers.card_controller.CardsService")
    def test_import_cards_over_the_limit_answers_422_with_the_details(self, mock_service_cls):
        """A list past the most of a section answers 422 `import_over_limit`
        with the section, the limit and the count"""
        service_mock(
            mock_service_cls,
            import_list=UnprocessableException(
                "The list has 75 cards in main; a pokemon deck takes at most 60.",
                reason="import_over_limit",
                details={"section": "main", "limit": 60, "count": 75},
            ),
        )
        response = self.client.post("/cards/import", json={"game": "pokemon", "text": "75 A"})

        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["resultData"]["reason"], "import_over_limit")
        self.assertEqual(
            response.json()["resultData"]["details"],
            {"section": "main", "limit": 60, "count": 75},
        )

    def test_import_cards_requires_login(self):
        """Without the Authorization header the import answers 401"""
        app.dependency_overrides.clear()

        response = self.client.post("/cards/import", json={"game": "magic", "text": "A"})

        self.assertEqual(response.status_code, 401)
