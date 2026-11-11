"""
@module: test_registration_controller
"""

from datetime import datetime
from unittest.mock import ANY, patch

from fastapi import BackgroundTasks
from api.validation.user_auth import get_current_user
from application.domain.enums.decklist_section import DecklistSection
from application.domain.enums.registration_status import RegistrationStatus
from application.domain.models.decklist import Decklist, DecklistCard
from application.domain.models.player import Player
from application.domain.models.registration import Registration
from application.domain.models.user import User
from main import app
from utils.exceptions.common_exceptions import (
    ConflictException,
    ExternalServiceException,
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


def _registration(**overrides) -> Registration:
    """Build the registration the service is expected to answer with."""
    data = {
        "id": 50,
        "player": Player(id=40, user_id=1, name="Gilson", email="gilson@email.com"),
        "tournament_id": 30,
        "status": RegistrationStatus.CONFIRMED,
        "registered_at": datetime(2099, 9, 1, 10),
    }
    data.update(overrides)
    return Registration(**data)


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
DECKLIST_URL = "/tournaments/30/registrations/me/decklist"


def _decklist(**overrides) -> Decklist:
    """Build the decklist the service is expected to answer with."""
    data = {
        "registration_id": 50,
        "cards": [CARD],
        "submitted_at": None,
        "updated_at": datetime(2099, 9, 2, 10),
    }
    data.update(overrides)
    return Decklist(**data)


class TestRegistrationController(ApiTestCase):
    """Test class for the player side of registrations"""

    overrides = {get_current_user: lambda: LOGGED_USER}

    def _call_every_route(self, headers: dict = None) -> list:
        """Hit every player route once and collect the responses."""
        return [
            self.client.post("/tournaments/30/registrations", headers=headers),
            self.client.get("/tournaments/30/registrations/me", headers=headers),
            self.client.delete("/tournaments/30/registrations/me", headers=headers),
            self.client.post("/tournaments/30/registrations/me/accept", headers=headers),
            self.client.post("/tournaments/30/registrations/me/decline", headers=headers),
            self.client.post("/tournaments/30/registrations/me/checkout", headers=headers),
            self.client.get("/tournaments/30/registrations/me/decklist", headers=headers),
            self.client.put(
                "/tournaments/30/registrations/me/decklist",
                json={"cards": []},
                headers=headers,
            ),
            self.client.post(
                "/tournaments/30/registrations/me/decklist/submit", headers=headers
            ),
        ]

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_every_route_requires_a_token(self, mock_service_cls):
        """Without the Authorization header every route answers 401"""
        app.dependency_overrides.clear()

        responses = self._call_every_route()

        self.assertEqual([r.status_code for r in responses], [401] * 9)
        mock_service_cls.assert_not_called()

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_every_route_refuses_an_invalid_token(self, mock_service_cls):
        """A forged or expired token answers 401 on every route"""
        app.dependency_overrides.clear()

        responses = self._call_every_route(headers={"Authorization": "Bearer forged.token"})

        self.assertEqual([r.status_code for r in responses], [401] * 9)
        mock_service_cls.assert_not_called()

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_post_registration_success(self, mock_service_cls):
        """POST answers 201 with the registration of the logged-in user"""
        mock_service = service_mock(mock_service_cls, register=_registration())

        response = self.client.post("/tournaments/30/registrations")

        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(body["id"], 50)
        self.assertEqual(body["tournamentId"], 30)
        self.assertEqual(body["playerId"], 40)
        self.assertEqual(body["status"], "confirmed")
        mock_service.register.assert_called_once_with(
            LOGGED_USER, tournament_id=30, accept_waitlist_rules=False
        )

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_post_registration_passes_the_acceptance_of_the_queue_rules(self, mock_service_cls):
        """The body is optional; acceptWaitlistRules true reaches the service, anything else is
        false"""
        mock_service = service_mock(mock_service_cls, register=_registration())

        for body, accepted in (
            ({"acceptWaitlistRules": True}, True),
            ({"acceptWaitlistRules": False}, False),
            ({}, False),
        ):
            with self.subTest(body=body):
                response = self.client.post("/tournaments/30/registrations", json=body)

                self.assertEqual(response.status_code, 201)
                self.assertEqual(
                    mock_service.register.call_args.kwargs["accept_waitlist_rules"], accepted
                )

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_post_registration_to_the_queue_without_the_rules_answers_409(self, mock_service_cls):
        """The refusal of the service reaches the screen with its sentence"""
        service_mock(
            mock_service_cls,
            register=ConflictException(
                "Para entrar na fila de espera, leia e aceite as regras da fila.",
                reason="waitlist_rules_required",
            ),
        )

        response = self.client.post("/tournaments/30/registrations")

        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            response.json()["resultData"]["description"],
            "Para entrar na fila de espera, leia e aceite as regras da fila.",
        )
        self.assertEqual(response.json()["resultData"]["reason"], "waitlist_rules_required")

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_post_registration_on_the_waitlist(self, mock_service_cls):
        """A full tournament with a queue answers the waitlisted registration"""
        service_mock(mock_service_cls, register=_registration(status=RegistrationStatus.WAITLISTED))

        response = self.client.post("/tournaments/30/registrations")

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["status"], "waitlisted")

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_post_registration_when_full(self, mock_service_cls):
        """A full tournament without a queue answers 409"""
        service_mock(
            mock_service_cls,
            register=ConflictException("This tournament is full and does not keep a waitlist."),
        )

        response = self.client.post("/tournaments/30/registrations")

        self.assertEqual(response.status_code, 409)
        self.assertIn("waitlist", response.json()["resultData"]["description"])

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_post_registration_of_an_organizer(self, mock_service_cls):
        """An organizer account answers 403"""
        service_mock(
            mock_service_cls,
            register=ForbiddenException("An organizer account cannot sign up as a player."),
        )

        response = self.client.post("/tournaments/30/registrations")

        self.assertEqual(response.status_code, 403)

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_get_my_registration_success(self, mock_service_cls):
        """GET answers the registration of the logged-in user in that tournament"""
        mock_service = service_mock(mock_service_cls, get_my_registration=_registration())

        response = self.client.get("/tournaments/30/registrations/me")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["id"], 50)
        self.assertEqual(body["tournamentId"], 30)
        self.assertEqual(body["playerId"], 40)
        self.assertEqual(body["status"], "confirmed")
        self.assertEqual(body["registeredAt"], "2099-09-01T10:00:00")
        self.assertIsNone(body["heldUntil"])
        mock_service.get_my_registration.assert_called_once_with(
            LOGGED_USER, tournament_id=30
        )

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_get_my_registration_holding_a_seat(self, mock_service_cls):
        """A held seat answers with the deadline the player has to confirm it"""
        service_mock(
            mock_service_cls,
            get_my_registration=_registration(
                status=RegistrationStatus.HELD, held_until=datetime(2099, 9, 1, 10, 15)
            ),
        )

        response = self.client.get("/tournaments/30/registrations/me")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "held")
        self.assertEqual(response.json()["heldUntil"], "2099-09-01T10:15:00")

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_get_my_registration_without_one(self, mock_service_cls):
        """A user who never signed up answers 404, which the screen expects"""
        service_mock(
            mock_service_cls,
            get_my_registration=NotFoundException("Registration not found."),
        )

        response = self.client.get("/tournaments/30/registrations/me")

        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            response.json()["resultData"]["description"], "Registration not found."
        )

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_delete_my_registration_success(self, mock_service_cls):
        """DELETE answers 204 and hands the background queue to the service"""
        mock_service = service_mock(mock_service_cls)

        response = self.client.delete("/tournaments/30/registrations/me")

        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.content, b"")
        called = mock_service.cancel_own_registration.call_args
        self.assertEqual(called.args, (LOGGED_USER,))
        self.assertEqual(called.kwargs["tournament_id"], 30)
        # The waitlist is mailed after the response, never during it.
        self.assertIsInstance(called.kwargs["tasks"], BackgroundTasks)

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_delete_my_registration_without_one(self, mock_service_cls):
        """A user who never signed up answers 404"""
        service_mock(
            mock_service_cls,
            cancel_own_registration=NotFoundException("Registration not found."),
        )

        response = self.client.delete("/tournaments/30/registrations/me")

        self.assertEqual(response.status_code, 404)

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_the_claim_route_is_gone(self, mock_service_cls):
        """Nobody takes a seat by themselves any more: the old route answers 404/405"""
        response = self.client.post("/tournaments/30/registrations/me/claim")

        self.assertIn(response.status_code, (404, 405))
        mock_service_cls.assert_not_called()

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_accept_seat_success(self, mock_service_cls):
        """Accepting answers 200 with the registration that now holds the seat"""
        mock_service = service_mock(
            mock_service_cls, accept_seat=_registration(status=RegistrationStatus.CONFIRMED)
        )

        response = self.client.post("/tournaments/30/registrations/me/accept")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "confirmed")
        self.assertIsNone(body["heldUntil"])
        mock_service.accept_seat.assert_called_once_with(LOGGED_USER, tournament_id=30)

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_accept_seat_refused_answers_409_with_the_message_as_it_comes(self, mock_service_cls):
        """Past the deadline, in a paid tournament or without an offer: 409 and the sentence"""
        service_mock(
            mock_service_cls,
            accept_seat=ConflictException(
                "O prazo para aceitar a vaga terminou e você saiu da fila."
            ),
        )

        response = self.client.post("/tournaments/30/registrations/me/accept")

        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            response.json()["resultData"]["description"],
            "O prazo para aceitar a vaga terminou e você saiu da fila.",
        )

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_decline_seat_success(self, mock_service_cls):
        """Declining answers 204 and hands the background queue to the service"""
        mock_service = service_mock(mock_service_cls)

        response = self.client.post("/tournaments/30/registrations/me/decline")

        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.content, b"")
        called = mock_service.decline_seat.call_args
        self.assertEqual(called.args, (LOGGED_USER,))
        self.assertEqual(called.kwargs["tournament_id"], 30)
        # The next player is mailed after the response, never during it.
        self.assertIsInstance(called.kwargs["tasks"], BackgroundTasks)

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_decline_seat_without_an_offer(self, mock_service_cls):
        """Any other status answers 409"""
        service_mock(
            mock_service_cls,
            decline_seat=ConflictException("Não há vaga oferecida para você neste torneio."),
        )

        response = self.client.post("/tournaments/30/registrations/me/decline")

        self.assertEqual(response.status_code, 409)

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_the_registration_answers_its_place_in_the_queue(self, mock_service_cls):
        """waitlistPosition is on GET .../me and on the answer of the sign-up, null otherwise"""
        service_mock(
            mock_service_cls,
            get_my_registration=_registration(
                status=RegistrationStatus.WAITLISTED, waitlist_position=3
            ),
            register=_registration(status=RegistrationStatus.WAITLISTED, waitlist_position=1),
        )

        got = self.client.get("/tournaments/30/registrations/me").json()
        signed = self.client.post("/tournaments/30/registrations").json()

        self.assertEqual(got["waitlistPosition"], 3)
        self.assertEqual(signed["waitlistPosition"], 1)

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_a_registration_that_is_not_waitlisted_has_no_position(self, mock_service_cls):
        """The key is there and null"""
        service_mock(mock_service_cls, get_my_registration=_registration())

        body = self.client.get("/tournaments/30/registrations/me").json()

        self.assertIn("waitlistPosition", body)
        self.assertIsNone(body["waitlistPosition"])

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_post_my_checkout_success(self, mock_service_cls):
        """Opening the checkout answers the url the screen sends the player to"""
        mock_service = service_mock(
            mock_service_cls, create_checkout="https://mercadopago.test/checkout"
        )

        response = self.client.post("/tournaments/30/registrations/me/checkout")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"checkoutUrl": "https://mercadopago.test/checkout"})
        mock_service.create_checkout.assert_called_once_with(LOGGED_USER, tournament_id=30)

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_post_my_checkout_after_the_hold_expired(self, mock_service_cls):
        """An expired hold answers 409"""
        service_mock(
            mock_service_cls,
            create_checkout=ConflictException(
                "The hold expired and you are back on the waitlist."
            ),
        )

        response = self.client.post("/tournaments/30/registrations/me/checkout")

        self.assertEqual(response.status_code, 409)

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_post_my_checkout_without_a_payment_account(self, mock_service_cls):
        """A store with no Mercado Pago account answers 409 with its reason"""
        service_mock(
            mock_service_cls,
            create_checkout=ConflictException(
                "This store has no Mercado Pago account connected.",
                reason="payment_account_missing",
            ),
        )

        response = self.client.post("/tournaments/30/registrations/me/checkout")

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["resultData"]["reason"], "payment_account_missing")

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_post_my_checkout_with_a_payment_in_review(self, mock_service_cls):
        """A payment made in time and still being confirmed answers 409 with its reason, so
        the screen does not read it as a lost deadline"""
        service_mock(
            mock_service_cls,
            create_checkout=ConflictException(
                "Seu pagamento ainda está sendo confirmado; a vaga fica reservada até ele ser "
                "resolvido.",
                reason="payment_under_review",
            ),
        )

        response = self.client.post("/tournaments/30/registrations/me/checkout")

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["resultData"]["reason"], "payment_under_review")
        self.assertIn("sendo confirmado", response.json()["resultData"]["description"])

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_post_my_checkout_gateway_unavailable(self, mock_service_cls):
        """A gateway outage answers 503"""
        service_mock(
            mock_service_cls,
            create_checkout=ExternalServiceException(
                "The payment gateway is unavailable. Try again later."
            ),
        )

        response = self.client.post("/tournaments/30/registrations/me/checkout")

        self.assertEqual(response.status_code, 503)

    def test_the_simulated_confirm_route_is_gone(self):
        """The route that confirmed a paid seat without a payment no longer exists"""
        response = self.client.post("/tournaments/30/registrations/me/confirm")

        self.assertEqual(response.status_code, 404)

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_get_my_decklist_success(self, mock_service_cls):
        """GET answers the list with the camelCase names the screen reads"""
        mock_service = service_mock(mock_service_cls, get_my_decklist=_decklist())

        response = self.client.get(DECKLIST_URL)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "registrationId": 50,
                "cards": [CARD_BODY],
                "submittedAt": None,
                "updatedAt": "2099-09-02T10:00:00",
            },
        )
        mock_service.get_my_decklist.assert_called_once_with(LOGGED_USER, tournament_id=30)

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_submit_my_decklist_refusals_carry_their_reason(self, mock_service_cls):
        """The deadline and the small Main reach the screen as 409 with a reason,
        and the small Main with the numbers the sentence needs"""
        for reason, details in (
            ("decklist_closed", None),
            ("decklist_too_small", {"minimum": 60, "current": 52}),
        ):
            with self.subTest(reason=reason):
                service_mock(
                    mock_service_cls,
                    submit_my_decklist=ConflictException(
                        "Refused.", reason=reason, details=details
                    ),
                )

                response = self.client.post(f"{DECKLIST_URL}/submit")

                self.assertEqual(response.status_code, 409)
                self.assertEqual(response.json()["resultData"]["reason"], reason)
                self.assertEqual(response.json()["resultData"].get("details"), details)

    @patch("api.controllers.registration_controller.RegistrationsService")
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
            DECKLIST_URL, json={"cards": [{**CARD_BODY, "oracleName": "tavern swindler"}]}
        )
        old = self.client.put(DECKLIST_URL, json={"cards": [old_body]})
        read = self.client.get(DECKLIST_URL)

        self.assertEqual((sent.status_code, old.status_code), (200, 200))
        self.assertEqual(
            [call.kwargs["cards"] for call in mock_service.save_my_decklist.call_args_list],
            [[named], [CARD]],
        )
        self.assertEqual(read.json()["cards"][0]["oracleName"], "tavern swindler")

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_an_oracle_name_with_a_control_character_or_over_200_is_422(self, mock_service_cls):
        """The same plain text as the name"""
        service_mock(mock_service_cls, save_my_decklist=_decklist())

        for value in ("tavern\u0000swindler", "x" * 201):
            with self.subTest(length=len(value)):
                response = self.client.put(
                    DECKLIST_URL, json={"cards": [{**CARD_BODY, "oracleName": value}]}
                )

                self.assertEqual(response.status_code, 422)

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_put_my_decklist_success(self, mock_service_cls):
        """PUT hands the cards to the service as domain cards"""
        mock_service = service_mock(mock_service_cls, save_my_decklist=_decklist())

        response = self.client.put(DECKLIST_URL, json={"cards": [CARD_BODY]})

        self.assertEqual(response.status_code, 200)
        mock_service.save_my_decklist.assert_called_once_with(
            LOGGED_USER, tournament_id=30, cards=[CARD], saved_at=None, tasks=ANY
        )
        # The queue FastAPI hands the route, so the downloads run after the response.
        self.assertIsInstance(
            mock_service.save_my_decklist.call_args.kwargs["tasks"], BackgroundTasks
        )

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_put_my_decklist_takes_a_card_with_no_picture(self, mock_service_cls):
        """C2: the server answers "" for a card it has no picture of, and the screen
        sends the list back as it read it: the empty address is valid"""
        service = service_mock(mock_service_cls, save_my_decklist=_decklist())

        response = self.client.put(DECKLIST_URL, json={"cards": [{**CARD_BODY, "imageUrl": ""}]})

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(service.save_my_decklist.call_args.kwargs["cards"][0].image_url, "")

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_put_my_decklist_refuses_a_malformed_card(self, mock_service_cls):
        """Each card is checked at the boundary: 422 and the service is never built"""
        broken = {
            "qty below 1": {**CARD_BODY, "qty": 0},
            "qty above 99": {**CARD_BODY, "qty": 100},
            "unknown section": {**CARD_BODY, "section": "deck"},
            "no apiId": {k: v for k, v in CARD_BODY.items() if k != "apiId"},
            "empty name": {**CARD_BODY, "name": ""},
            "no imageUrl": {k: v for k, v in CARD_BODY.items() if k != "imageUrl"},
            "javascript imageUrl": {**CARD_BODY, "imageUrl": "javascript:alert(1)"},
            "http imageUrl": {**CARD_BODY, "imageUrl": "http://images.ygoprodeck.com/a.jpg"},
            "data imageUrl": {**CARD_BODY, "imageUrl": "data:image/png;base64,AAAA"},
            "bare scheme imageUrl": {**CARD_BODY, "imageUrl": "https://"},
            "spaced imageUrl": {**CARD_BODY, "imageUrl": " https://images.ygoprodeck.com/a.jpg"},
            "NUL in the name": {**CARD_BODY, "name": "Blue\u0000Eyes"},
            "control in the apiId": {**CARD_BODY, "apiId": "8963\u001b1139"},
        }

        for case, card in broken.items():
            with self.subTest(case=case):
                response = self.client.put(DECKLIST_URL, json={"cards": [card]})

                self.assertEqual(response.status_code, 422)

        self.assertEqual(self.client.put(DECKLIST_URL, json={}).status_code, 422)
        # A lone surrogate, as a client escapes it in the JSON.
        surrogate = self.client.put(
            DECKLIST_URL,
            content=(
                b'{"cards": [{"apiId": "1", "name": "Blue\\ud800Eyes", '
                b'"imageUrl": "https://a.com/a.jpg", "section": "main", "qty": 1}]}'
            ),
            headers={"content-type": "application/json"},
        )
        self.assertEqual(surrogate.status_code, 422, surrogate.text)
        mock_service_cls.assert_not_called()

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_put_my_decklist_hands_saved_at_over(self, mock_service_cls):
        """savedAt, the browser clock of the change, reaches the service"""
        mock_service = service_mock(mock_service_cls, save_my_decklist=_decklist())

        response = self.client.put(
            DECKLIST_URL, json={"cards": [CARD_BODY], "savedAt": 1761235200123}
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            mock_service.save_my_decklist.call_args.kwargs["saved_at"], 1761235200123
        )

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_put_my_decklist_refuses_a_bad_saved_at(self, mock_service_cls):
        """A negative, non-integer or over 2^53 savedAt is a 422"""
        for saved_at in (-1, "ontem", 1.5, 2**53 + 1):
            with self.subTest(saved_at=saved_at):
                response = self.client.put(
                    DECKLIST_URL, json={"cards": [CARD_BODY], "savedAt": saved_at}
                )
                self.assertEqual(response.status_code, 422)

        mock_service_cls.assert_not_called()

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_put_my_decklist_takes_saved_at_up_to_2_53(self, mock_service_cls):
        """2^53 itself is still a number the browser holds exactly"""
        mock_service = service_mock(mock_service_cls, save_my_decklist=_decklist())

        response = self.client.put(
            DECKLIST_URL, json={"cards": [CARD_BODY], "savedAt": 2**53}
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(mock_service.save_my_decklist.call_args.kwargs["saved_at"], 2**53)

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_submit_ignores_saved_at(self, mock_service_cls):
        """The send does not take savedAt"""
        mock_service = service_mock(mock_service_cls, submit_my_decklist=_decklist())

        self.client.post(
            f"{DECKLIST_URL}/submit", json={"cards": [CARD_BODY], "savedAt": 200}
        )

        self.assertNotIn("saved_at", mock_service.submit_my_decklist.call_args.kwargs)

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_put_my_decklist_takes_up_to_99_copies(self, mock_service_cls):
        """There is no limit of 3 any more: 4 and 99 copies go through"""
        mock_service = service_mock(mock_service_cls, save_my_decklist=_decklist())

        for qty in (4, 99):
            with self.subTest(qty=qty):
                response = self.client.put(
                    DECKLIST_URL, json={"cards": [{**CARD_BODY, "qty": qty}]}
                )

                self.assertEqual(response.status_code, 200, response.text)
                sent = mock_service.save_my_decklist.call_args.kwargs["cards"]
                self.assertEqual(sent[0].qty, qty)

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_decklist_in_a_section_the_game_has_not(self, mock_service_cls):
        """The refusal of the service for a foreign section answers 422, on the
        save and on the send"""
        refusal = UnprocessableException("A magic deck has no extra section.")
        service_mock(mock_service_cls, save_my_decklist=refusal, submit_my_decklist=refusal)

        saved = self.client.put(DECKLIST_URL, json={"cards": [CARD_BODY]})
        sent = self.client.post(f"{DECKLIST_URL}/submit", json={"cards": [CARD_BODY]})

        self.assertEqual(saved.status_code, 422)
        self.assertEqual(sent.status_code, 422)

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_put_my_decklist_takes_our_own_image_address(self, mock_service_cls):
        """The address the list was answered with comes back and is accepted,
        but only our address of that very card"""
        service_mock(mock_service_cls, save_my_decklist=_decklist())
        api_id = CARD_BODY["apiId"]
        own = {**CARD_BODY, "imageUrl": f"/cards/yugioh/{api_id}/image"}
        other = {**CARD_BODY, "imageUrl": "/cards/yugioh/1/image"}
        bare = {**CARD_BODY, "imageUrl": f"/cards/yugioh/{api_id}"}

        self.assertEqual(self.client.put(DECKLIST_URL, json={"cards": [own]}).status_code, 200)
        for card in (other, bare):
            with self.subTest(image_url=card["imageUrl"]):
                response = self.client.put(DECKLIST_URL, json={"cards": [card]})
                self.assertEqual(response.status_code, 422)

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_put_my_decklist_takes_an_https_image(self, mock_service_cls):
        """An https address goes through as it was sent, whatever the case of
        the scheme"""
        mock_service = service_mock(mock_service_cls, save_my_decklist=_decklist())
        url = "HTTPS://images.ygoprodeck.com/images/cards/89631139.jpg"

        response = self.client.put(DECKLIST_URL, json={"cards": [{**CARD_BODY, "imageUrl": url}]})

        self.assertEqual(response.status_code, 200, response.text)
        sent = mock_service.save_my_decklist.call_args.kwargs["cards"]
        self.assertEqual(sent[0].image_url, url)

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_put_my_decklist_caps_the_list(self, mock_service_cls):
        """200 items go through, 201 are refused before reaching the service"""
        service_mock(mock_service_cls, save_my_decklist=_decklist())

        at_cap = self.client.put(DECKLIST_URL, json={"cards": [CARD_BODY] * 200})
        over_cap = self.client.put(DECKLIST_URL, json={"cards": [CARD_BODY] * 201})

        self.assertEqual(at_cap.status_code, 200)
        self.assertEqual(over_cap.status_code, 422)
        self.assertEqual(mock_service_cls.call_count, 1)

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_submit_my_decklist_with_the_cards(self, mock_service_cls):
        """POST submit sends the cards of the body and answers the sent date"""
        mock_service = service_mock(
            mock_service_cls,
            submit_my_decklist=_decklist(submitted_at=datetime(2099, 9, 2, 10)),
        )

        response = self.client.post(f"{DECKLIST_URL}/submit", json={"cards": [CARD_BODY]})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["submittedAt"], "2099-09-02T10:00:00")
        mock_service.submit_my_decklist.assert_called_once_with(
            LOGGED_USER, tournament_id=30, cards=[CARD], tasks=ANY
        )
        # The queue FastAPI hands the route, so the downloads run after the response.
        self.assertIsInstance(
            mock_service.submit_my_decklist.call_args.kwargs["tasks"], BackgroundTasks
        )

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_submit_my_decklist_without_a_body(self, mock_service_cls):
        """No body sends the stored draft"""
        mock_service = service_mock(mock_service_cls, submit_my_decklist=_decklist())

        response = self.client.post(f"{DECKLIST_URL}/submit")

        self.assertEqual(response.status_code, 200)
        mock_service.submit_my_decklist.assert_called_once_with(
            LOGGED_USER, tournament_id=30, cards=None, tasks=ANY
        )
        # The queue FastAPI hands the route, so the downloads run after the response.
        self.assertIsInstance(
            mock_service.submit_my_decklist.call_args.kwargs["tasks"], BackgroundTasks
        )

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_submit_my_decklist_without_a_registration(self, mock_service_cls):
        """A user who never signed up answers 404"""
        service_mock(
            mock_service_cls,
            submit_my_decklist=NotFoundException("Registration not found."),
        )

        response = self.client.post(f"{DECKLIST_URL}/submit", json={"cards": []})

        self.assertEqual(response.status_code, 404)
