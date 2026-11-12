"""
@module: test_users_service
"""

from unittest import TestCase
from unittest.mock import MagicMock

import pytest

from application.domain.enums.account_type import AccountType
from application.domain.models.user import User
from application.services.users_service import UsersService
from utils.exceptions.common_exceptions import (
    EmailNotVerifiedException,
    InvalidEmailException,
    RepositoryException,
    UserException,
)


@pytest.mark.usefixtures("user", "activate_user")
class TestUsersService(TestCase):
    """Test UsersService class"""

    def setUp(self):
        self.repo = MagicMock()
        self.security_service = MagicMock()
        self.resend_client = MagicMock()
        self.turnstile_client = MagicMock()
        self.avatar_service = MagicMock()

        self.sut = UsersService(
            repo=self.repo,
            security_service=self.security_service,
            resend_client=self.resend_client,
            turnstile_client=self.turnstile_client,
            avatar_service=self.avatar_service,
        )

    def test_create_user_success(self):
        """Test creating user successfully"""
        self.repo.email_exists.return_value = False
        self.security_service.hash_password.return_value = "hashed_pwd"

        self.sut.create_user(
            username=self.user["name"],
            phone=self.user["phone"],
            password=self.user["password"],
            email=self.user["email"],
        )

        self.repo.create.assert_called_once()
        self.resend_client.send_verification_email.assert_called_once_with(
            email=self.user["email"],
            token=self.security_service.create_json_web_token.return_value,
        )

    def test_create_user_as_player_creates_the_player_profile(self):
        """Choosing "Jogador" is what gives the account its player profile

        Until now the profile was only born on the first registration, so an
        account that signed up to play and never signed up for a tournament
        was not a player anywhere in the database. The screen asks the
        question, so the answer has to be acted on.
        """
        self.repo.email_exists.return_value = False
        self.security_service.hash_password.return_value = "hashed_pwd"

        self.sut.create_user(
            username=self.user["name"],
            phone=self.user["phone"],
            password=self.user["password"],
            email=self.user["email"],
            account_type=AccountType.PLAYER,
        )

        self.assertTrue(self.repo.create.call_args.kwargs["with_player_profile"])

    def test_create_user_as_organizer_creates_no_player_profile(self):
        """An organizer is not born a player, and must never become one

        The organizer profile needs a plan and a store and is created later,
        in the onboarding. Writing a player profile here would not only be
        wrong, it would lock the account out of that onboarding for good: the
        two profiles are mutually exclusive.
        """
        self.repo.email_exists.return_value = False
        self.security_service.hash_password.return_value = "hashed_pwd"

        self.sut.create_user(
            username=self.user["name"],
            phone=self.user["phone"],
            password=self.user["password"],
            email=self.user["email"],
            account_type=AccountType.ORGANIZER,
        )

        self.assertFalse(self.repo.create.call_args.kwargs["with_player_profile"])

    def test_create_user_without_an_account_type_creates_no_profile(self):
        """An older client keeps signing up exactly as it does today

        The field is optional, and a client that does not send it gets the
        behaviour it was written against: an account with no profile, and the
        player profile created by the first registration. Assuming "player"
        would brand every such account as one and close the organizer
        onboarding to all of them.
        """
        self.repo.email_exists.return_value = False
        self.security_service.hash_password.return_value = "hashed_pwd"

        self.sut.create_user(
            username=self.user["name"],
            phone=self.user["phone"],
            password=self.user["password"],
            email=self.user["email"],
        )

        self.assertFalse(self.repo.create.call_args.kwargs["with_player_profile"])

    def test_create_user_sends_no_email_when_the_account_fails(self):
        """A signup that wrote nothing must not be confirmed by email

        The profile and the account are one write, so a failure means there
        is no account at all. Swallowing it here would answer 201 and send a
        confirmation link for an account that does not exist.
        """
        self.repo.email_exists.return_value = False
        self.security_service.hash_password.return_value = "hashed_pwd"
        self.repo.create.side_effect = RepositoryException(
            "Error while creating user: duplicate key value"
        )

        with self.assertRaises(RepositoryException):
            self.sut.create_user(
                username=self.user["name"],
                phone=self.user["phone"],
                password=self.user["password"],
                email=self.user["email"],
                account_type=AccountType.PLAYER,
            )

        self.resend_client.send_verification_email.assert_not_called()

    def test_create_user_survives_a_failing_email(self):
        """The account is kept when the confirmation email cannot be sent"""
        self.repo.email_exists.return_value = False
        self.security_service.hash_password.return_value = "hashed_pwd"
        self.resend_client.send_verification_email.side_effect = RuntimeError(
            "API key is invalid"
        )

        self.sut.create_user(
            username=self.user["name"],
            phone=self.user["phone"],
            password=self.user["password"],
            email=self.user["email"],
        )

        self.repo.create.assert_called_once()

    def test_create_user_email_in_use(self):
        """Test create_user raises ProcessingError if email exists"""
        self.repo.email_exists.return_value = True

        with self.assertRaises(InvalidEmailException) as caught:
            self.sut.create_user(
                username=self.user["name"],
                phone=self.user["phone"],
                password=self.user["password"],
                email=self.user["email"],
            )

        # In Portuguese, because the screen of the signup shows the sentence of the API as it is
        self.assertEqual(caught.exception.error_message, "Este e-mail já está em uso.")
        self.assertEqual(caught.exception.status_code, 400)
        self.assertEqual(caught.exception.reason, "email_in_use")

    def test_get_user_by_email_success(self):
        """Test get_user_by_email returns user"""
        self.repo.get_by_email.return_value = User(**self.user)

        result = self.sut.get_user_by_email(self.user["email"])

        self.assertIsNotNone(result)
        self.assertEqual(result.email, self.user["email"])
        self.repo.get_by_email.assert_called_once_with(email=self.user["email"])

    def test_verify_user_email_success(self):
        """Test verify_user_email with valid token"""

        self.security_service.decode_token.return_value = {"sub": self.user["email"]}

        self.repo.get_by_email.return_value = User(**self.user)

        result = self.sut.verify_user_email("fake_token")

        self.assertTrue(result)

        self.repo.get_by_email.assert_called_once_with(email=self.user["email"])

        self.repo.activate_user.assert_called_once()

    def test_verify_user_email_user_not_found(self):
        """Test verify_user_email raises UserException if user not found"""

        self.security_service.decode_token.return_value = {"sub": self.user["email"]}

        self.repo.get_by_email.return_value = None

        with self.assertRaises(UserException):
            self.sut.verify_user_email("fake_token")

    def test_verify_user_email_expired_token(self):
        """An InvalidEmailException from the token travels out as it is

        One refusal for both causes: whether the token expired or never was
        one, the account is not confirmed and nothing is read.
        """
        self.security_service.decode_token.side_effect = InvalidEmailException(
            "Este link venceu. Peça um novo."
        )

        with self.assertRaises(InvalidEmailException):
            self.sut.verify_user_email("fake_token")

    def test_delete_user_success(self):
        """Test delete_user successfully deletes user"""
        self.repo.delete.return_value = True

        result = self.sut.delete_user(User.model_validate(self.user))

        self.assertTrue(result)
        self.repo.delete.assert_called_once_with(user_id=User.model_validate(self.user).id)

    def test_delete_user_erases_the_photo_file_of_the_account(self):
        """The row stops pointing at the photo inside the repository; the file goes after"""
        self.repo.delete.return_value = True
        user = User.model_validate(self.user)

        self.sut.delete_user(user)

        self.avatar_service.erase_for_user.assert_called_once_with(user)

    def test_delete_user_that_deleted_nothing_erases_no_photo(self):
        """Already deleted or unknown: there is nothing to clean"""
        self.repo.delete.return_value = False

        self.assertFalse(self.sut.delete_user(User.model_validate(self.user)))

        self.avatar_service.erase_for_user.assert_not_called()

    def test_a_photo_that_cannot_be_erased_does_not_undo_the_delete(self):
        """The deletion is committed; a file left behind is only logged"""
        self.repo.delete.return_value = True
        self.avatar_service.erase_for_user.side_effect = OSError("disk")

        with self.assertLogs("application.services.users_service", level="ERROR"):
            result = self.sut.delete_user(User.model_validate(self.user))

        self.assertTrue(result)

    def test_delete_user_logs_the_id_and_no_personal_data(self):
        """The old debug line printed the whole user: email, name, phone and password hash"""
        self.repo.delete.return_value = True
        user = User.model_validate(self.user)

        with self.assertLogs("application.services.users_service", level="DEBUG") as logs:
            self.sut.delete_user(user)

        written = "\n".join(logs.output)
        self.assertIn(str(user.id), written)
        for private in (user.email, user.name, user.phone, user.password):
            if private:
                self.assertNotIn(str(private), written)

    def test_verify_user_email_refuses_a_session_token(self):
        """A session carries `uid`. With a freed email, an old session would confirm the
        email of the account that signed up afterwards"""
        self.security_service.decode_token.return_value = {"sub": self.user["email"], "uid": 3}

        with self.assertRaises(InvalidEmailException):
            self.sut.verify_user_email("session_token")

        self.repo.get_by_email.assert_not_called()
        self.repo.activate_user.assert_not_called()

    def test_user_login_success_email(self):
        """Test login with email returns token"""
        user_obj = User(**self.activate_user)
        self.repo.get_by_email.return_value = user_obj
        self.security_service.verify_password.return_value = True
        self.security_service.create_json_web_token.return_value = "fake_token"

        result = self.sut.user_login(
            email=self.user["email"], password=self.user["password"]
        )

        self.assertEqual(result, "fake_token")
        self.repo.get_by_email.assert_called_once_with(email=self.user["email"])
        self.security_service.verify_password.assert_called_once_with(
            plain_password=self.user["password"], hashed_password=user_obj.password
        )
        self.security_service.create_json_web_token.assert_called_once_with(
            email=user_obj.email, time=60, user_id=user_obj.id
        )

    def test_user_login_success_username(self):
        """Test login with username returns token"""
        user_obj = User(**self.activate_user)

        self.repo.get_by_username.return_value = user_obj
        self.security_service.verify_password.return_value = True
        self.security_service.create_json_web_token.return_value = "fake_token"

        result = self.sut.user_login(
            username=self.user["name"], password=self.user["password"]
        )

        self.assertEqual(result, "fake_token")
        self.repo.get_by_username.assert_called_once_with(username=self.user["name"])
        self.security_service.verify_password.assert_called_once_with(
            plain_password=self.user["password"], hashed_password=user_obj.password
        )
        self.security_service.create_json_web_token.assert_called_once_with(
            email=user_obj.email, time=60, user_id=user_obj.id
        )

    def test_user_login_invalid_password(self):
        """Test login raises UserException if password invalid"""
        user_obj = User(**self.activate_user)
        self.repo.get_by_email.return_value = user_obj
        self.security_service.verify_password.return_value = False

        with self.assertRaises(UserException):
            self.sut.user_login(email=self.user["email"], password="wrong_password")

        self.repo.get_by_email.assert_called_once_with(email=self.user["email"])
        self.security_service.verify_password.assert_called_once()
        self.security_service.create_json_web_token.assert_not_called()

    def test_user_login_email_not_verified(self):
        """Right credentials on an unconfirmed account raise EmailNotVerifiedException"""
        self.user["status"] = False
        self.repo.get_by_email.return_value = User(**self.user)
        self.security_service.verify_password.return_value = True

        with self.assertRaises(EmailNotVerifiedException):
            self.sut.user_login(
                email=self.user["email"], password=self.user["password"]
            )

        self.security_service.create_json_web_token.assert_not_called()

    def test_user_login_email_not_verified_wrong_password(self):
        """Wrong password on an unconfirmed account does not reveal the account"""
        self.user["status"] = False
        self.repo.get_by_email.return_value = User(**self.user)
        self.security_service.verify_password.return_value = False

        with self.assertRaises(UserException):
            self.sut.user_login(email=self.user["email"], password="wrong_password")

        self.security_service.create_json_web_token.assert_not_called()

    def test_resend_verification_email_success(self):
        """An existing, unconfirmed account gets a fresh link"""
        self.user["status"] = False
        self.repo.get_by_email.return_value = User(**self.user)

        self.sut.resend_verification_email(email=self.user["email"])

        self.resend_client.send_verification_email.assert_called_once()

    def test_resend_verification_email_unknown_account(self):
        """Unknown email triggers nothing and reveals nothing"""
        self.repo.get_by_email.return_value = None

        self.sut.resend_verification_email(email="ninguem@exemplo.com")

        self.resend_client.send_verification_email.assert_not_called()

    def test_resend_verification_email_already_confirmed(self):
        """An already confirmed account gets no new link"""
        confirmado = {**self.user, "status": True}
        self.repo.get_by_email.return_value = User(**confirmado)

        self.sut.resend_verification_email(email=confirmado["email"])

        self.resend_client.send_verification_email.assert_not_called()
