"""
@module: test_users_repository
"""

from unittest import TestCase
from unittest.mock import MagicMock

import pytest

from application.domain.models.user import User
from infrastructure.repositories.users_repository import UsersRepository
from utils.exceptions.common_exceptions import RepositoryException


@pytest.mark.usefixtures("user")
class TestUsersRepository(TestCase):
    """Tests for UsersRepository class"""

    def setUp(self):
        self._conn_mock = MagicMock()
        self._cursor_mock = MagicMock()
        self._conn_mock.cursor.return_value.__enter__.return_value = self._cursor_mock
        self.sut = UsersRepository(connection=self._conn_mock)

    def test_create_user_success(self):
        """Test creating a user successfully on repo"""
        self._cursor_mock.fetchone.return_value = self.user

        result = self.sut.create(User(**self.user))

        self.assertIsNotNone(result)
        self.assertEqual(result.id, self.user["id"])
        self.assertEqual(result.name, self.user["name"])
        self._cursor_mock.execute.assert_called_once()
        self._conn_mock.commit.assert_called_once()

    def test_create_user_without_a_profile_writes_one_row(self):
        """An account with no account type is written exactly as before

        A client that does not say what it is signing up as must not get a
        player profile it never asked for.
        """
        self._cursor_mock.fetchone.return_value = self.user

        self.sut.create(User(**self.user))

        self._cursor_mock.execute.assert_called_once()
        self._conn_mock.commit.assert_called_once()

    def test_create_user_with_a_player_profile_writes_both_in_one_transaction(self):
        """The account and its player profile are a single write

        An account that chose "Jogador" and ended up without a player row
        would be a half-created account, and nothing in the database would
        tell it apart from one created before the signup asked the question.
        One cursor and one commit is what makes the pair all-or-nothing.
        """
        self._cursor_mock.fetchone.return_value = self.user

        result = self.sut.create(User(**self.user), with_player_profile=True)

        self.assertEqual(result.id, self.user["id"])
        self.assertEqual(self._cursor_mock.execute.call_count, 2)
        self._conn_mock.commit.assert_called_once()
        self._conn_mock.cursor.assert_called_once()

    def test_the_player_profile_is_filled_from_the_account(self):
        """The profile copies the contact data and nothing else

        There is no profile form on the signup screen, so the name, the email
        and the phone come from the account — and the score, the wins and the
        coins are not written at all, which is what makes the profile start
        on zero through the column defaults instead of through a number this
        repository chose.
        """
        self._cursor_mock.fetchone.return_value = self.user

        self.sut.create(User(**self.user), with_player_profile=True)

        profile_params = self._cursor_mock.execute.call_args_list[1].args[1]

        self.assertEqual(
            profile_params,
            {
                "user_id": self.user["id"],
                "name": self.user["name"],
                "email": self.user["email"],
                "phone": self.user["phone"],
            },
        )

    def test_a_failing_player_profile_leaves_no_user_behind(self):
        """A profile that cannot be written takes the account down with it

        This is the state the whole transaction exists to prevent: an account
        the signup screen called a player, with no player row. Rolling the
        account back leaves nothing, which the client can simply retry.
        """
        self._cursor_mock.fetchone.return_value = self.user
        self._cursor_mock.execute.side_effect = [None, Exception("DB error")]

        with self.assertRaises(RepositoryException):
            self.sut.create(User(**self.user), with_player_profile=True)

        self._conn_mock.commit.assert_not_called()
        self._conn_mock.rollback.assert_called_once()

    def test_create_user_exception(self):
        """Test exception on create user"""
        self._cursor_mock.execute.side_effect = Exception("DB error")

        with self.assertRaises(RepositoryException):
            self.sut.create(User(**self.user))

        self._conn_mock.commit.assert_not_called()
        self._conn_mock.rollback.assert_called_once()

    def test_get_by_email_success(self):
        """Test get user by email successfully"""
        self._cursor_mock.fetchone.return_value = self.user

        result = self.sut.get_by_email(self.user["email"])

        self.assertIsNotNone(result)
        self.assertEqual(result.email, self.user["email"])
        self._cursor_mock.execute.assert_called_once()

    def test_get_by_email_not_found(self):
        """Test get user by email returns None"""
        self._cursor_mock.fetchone.return_value = None

        result = self.sut.get_by_email("notfound@email.com")

        self.assertIsNone(result)

    def test_get_by_email_exception(self):
        """Test exception on get_by_email"""
        self._cursor_mock.execute.side_effect = Exception("DB error")
        with self.assertRaises(RepositoryException):
            self.sut.get_by_email(self.user["email"])

    def test_activate_user_success(self):
        """Test activate user successfully"""
        self.sut.activate_user(User(**self.user))

        self._cursor_mock.execute.assert_called_once()
        self._conn_mock.commit.assert_called_once()

    def test_activate_user_exception(self):
        """Test exception on activate_user"""
        self._cursor_mock.execute.side_effect = Exception("DB error")

        with self.assertRaises(RepositoryException):
            self.sut.activate_user(User(**self.user))

    def test_delete_user_success(self):
        """Test logical delete user successfully"""
        self._cursor_mock.rowcount = 1
        result = self.sut.delete(user_id=1)

        self.assertTrue(result)

        self._cursor_mock.execute.assert_called_once()
        self._conn_mock.commit.assert_called_once()

    def test_delete_user_already_deleted(self):
        """Deleting an already deleted user changes no row"""
        self._cursor_mock.rowcount = 0
        result = self.sut.delete(user_id=1)

        self.assertFalse(result)

    def test_get_by_username_success(self):
        """Test get_by_username returns user"""
        self._cursor_mock.fetchone.return_value = self.user

        result = self.sut.get_by_username(self.user["name"])

        self.assertIsNotNone(result)
        self.assertEqual(result.name, self.user["name"])
        self._cursor_mock.execute.assert_called_once()

    def test_get_by_username_not_found(self):
        """Test get_by_username returns None if user not found"""
        self._cursor_mock.fetchone.return_value = None

        result = self.sut.get_by_username("notfound")

        self.assertIsNone(result)
        self._cursor_mock.execute.assert_called_once()

    def test_get_by_username_exception(self):
        """Test get_by_username raises RepositoryException on error"""
        self._cursor_mock.execute.side_effect = Exception("DB error")

        with self.assertRaises(RepositoryException):
            self.sut.get_by_username("erroruser")

        self._cursor_mock.execute.assert_called_once()

    def test_email_exists_returns_true(self):
        """Test email_exists returns True"""

        self._cursor_mock.fetchone.return_value = {"email": "test@email.com"}

        result = self.sut.email_exists("test@email.com")

        self.assertTrue(result)

    def test_email_exists_returns_false(self):
        """Test email_exists returns False when nobody uses the email"""
        self._cursor_mock.fetchone.return_value = None

        result = self.sut.email_exists("free@email.com")

        self.assertFalse(result)
