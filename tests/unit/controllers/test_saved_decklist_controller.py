"""
@module: test_saved_decklist_controller
"""

import json
from datetime import datetime
from unittest.mock import ANY, patch

from fastapi import BackgroundTasks

from api.validation.user_auth import get_current_user
from application.domain.enums.card_game import CardGame
from application.domain.enums.decklist_section import DecklistSection
from application.domain.models.decklist import DecklistCard
from application.domain.models.saved_decklist import SavedDecklist, SavedDecklistSummary
from application.domain.models.user import User
from main import app
from utils.exceptions.common_exceptions import (
    ConflictException,
    ForbiddenException,
    NotFoundException,
    UnprocessableException,
)

from tests.helpers import service_mock
from tests.unit.unit_support import ApiTestCase

LOGGED_USER = User(
    id=1,
    name="Gilson",
    email="gilson@email.com",
    phone="555199999999",
    status=True,
)
URL = "/players/me/decklists"
SERVICE = "api.controllers.saved_decklist_controller.SavedDecklistsService"

CARD_BODY = {
    "apiId": "89631139",
    "name": "Blue-Eyes White Dragon",
    "imageUrl": "https://images.ygoprodeck.com/images/cards/89631139.jpg",
    "section": "main",
    "qty": 3,
    "oracleName": None,
}
CARD = DecklistCard(
    api_id="89631139",
    name="Blue-Eyes White Dragon",
    image_url="https://images.ygoprodeck.com/images/cards/89631139.jpg",
    section=DecklistSection.MAIN,
    qty=3,
)
UPDATED_AT = datetime(2099, 9, 2, 10)


def _decklist(**overrides) -> SavedDecklist:
    """The decklist the service is expected to answer with."""
    data = {
        "id": 7,
        "player_id": 40,
        "game": CardGame.YUGIOH,
        "name": "Dragões",
        "cards": [CARD],
        "updated_at": UPDATED_AT,
    }
    data.update(overrides)
    return SavedDecklist(**data)


DECKLIST_BODY = {
    "id": 7,
    "name": "Dragões",
    "game": "yugioh",
    "cards": [CARD_BODY],
    "updatedAt": "2099-09-02T10:00:00",
}


class TestSavedDecklistController(ApiTestCase):
    """Test class for the saved decklists of the logged-in player"""

    overrides = {get_current_user: lambda: LOGGED_USER}

    def _call_every_route(self) -> list:
        """Hit every route once and collect the responses."""
        return [
            self.client.get(URL),
            self.client.post(URL, json={"name": "A", "game": "magic"}),
            *self._call_by_id_routes(),
        ]

    def _call_by_id_routes(self) -> list:
        """Hit every route that takes a decklist id once."""
        return [
            self.client.get(f"{URL}/7"),
            self.client.put(f"{URL}/7", json={"name": "A"}),
            self.client.post(f"{URL}/7/duplicate"),
            self.client.delete(f"{URL}/7"),
        ]

    @patch(SERVICE)
    def test_every_route_requires_a_token(self, mock_service_cls):
        """Without the Authorization header every route answers 401"""
        app.dependency_overrides.clear()

        self.assertEqual([r.status_code for r in self._call_every_route()], [401] * 6)
        mock_service_cls.assert_not_called()

    @patch(SERVICE)
    def test_every_route_refuses_an_organizer(self, mock_service_cls):
        """An organizer account gets 403 from every route"""
        refusal = ForbiddenException("An organizer account has no player decklists.")
        service_mock(
            mock_service_cls,
            list_my_decklists=refusal,
            create_my_decklist=refusal,
            get_my_decklist=refusal,
            save_my_decklist=refusal,
            duplicate_my_decklist=refusal,
            delete_my_decklist=refusal,
        )

        self.assertEqual([r.status_code for r in self._call_every_route()], [403] * 6)

    @patch(SERVICE)
    def test_by_id_routes_answer_404_for_a_list_of_somebody_else(self, mock_service_cls):
        """Another player's decklist is not found, on every route that takes an id"""
        missing = NotFoundException("Decklist not found.")
        service_mock(
            mock_service_cls,
            get_my_decklist=missing,
            save_my_decklist=missing,
            duplicate_my_decklist=missing,
            delete_my_decklist=missing,
        )

        responses = self._call_by_id_routes()

        self.assertEqual([r.status_code for r in responses], [404] * 4)

    @patch(SERVICE)
    def test_list_my_decklists_success(self, mock_service_cls):
        """GET answers the summaries with the camelCase names the screen reads"""
        summary = SavedDecklistSummary(
            id=7,
            name="Dragões",
            game=CardGame.YUGIOH,
            main_count=40,
            extra_count=15,
            side_count=0,
            cover=["/cards/yugioh/89631139/image"],
            updated_at=UPDATED_AT,
        )
        mock_service = service_mock(mock_service_cls, list_my_decklists=[summary])

        response = self.client.get(URL)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            [
                {
                    "id": 7,
                    "name": "Dragões",
                    "game": "yugioh",
                    "mainCount": 40,
                    "extraCount": 15,
                    "sideCount": 0,
                    "cover": ["/cards/yugioh/89631139/image"],
                    "updatedAt": "2099-09-02T10:00:00",
                }
            ],
        )
        mock_service.list_my_decklists.assert_called_once_with(LOGGED_USER, game=None)

    @patch(SERVICE)
    def test_list_my_decklists_filters_by_game(self, mock_service_cls):
        """?game= reaches the service as a game, and an unknown game is a 422"""
        mock_service = service_mock(mock_service_cls, list_my_decklists=[])

        self.assertEqual(self.client.get(f"{URL}?game=one_piece").json(), [])
        mock_service.list_my_decklists.assert_called_once_with(
            LOGGED_USER, game=CardGame.ONE_PIECE
        )
        self.assertEqual(self.client.get(f"{URL}?game=chess").status_code, 422)

    @patch(SERVICE)
    def test_create_my_decklist_success(self, mock_service_cls):
        """POST answers 201 with the list, its name trimmed before the service"""
        mock_service = service_mock(mock_service_cls, create_my_decklist=_decklist(cards=[]))

        response = self.client.post(URL, json={"name": "  Dragões  ", "game": "yugioh"})

        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json(), {**DECKLIST_BODY, "cards": []})
        mock_service.create_my_decklist.assert_called_once_with(
            LOGGED_USER, name="Dragões", game=CardGame.YUGIOH
        )

    @patch(SERVICE)
    def test_create_my_decklist_refuses_a_bad_body(self, mock_service_cls):
        """No name, a blank one, one past 60 characters or an unknown game is a 422"""
        for body in (
            {"game": "magic"},
            {"name": "   ", "game": "magic"},
            {"name": "x" * 61, "game": "magic"},
            {"name": "A"},
            {"name": "A", "game": "chess"},
        ):
            with self.subTest(body=body):
                self.assertEqual(self.client.post(URL, json=body).status_code, 422)

        mock_service_cls.assert_not_called()

    @patch(SERVICE)
    def test_control_characters_are_refused(self, mock_service_cls):
        """A NUL or another control character in the name of the list or in
        a card is a 422, never reaching the service"""
        for method, path, body in (
            ("post", URL, {"name": "Burn\u0000", "game": "magic"}),
            ("post", URL, {"name": "Bu\u001frn", "game": "magic"}),
            ("put", f"{URL}/7", {"name": "Bu\trn"}),
            ("put", f"{URL}/7", {"cards": [{**CARD_BODY, "apiId": "8963\u00001139"}]}),
            ("put", f"{URL}/7", {"cards": [{**CARD_BODY, "name": "Blue\nEyes"}]}),
            (
                "put",
                f"{URL}/7",
                {"cards": [{**CARD_BODY, "imageUrl": "https://a.com/\u0000.jpg"}]},
            ),
        ):
            with self.subTest(body=body):
                response = getattr(self.client, method)(path, json=body)

                self.assertEqual(response.status_code, 422, response.text)

        mock_service_cls.assert_not_called()

    @patch(SERVICE)
    def test_lone_surrogates_are_a_422_not_a_500(self, mock_service_cls):
        """A lone surrogate, escaped in the JSON the way a client sends it, is
        refused in the name and in a card, and the refusal itself is written"""
        card = (
            '{"apiId": "1", "name": "Blue\\udfffEyes", "imageUrl": "https://a.com/a.jpg", '
            '"section": "main", "qty": 1}'
        )

        for method, path, body in (
            ("post", URL, '{"name": "Burn\\ud800", "game": "magic"}'),
            ("put", f"{URL}/7", '{"name": "\\udc00"}'),
            ("put", f"{URL}/7", '{"cards": [' + card + "]}"),
        ):
            with self.subTest(body=body):
                response = getattr(self.client, method)(
                    path, content=body.encode(), headers={"content-type": "application/json"}
                )

                self.assertEqual(response.status_code, 422, response.text)
                self.assertIn("detail", response.json())

        mock_service_cls.assert_not_called()

    @patch(SERVICE)
    def test_a_surrogate_and_a_control_character_are_both_told(self, mock_service_cls):
        """The refusal written in ASCII is the whole one of FastAPI: each
        error with where it is, its type and its message"""
        card = json.dumps({**CARD_BODY, "apiId": "1\u0000"})
        body = '{"name": "\\udc00", "cards": [' + card + "]}"

        response = self.client.put(
            f"{URL}/7", content=body.encode(), headers={"content-type": "application/json"}
        )

        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(
            [(e["loc"], e["type"], e["msg"]) for e in response.json()["detail"]],
            [
                (
                    ["body", "cards", 0, "apiId"],
                    "value_error",
                    "Value error, The text has a control character or a lone surrogate.",
                ),
                (
                    ["body", "name"],
                    "string_unicode",
                    "Input should be a valid string, unable to parse raw data as a unicode string",
                ),
            ],
        )
        mock_service_cls.assert_not_called()

    @patch(SERVICE)
    def test_create_my_decklist_takes_sixty_characters(self, mock_service_cls):
        """Sixty characters after the trim is still a name"""
        mock_service = service_mock(mock_service_cls, create_my_decklist=_decklist())

        response = self.client.post(URL, json={"name": " " + "x" * 60 + " ", "game": "magic"})

        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(mock_service.create_my_decklist.call_args.kwargs["name"], "x" * 60)

    @patch(SERVICE)
    def test_create_and_duplicate_refusals_carry_their_reason(self, mock_service_cls):
        """The name taken and the ceiling reach the screen as 409 with a reason"""
        for reason in ("decklist_name_taken", "decklist_limit_reached"):
            with self.subTest(reason=reason):
                refusal = ConflictException("Refused.", reason=reason)
                service_mock(
                    mock_service_cls,
                    create_my_decklist=refusal,
                    duplicate_my_decklist=refusal,
                )

                for response in (
                    self.client.post(URL, json={"name": "A", "game": "magic"}),
                    self.client.post(f"{URL}/7/duplicate"),
                ):
                    self.assertEqual(response.status_code, 409)
                    self.assertEqual(response.json()["resultData"]["reason"], reason)

    @patch(SERVICE)
    def test_get_my_decklist_success(self, mock_service_cls):
        """GET by id answers the list with its cards"""
        mock_service = service_mock(mock_service_cls, get_my_decklist=_decklist())

        response = self.client.get(f"{URL}/7")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), DECKLIST_BODY)
        mock_service.get_my_decklist.assert_called_once_with(LOGGED_USER, decklist_id=7)

    @patch(SERVICE)
    def test_put_and_get_carry_the_oracle_name_and_a_put_without_it_is_200(self, mock_service_cls):
        """`oracleName` goes to the service and comes back in the GET; the body of an older
        screen, with no such key, is a card with `oracle_name` None"""
        named = CARD.model_copy(update={"oracle_name": "tavern swindler"})
        mock_service = service_mock(
            mock_service_cls,
            save_my_decklist=_decklist(cards=[named]),
            get_my_decklist=_decklist(cards=[named]),
        )
        old_body = {k: v for k, v in CARD_BODY.items() if k != "oracleName"}

        sent = self.client.put(
            f"{URL}/7", json={"cards": [{**CARD_BODY, "oracleName": "tavern swindler"}]}
        )
        old = self.client.put(f"{URL}/7", json={"cards": [old_body]})
        read = self.client.get(f"{URL}/7")

        self.assertEqual((sent.status_code, old.status_code), (200, 200))
        self.assertEqual(
            [call.kwargs["cards"] for call in mock_service.save_my_decklist.call_args_list],
            [[named], [CARD]],
        )
        self.assertEqual(read.json()["cards"][0]["oracleName"], "tavern swindler")

    @patch(SERVICE)
    def test_put_my_decklist_success(self, mock_service_cls):
        """PUT hands cards, trimmed name and savedAt over, with the download queue"""
        mock_service = service_mock(mock_service_cls, save_my_decklist=_decklist())

        response = self.client.put(
            f"{URL}/7",
            json={"cards": [CARD_BODY], "name": " Dragões ", "savedAt": 1761235200123},
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), DECKLIST_BODY)
        mock_service.save_my_decklist.assert_called_once_with(
            LOGGED_USER,
            decklist_id=7,
            cards=[CARD],
            name="Dragões",
            saved_at=1761235200123,
            tasks=ANY,
        )
        self.assertIsInstance(
            mock_service.save_my_decklist.call_args.kwargs["tasks"], BackgroundTasks
        )

    @patch(SERVICE)
    def test_put_my_decklist_leaves_out_what_was_not_sent(self, mock_service_cls):
        """A rename carries no cards and no stamp; the game of the body is not read"""
        mock_service = service_mock(mock_service_cls, save_my_decklist=_decklist())

        response = self.client.put(f"{URL}/7", json={"name": "Outro", "game": "magic"})

        self.assertEqual(response.status_code, 200, response.text)
        kwargs = mock_service.save_my_decklist.call_args.kwargs
        self.assertEqual(
            (kwargs["cards"], kwargs["name"], kwargs["saved_at"]), (None, "Outro", None)
        )
        self.assertNotIn("game", kwargs)

    @patch(SERVICE)
    def test_put_my_decklist_refuses_a_bad_body(self, mock_service_cls):
        """The rules of the decklist of a registration hold here: qty 1-99, https
        or our own picture address, 200 items, the stamp, and a 1-60 name"""
        broken = {
            "qty below 1": {"cards": [{**CARD_BODY, "qty": 0}]},
            "qty above 99": {"cards": [{**CARD_BODY, "qty": 100}]},
            "unknown section": {"cards": [{**CARD_BODY, "section": "deck"}]},
            "http imageUrl": {"cards": [{**CARD_BODY, "imageUrl": "http://a.com/a.jpg"}]},
            "javascript imageUrl": {"cards": [{**CARD_BODY, "imageUrl": "javascript:alert(1)"}]},
            "201 items": {"cards": [CARD_BODY] * 201},
            "negative savedAt": {"savedAt": -1},
            "blank name": {"name": "  "},
            "long name": {"name": "x" * 61},
        }

        for case, body in broken.items():
            with self.subTest(case=case):
                self.assertEqual(self.client.put(f"{URL}/7", json=body).status_code, 422)

        mock_service_cls.assert_not_called()

    @patch(SERVICE)
    def test_put_my_decklist_takes_our_own_picture_address(self, mock_service_cls):
        """The address the list was answered with comes back and is accepted"""
        service_mock(mock_service_cls, save_my_decklist=_decklist())
        card = {**CARD_BODY, "imageUrl": "/cards/yugioh/89631139/image"}

        response = self.client.put(f"{URL}/7", json={"cards": [card] * 200})

        self.assertEqual(response.status_code, 200, response.text)

    @patch(SERVICE)
    def test_put_my_decklist_refusals(self, mock_service_cls):
        """A section the game has not is a 422; a name taken is a 409 with its reason"""
        service_mock(
            mock_service_cls,
            save_my_decklist=UnprocessableException("A pokemon deck has no side section."),
        )
        self.assertEqual(self.client.put(f"{URL}/7", json={"cards": []}).status_code, 422)

        service_mock(
            mock_service_cls,
            save_my_decklist=ConflictException("Taken.", reason="decklist_name_taken"),
        )
        response = self.client.put(f"{URL}/7", json={"name": "A"})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["resultData"]["reason"], "decklist_name_taken")

    @patch(SERVICE)
    def test_duplicate_my_decklist_success(self, mock_service_cls):
        """POST duplicate answers 201 with the copy"""
        copy = _decklist(id=8, name="Dragões (cópia)")
        mock_service = service_mock(mock_service_cls, duplicate_my_decklist=copy)

        response = self.client.post(f"{URL}/7/duplicate")

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json(), {**DECKLIST_BODY, "id": 8, "name": "Dragões (cópia)"})
        mock_service.duplicate_my_decklist.assert_called_once_with(LOGGED_USER, decklist_id=7)

    @patch(SERVICE)
    def test_delete_my_decklist_success(self, mock_service_cls):
        """DELETE answers 204 with no body"""
        mock_service = service_mock(mock_service_cls, delete_my_decklist=None)

        response = self.client.delete(f"{URL}/7")

        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.content, b"")
        mock_service.delete_my_decklist.assert_called_once_with(LOGGED_USER, decklist_id=7)
