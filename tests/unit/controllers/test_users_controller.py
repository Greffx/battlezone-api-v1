"""
@module: test_users_controller
"""
from unittest.mock import MagicMock

import pytest
from api.validation.user_auth import get_current_user
from application.domain.enums.account_type import AccountType
from application.domain.models.user import User
from main import app
from api.controllers import user_controller
from utils.exceptions.common_exceptions import UserException

from tests.unit.unit_support import ApiTestCase

@pytest.mark.usefixtures("activate_user")
class TestUsersController(ApiTestCase):
    """Test class for the users controller"""

    def setUp(self):
        super().setUp()
        self.mock_service = MagicMock()

        user_controller.UsersService = lambda: self.mock_service

        # The account comes off a fixture, which only exists once the class is
        # set up, so this one override cannot be a class attribute.
        self.logged_user = User.model_validate(self.activate_user)
        app.dependency_overrides[get_current_user] = lambda: self.logged_user

    def test_post_user_success(self):
        """Test POST /users returns 201 when user is created"""
        self.mock_service.create_user.return_value = None

        payload = {
            "username": "eduardo",
            "password": "12345678",
            "phone": "5551999999999",
            "email": "eduardo@example.com",
        }

        response = self.client.post("/users", json=payload)

        self.assertEqual(response.status_code, 201)
        self.mock_service.create_user.assert_called_once_with(
            username="eduardo",
            password="12345678",
            phone="5551999999999",
            email="eduardo@example.com",
            account_type=None,
        )

    def test_post_user_as_player_carries_the_account_type(self):
        """The choice made on the signup screen has to reach the service

        It is the whole point of the field: the screen offers "Jogador" or
        "Organizador", and until now the answer never left the browser.
        """
        self.mock_service.create_user.return_value = None

        payload = {
            "username": "eduardo",
            "password": "12345678",
            "phone": "5551999999999",
            "email": "eduardo@example.com",
            "accountType": "player",
        }

        response = self.client.post("/users", json=payload)

        self.assertEqual(response.status_code, 201)
        self.mock_service.create_user.assert_called_once_with(
            username="eduardo",
            password="12345678",
            phone="5551999999999",
            email="eduardo@example.com",
            account_type=AccountType.PLAYER,
        )

    def test_post_user_as_organizer_carries_the_account_type(self):
        """An organizer signup is told apart from a player signup at the door

        The two take different paths right after this: only one of them is
        born with a player profile.
        """
        self.mock_service.create_user.return_value = None

        payload = {
            "username": "eduardo",
            "password": "12345678",
            "phone": "5551999999999",
            "email": "eduardo@example.com",
            "accountType": "organizer",
        }

        response = self.client.post("/users", json=payload)

        self.assertEqual(response.status_code, 201)
        self.mock_service.create_user.assert_called_once_with(
            username="eduardo",
            password="12345678",
            phone="5551999999999",
            email="eduardo@example.com",
            account_type=AccountType.ORGANIZER,
        )

    def test_post_user_also_accepts_the_account_type_in_snake_case(self):
        """Both spellings are accepted, like every other body of the API

        The payloads travel in camelCase, and the schemas take snake_case too:
        a client written against either one has to work.
        """
        self.mock_service.create_user.return_value = None

        payload = {
            "username": "eduardo",
            "password": "12345678",
            "phone": "5551999999999",
            "email": "eduardo@example.com",
            "account_type": "player",
        }

        response = self.client.post("/users", json=payload)

        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            self.mock_service.create_user.call_args.kwargs["account_type"],
            AccountType.PLAYER,
        )

    def test_post_user_refuses_an_account_type_that_does_not_exist(self):
        """Only the two types the screen offers are accepted

        A typo answering 422 is what keeps a third kind of account from being
        invented by a client, which the rest of the platform has no idea
        what to do with.
        """
        payload = {
            "username": "eduardo",
            "password": "12345678",
            "phone": "5551999999999",
            "email": "eduardo@example.com",
            "accountType": "jogador",
        }

        response = self.client.post("/users", json=payload)

        self.assertEqual(response.status_code, 422)
        self.mock_service.create_user.assert_not_called()

    def test_post_user_failed(self):
        """Test POST /users returns 422 when request payload is invalid"""
        payload = {
            "username": "eduardo",
            "password": "123456",
            "phone": "5551999999999",
            "email": "eduardo@example.com",
        }

        response = self.client.post("/users", json=payload)

        self.assertEqual(response.status_code, 422)
        self.mock_service.create_user.assert_not_called()

    def test_verify_email_success(self):
        """Test GET /users/verify returns 200 when email verified"""
        self.mock_service.verify_user_email.return_value = True

        response = self.client.get("/users/verify", params={"token": "valid_token"})

        self.assertEqual(response.status_code, 200)
        self.mock_service.verify_user_email.assert_called_once_with("valid_token")

    def test_verify_email_failure(self):
        """Test GET /users/verify returns 500 when verification fails"""
        self.mock_service.verify_user_email.return_value = False

        response = self.client.get("/users/verify", params={"token": "invalid_token"})

        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json()["detail"], "Internal Server Error")
        self.mock_service.verify_user_email.assert_called_once_with("invalid_token")

    def test_delete_user_success(self):
        """DELETE /users/me returns 204"""
        self.mock_service.delete_user.return_value = None

        response = self.client.delete("/users/me")

        self.assertEqual(response.status_code, 204)
        self.mock_service.delete_user.assert_called_once_with(user=self.logged_user)

    def test_delete_user_error(self):
        """DELETE /users/me returns 400 when the service fails"""
        self.mock_service.delete_user.side_effect = UserException("User not found.")

        response = self.client.delete("/users/me")

        self.assertEqual(response.status_code, 400)
        self.mock_service.delete_user.assert_called_once_with(user=self.logged_user)

    def test_resend_verification_success(self):
        """POST /users/resend-verification answers 204 and triggers the resend

        The 204 is what the route answers whatever the service found, which is
        what keeps an unknown e-mail from being told apart from a known one.
        """
        self.mock_service.resend_verification_email.return_value = None

        response = self.client.post(
            "/users/resend-verification", json={"email": "eduardo@example.com"}
        )

        self.assertEqual(response.status_code, 204)
        self.mock_service.resend_verification_email.assert_called_once_with(
            email="eduardo@example.com"
        )

    def test_resend_verification_documents_the_204_it_answers(self):
        """The 204 of the decorator is read by the schema, not off the wire

        The handler returns an explicit `Response(status_code=204)`, and an
        explicit response wins over the `status_code=` of the route: the
        number in the decorator never reaches the wire, so no assertion on
        `response.status_code` can tell whether it moved — the test above
        keeps passing with the decorator reading 200.

        What the decorator does feed is the OpenAPI schema, which /docs shows
        and the generated clients are built from. A route documented as 200
        while it answers 204 is a client written to parse a body that never
        arrives, so the documented status is pinned here, where it is the only
        thing that can see it.
        """
        documented = app.openapi()["paths"]["/users/resend-verification"]["post"]

        self.assertEqual(sorted(documented["responses"]), ["204", "422"])

    def test_deleting_my_account_documents_the_204_it_answers(self):
        """The sibling of the test above, and the same blind spot

        `DELETE /users/me` also answers an explicit `Response(204)` over a
        decorator that reads 204, so the decorator is invisible from the wire
        here too. It is pinned for the same reason: the published contract is
        what a generated client is built from.
        """
        documented = app.openapi()["paths"]["/users/me"]["delete"]

        self.assertEqual(sorted(documented["responses"]), ["204"])

    def test_resend_verification_rejects_invalid_email(self):
        """A malformed email never reaches the service"""
        response = self.client.post(
            "/users/resend-verification", json={"email": "nao-e-email"}
        )

        self.assertEqual(response.status_code, 422)
