"""
@module: test_organizer_registration_controller
"""

from datetime import datetime
from unittest.mock import patch

from fastapi import BackgroundTasks

from api.schemas.registration_request_schemas import MAX_BATCH_CHECK_IN
from api.validation.organizer_auth import get_current_organizer
from api.validation.user_auth import get_current_user
from application.domain.enums.decklist_section import DecklistSection
from application.domain.enums.registration_status import RegistrationStatus
from application.domain.models.decklist import Decklist, DecklistCard
from application.domain.models.organizer import Organizer
from application.domain.models.player import Player
from application.domain.models.registration import BatchCheckIn, Registration
from application.domain.models.user import User
from main import app
from utils.exceptions.common_exceptions import (
    ConflictException,
    ForbiddenException,
    NotFoundException,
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

LOGGED_ORGANIZER = Organizer(
    id=7, user_id=1, name="Loja Ferro", email="matheus@example.com"
)


def _registration(**overrides) -> Registration:
    """Build the registration the service is expected to answer with."""
    data = {
        "id": 50,
        "player": Player(
            id=40,
            user_id=2,
            name="Gilson",
            email="gilson@email.com",
            phone="555199999999",
        ),
        "tournament_id": 30,
        "status": RegistrationStatus.CONFIRMED,
        "registered_at": datetime(2099, 9, 1, 10),
    }
    data.update(overrides)
    return Registration(**data)


class TestOrganizerRegistrationController(ApiTestCase):
    """Test class for the organizer side of registrations"""

    overrides = {get_current_organizer: lambda: LOGGED_ORGANIZER}

    def _call_every_route(self, headers: dict = None) -> list:
        """Hit every organizer route once and collect the responses."""
        return [
            self.client.get(
                "/organizers/me/tournaments/30/registrations", headers=headers
            ),
            self.client.patch(
                "/organizers/me/tournaments/30/registrations/50",
                json={"status": "checked_in"},
                headers=headers,
            ),
            self.client.get(
                "/organizers/me/tournaments/30/registrations/50/decklist", headers=headers
            ),
        ]

    @patch("api.controllers.organizer_registration_controller.RegistrationsService")
    def test_every_route_requires_a_token(self, mock_service_cls):
        """Without the Authorization header every route answers 401"""
        app.dependency_overrides.clear()

        responses = self._call_every_route()

        self.assertEqual([r.status_code for r in responses], [401] * 3)
        mock_service_cls.assert_not_called()

    @patch("api.validation.organizer_auth.OrganizersService")
    @patch("api.controllers.organizer_registration_controller.RegistrationsService")
    def test_every_route_refuses_a_plain_player(self, mock_service_cls, mock_organizers_cls):
        """A logged-in user without an organizer profile answers 403 on every route"""
        app.dependency_overrides.clear()
        app.dependency_overrides[get_current_user] = lambda: LOGGED_USER
        mock_organizers_cls.return_value.require_profile.side_effect = ForbiddenException(
            "This account is not an organizer."
        )

        responses = self._call_every_route()

        self.assertEqual([r.status_code for r in responses], [403] * 3)
        mock_service_cls.assert_not_called()

    @patch("api.controllers.organizer_registration_controller.RegistrationsService")
    def test_get_tournament_registrations_success(self, mock_service_cls):
        """GET answers the registrations with the contact data of the players"""
        mock_service = service_mock(
            mock_service_cls,
            list_tournament_registrations=[_registration()],
        )

        response = self.client.get("/organizers/me/tournaments/30/registrations")

        self.assertEqual(response.status_code, 200)
        body = response.json()[0]
        self.assertEqual(body["id"], 50)
        self.assertEqual(body["playerId"], 40)
        self.assertEqual(body["playerName"], "Gilson")
        self.assertEqual(body["playerEmail"], "gilson@email.com")
        self.assertEqual(body["playerPhone"], "555199999999")
        mock_service.list_tournament_registrations.assert_called_once_with(
            LOGGED_ORGANIZER, tournament_id=30, status=None
        )

    @patch("api.controllers.organizer_registration_controller.RegistrationsService")
    def test_the_list_says_when_each_decklist_was_sent(self, mock_service_cls):
        """decklistSubmittedAt on every row, null for whoever did not send one"""
        service_mock(
            mock_service_cls,
            list_tournament_registrations=[
                _registration(decklist_submitted_at=datetime(2099, 9, 2, 10)),
                _registration(id=51),
            ],
        )

        body = self.client.get("/organizers/me/tournaments/30/registrations").json()

        self.assertEqual(
            [row["decklistSubmittedAt"] for row in body], ["2099-09-02T10:00:00", None]
        )

    @patch("api.controllers.organizer_registration_controller.RegistrationsService")
    def test_get_tournament_decklist_success(self, mock_service_cls):
        """The sent list, in the shape of the player's own route"""
        mock_service = service_mock(
            mock_service_cls,
            get_tournament_decklist=Decklist(
                registration_id=50,
                cards=[
                    DecklistCard(
                        api_id="89631139",
                        name="Blue-Eyes White Dragon",
                        image_url="https://images.ygoprodeck.com/images/cards/89631139.jpg",
                        section=DecklistSection.MAIN,
                        qty=3,
                    )
                ],
                submitted_at=datetime(2099, 9, 2, 10),
                updated_at=datetime(2099, 9, 2, 10),
            ),
        )

        response = self.client.get("/organizers/me/tournaments/30/registrations/50/decklist")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "registrationId": 50,
                "cards": [
                    {
                        "apiId": "89631139",
                        "name": "Blue-Eyes White Dragon",
                        "imageUrl": "https://images.ygoprodeck.com/images/cards/89631139.jpg",
                        "section": "main",
                        "qty": 3,
                        "oracleName": None,
                    }
                ],
                "submittedAt": "2099-09-02T10:00:00",
                "updatedAt": "2099-09-02T10:00:00",
            },
        )
        mock_service.get_tournament_decklist.assert_called_once_with(
            LOGGED_ORGANIZER, tournament_id=30, registration_id=50
        )

    @patch("api.controllers.organizer_registration_controller.RegistrationsService")
    def test_get_tournament_decklist_not_sent(self, mock_service_cls):
        """A draft answers 404 with its own reason; a stranger, a plain 404"""
        for refusal, reason in (
            (NotFoundException("No decklist was sent.", reason="decklist_not_sent"),
             "decklist_not_sent"),
            (NotFoundException("Registration not found."), None),
        ):
            with self.subTest(reason=reason):
                service_mock(mock_service_cls, get_tournament_decklist=refusal)

                response = self.client.get(
                    "/organizers/me/tournaments/30/registrations/50/decklist"
                )

                self.assertEqual(response.status_code, 404)
                self.assertEqual(response.json()["resultData"].get("reason"), reason)

    @patch("api.controllers.organizer_registration_controller.RegistrationsService")
    def test_get_tournament_registrations_filtered_by_status(self, mock_service_cls):
        """The status filter reaches the service already typed"""
        mock_service = service_mock(mock_service_cls, list_tournament_registrations=[])

        response = self.client.get(
            "/organizers/me/tournaments/30/registrations?status=waitlisted"
        )

        self.assertEqual(response.status_code, 200)
        mock_service.list_tournament_registrations.assert_called_once_with(
            LOGGED_ORGANIZER, tournament_id=30, status=RegistrationStatus.WAITLISTED
        )

    @patch("api.controllers.organizer_registration_controller.RegistrationsService")
    def test_the_list_prints_the_ranking_of_each_player(self, mock_service_cls):
        """The screen has a RANKING column, and it reads "#41 geral": the
        place the player holds in the public ranking and the points behind it
        travel with every row of the list, so the organizer can see who is
        turning up before a single match is played."""
        service_mock(
            mock_service_cls,
            list_tournament_registrations=[
                _registration(
                    player=Player(id=40, user_id=2, name="Gilson", score=1200, position=41)
                )
            ],
        )

        body = self.client.get("/organizers/me/tournaments/30/registrations").json()[0]

        self.assertEqual(body["playerPosition"], 41)
        self.assertEqual(body["playerScore"], 1200)

    @patch("api.controllers.organizer_registration_controller.RegistrationsService")
    def test_a_player_who_never_scored_is_still_on_the_list(self, mock_service_cls):
        """Most of a field has never placed in anything, and they signed up
        all the same. The row is there with a null position, which the screen
        prints as "sem ranking" — leaving them out would mean an organizer
        counting heads against a list shorter than their tournament."""
        service_mock(
            mock_service_cls,
            list_tournament_registrations=[
                _registration(player=Player(id=40, user_id=2, name="Gilson"))
            ],
        )

        body = self.client.get("/organizers/me/tournaments/30/registrations").json()

        self.assertEqual(len(body), 1)
        self.assertEqual(body[0]["playerId"], 40)
        self.assertIsNone(body[0]["playerPosition"])
        self.assertEqual(body[0]["playerScore"], 0)

    def test_get_tournament_registrations_rejects_an_unknown_status(self):
        """A status outside the enum never reaches the service"""
        response = self.client.get(
            "/organizers/me/tournaments/30/registrations?status=whatever"
        )

        self.assertEqual(response.status_code, 422)

    @patch("api.controllers.organizer_registration_controller.RegistrationsService")
    def test_get_tournament_registrations_of_another_organizer(self, mock_service_cls):
        """A tournament of somebody else answers 404"""
        service_mock(
            mock_service_cls,
            list_tournament_registrations=NotFoundException("Tournament not found."),
        )

        response = self.client.get("/organizers/me/tournaments/30/registrations")

        self.assertEqual(response.status_code, 404)

    @patch("api.controllers.organizer_registration_controller.RegistrationsService")
    def test_patch_tournament_registration_checks_a_player_in(self, mock_service_cls):
        """PATCH with checked_in answers the registration and queues no email"""
        mock_service = service_mock(
            mock_service_cls,
            update_registration=_registration(status=RegistrationStatus.CHECKED_IN),
        )

        response = self.client.patch(
            "/organizers/me/tournaments/30/registrations/50",
            json={"status": "checked_in"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "checked_in")
        called = mock_service.update_registration.call_args
        self.assertEqual(called.args, (LOGGED_ORGANIZER,))
        self.assertEqual(called.kwargs["tournament_id"], 30)
        self.assertEqual(called.kwargs["registration_id"], 50)
        self.assertEqual(called.kwargs["status"], RegistrationStatus.CHECKED_IN)
        self.assertIsInstance(called.kwargs["tasks"], BackgroundTasks)

    @patch("api.controllers.organizer_registration_controller.RegistrationsService")
    def test_patch_tournament_registration_removes_a_player(self, mock_service_cls):
        """PATCH with cancelled takes the seat back"""
        service_mock(
            mock_service_cls,
            update_registration=_registration(status=RegistrationStatus.CANCELLED),
        )

        response = self.client.patch(
            "/organizers/me/tournaments/30/registrations/50",
            json={"status": "cancelled"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "cancelled")

    @patch("api.controllers.organizer_registration_controller.RegistrationsService")
    def test_patch_tournament_registration_with_a_player_status(self, mock_service_cls):
        """A status only the player reaches answers 422 before the service"""
        response = self.client.patch(
            "/organizers/me/tournaments/30/registrations/50",
            json={"status": "held"},
        )

        self.assertEqual(response.status_code, 422)
        mock_service_cls.assert_not_called()

    @patch("api.controllers.organizer_registration_controller.RegistrationsService")
    def test_patch_tournament_registration_not_confirmed_yet(self, mock_service_cls):
        """Checking a player in who is not confirmed answers 409"""
        service_mock(
            mock_service_cls,
            update_registration=ConflictException("Only a confirmed player can check in."),
        )

        response = self.client.patch(
            "/organizers/me/tournaments/30/registrations/50",
            json={"status": "checked_in"},
        )

        self.assertEqual(response.status_code, 409)

    @patch("api.controllers.organizer_registration_controller.RegistrationsService")
    def test_patch_tournament_registration_of_another_tournament(self, mock_service_cls):
        """A registration that is not part of the tournament answers 404"""
        service_mock(
            mock_service_cls,
            update_registration=NotFoundException("Registration not found."),
        )

        response = self.client.patch(
            "/organizers/me/tournaments/30/registrations/50",
            json={"status": "cancelled"},
        )

        self.assertEqual(response.status_code, 404)

class TestBatchCheckInController(ApiTestCase):
    """The route the player screen uses to wave a whole field in at once"""

    overrides = {get_current_organizer: lambda: LOGGED_ORGANIZER}

    def _post(self, body: dict):
        """Call the batch check-in route with this body."""
        return self.client.post(
            "/organizers/me/tournaments/30/registrations/check-in", json=body
        )

    @patch("api.controllers.organizer_registration_controller.RegistrationsService")
    def test_the_batch_answers_what_it_changed(self, mock_service_cls):
        """Two lists, because "it worked" and "it was already like that" are
        different answers: the screen redraws the rows this call moved and
        leaves the rest alone."""
        mock_service = service_mock(
            mock_service_cls,
            check_in_registrations=BatchCheckIn(
                checked_in=[_registration(status=RegistrationStatus.CHECKED_IN)],
                already_checked_in=[
                    _registration(id=51, status=RegistrationStatus.CHECKED_IN)
                ],
            ),
        )

        response = self._post({"registrationIds": [50, 51]})

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["checkedIn"][0]["id"], 50)
        self.assertEqual(response.json()["checkedIn"][0]["status"], "checked_in")
        self.assertEqual(response.json()["alreadyCheckedIn"], [51])
        called = mock_service.check_in_registrations.call_args
        self.assertEqual(called.args, (LOGGED_ORGANIZER,))
        self.assertEqual(called.kwargs["tournament_id"], 30)
        self.assertEqual(called.kwargs["registration_ids"], [50, 51])

    @patch("api.controllers.organizer_registration_controller.RegistrationsService")
    def test_an_empty_selection_is_refused_before_the_service(self, mock_service_cls):
        """Nothing to check in is a malformed request, not an empty success"""
        response = self._post({"registrationIds": []})

        self.assertEqual(response.status_code, 422)
        mock_service_cls.assert_not_called()

    @patch("api.controllers.organizer_registration_controller.RegistrationsService")
    def test_a_selection_past_the_cap_is_refused(self, mock_service_cls):
        """A batch is a screen full of names, not an import: the cap stops one
        request from writing an unbounded number of rows in one transaction"""
        response = self._post({"registrationIds": list(range(1, MAX_BATCH_CHECK_IN + 2))})

        self.assertEqual(response.status_code, 422)
        mock_service_cls.assert_not_called()

    @patch("api.controllers.organizer_registration_controller.RegistrationsService")
    def test_a_row_that_cannot_be_checked_in_answers_409(self, mock_service_cls):
        """All or nothing, and the refusal carries the identifier the screen
        switches on plus the rows in the way. Matching the English sentence
        would break the Portuguese screen on the next rewording."""
        service_mock(
            mock_service_cls,
            check_in_registrations=ConflictException(
                "1 of the 2 registrations cannot be checked in.",
                reason="registrations_not_confirmed",
                details={"refused": [{"registrationId": 51, "status": "cancelled"}]},
            ),
        )

        response = self._post({"registrationIds": [50, 51]})

        self.assertEqual(response.status_code, 409)
        result = response.json()["resultData"]
        self.assertEqual(result["reason"], "registrations_not_confirmed")
        self.assertEqual(result["details"]["refused"][0]["registrationId"], 51)

    @patch("api.controllers.organizer_registration_controller.RegistrationsService")
    def test_a_registration_of_another_tournament_answers_404(self, mock_service_cls):
        """Guessing registration ids does not reach another tournament"""
        service_mock(
            mock_service_cls,
            check_in_registrations=NotFoundException(
                "Registration(s) 999 are not part of this tournament."
            ),
        )

        response = self._post({"registrationIds": [999]})

        self.assertEqual(response.status_code, 404)

    @patch("api.controllers.organizer_registration_controller.RegistrationsService")
    def test_the_route_requires_a_token(self, mock_service_cls):
        """It writes to a tournament, so it is as private as the rest"""
        app.dependency_overrides.clear()

        response = self._post({"registrationIds": [50]})

        self.assertEqual(response.status_code, 401)
        mock_service_cls.assert_not_called()

    @patch("api.controllers.organizer_registration_controller.RegistrationsService")
    def test_an_ordinary_refusal_still_carries_no_reason(self, mock_service_cls):
        """The two new fields of resultData are left out of every refusal that
        does not set them, so an error answered before they existed looks
        exactly as it did."""
        service_mock(
            mock_service_cls,
            check_in_registrations=NotFoundException("Registration not found."),
        )

        response = self._post({"registrationIds": [50]})

        self.assertEqual(
            sorted(response.json()["resultData"]), ["code", "description", "responseId"]
        )
