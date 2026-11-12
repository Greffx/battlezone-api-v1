"""
@module: test_users_repository
"""


from unittest.mock import call as expected_call

import pytest

from application.domain.models.user import User
from infrastructure.db.queries.customization_queries import ANONYMIZE_PLAYER_CUSTOMIZATION
from infrastructure.db.queries.player_queries import ANONYMIZE_PLAYER_OF_USER
from infrastructure.db.queries.user_identity_queries import DELETE_USER_IDENTITIES
from infrastructure.db.queries.user_queries import (
    ANONYMIZE_USER,
    GET_USER_BY_EMAIL_ANY_STATE,
    LOGICAL_DELETE_USER,
    RESET_USER_PASSWORD,
)
from infrastructure.repositories.users_repository import UsersRepository
from utils.exceptions.common_exceptions import RepositoryException

from tests.unit.unit_support import RepositoryTestCase


@pytest.mark.usefixtures("user")
class TestUsersRepository(RepositoryTestCase):
    """Tests for UsersRepository class"""

    repository = UsersRepository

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

    def test_activate_user_success(self):
        """Test activate user successfully"""
        self.sut.activate_user(User(**self.user))

        self._cursor_mock.execute.assert_called_once()
        self._conn_mock.commit.assert_called_once()

    def test_delete_user_marks_anonymizes_and_commits_once(self):
        """The account, its player and its social logins are wiped in one transaction"""
        self._cursor_mock.rowcount = 1

        result = self.sut.delete(user_id=1)

        self.assertTrue(result)
        self.assertEqual(
            [call.args[0] for call in self._cursor_mock.execute.call_args_list],
            [
                LOGICAL_DELETE_USER,
                ANONYMIZE_USER,
                ANONYMIZE_PLAYER_OF_USER,
                ANONYMIZE_PLAYER_CUSTOMIZATION,
                DELETE_USER_IDENTITIES,
            ],
        )
        self._conn_mock.commit.assert_called_once()
        self._conn_mock.rollback.assert_not_called()

    def test_delete_user_already_deleted(self):
        """No live account matched: nothing is anonymized, nothing is committed"""
        self._cursor_mock.rowcount = 0

        result = self.sut.delete(user_id=1)

        self.assertFalse(result)
        self._cursor_mock.execute.assert_called_once()
        self._conn_mock.commit.assert_not_called()

    def test_delete_user_failing_midway_keeps_nothing(self):
        """The player update fails after the account was touched: rollback, no commit"""
        self._cursor_mock.rowcount = 1
        self._cursor_mock.execute.side_effect = [None, None, Exception("DB error")]

        with self.assertRaises(RepositoryException):
            self.sut.delete(user_id=1)

        self._conn_mock.rollback.assert_called_once()
        self._conn_mock.commit.assert_not_called()

    def test_delete_user_aims_every_statement_at_the_account_being_deleted(self):
        """The id reaches the four statements, under the name each of them reads"""
        self._cursor_mock.rowcount = 1

        self.sut.delete(user_id=7)

        self.assertEqual(
            self._cursor_mock.execute.call_args_list,
            [
                expected_call(LOGICAL_DELETE_USER, {"id": 7}),
                expected_call(ANONYMIZE_USER, {"id": 7}),
                expected_call(ANONYMIZE_PLAYER_OF_USER, {"user_id": 7}),
                expected_call(ANONYMIZE_PLAYER_CUSTOMIZATION, {"user_id": 7}),
                expected_call(DELETE_USER_IDENTITIES, {"user_id": 7}),
            ],
        )

    def test_delete_user_without_a_live_account_rolls_back_and_writes_nothing_else(self):
        """Already deleted or unknown id: the mark is undone, so nothing is left half-written"""
        self._cursor_mock.rowcount = 0

        result = self.sut.delete(user_id=7)

        self.assertFalse(result)
        self._cursor_mock.execute.assert_called_once_with(LOGICAL_DELETE_USER, {"id": 7})
        self._conn_mock.rollback.assert_called_once()
        self._conn_mock.commit.assert_not_called()

    def test_the_statements_touch_only_the_rows_of_the_account_being_deleted(self):
        """Without the WHERE each of them would wipe every account, player or login"""
        self.assertTrue(
            " ".join(ANONYMIZE_USER.split()).endswith(
                "WHERE id = %(id)s AND deleted_at IS NOT NULL"
            )
        )
        self.assertTrue(
            " ".join(ANONYMIZE_PLAYER_OF_USER.split()).endswith("WHERE user_id = %(user_id)s")
        )
        self.assertEqual(
            " ".join(DELETE_USER_IDENTITIES.split()),
            "DELETE FROM user_identity WHERE user_id = %(user_id)s",
        )

    def test_the_anonymization_statements_wipe_what_identifies_the_person(self):
        """The wipe covers name, email, phone, password, player contact and the identities"""
        for column in ("name = 'deleted-user-' || id", "phone = NULL", "password = '!'"):
            self.assertIn(column, ANONYMIZE_USER)
        # The email is NOT NULL and UNIQUE: a value of its own per id, not NULL.
        self.assertIn("email = 'deleted-' || id || '@anonymized.invalid'", ANONYMIZE_USER)
        self.assertIn("deleted_at IS NOT NULL", ANONYMIZE_USER)

        for column in ("name = 'Deleted player'", "email = NULL", "phone = NULL"):
            self.assertIn(column, ANONYMIZE_PLAYER_OF_USER)
        self.assertIn("WHERE user_id = %(user_id)s", ANONYMIZE_PLAYER_OF_USER)

        self.assertIn("DELETE FROM user_identity", DELETE_USER_IDENTITIES)

        # The bio can carry a phone number and the photo is a picture of the person.
        for column in ("bio = NULL", "avatar_ext = NULL"):
            self.assertIn(column, ANONYMIZE_PLAYER_CUSTOMIZATION)
        self.assertIn("WHERE user_id = %(user_id)s", ANONYMIZE_PLAYER_CUSTOMIZATION)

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

    def test_a_database_error_is_raised_as_a_repository_exception(self):
        """Every failure of this repository surfaces as RepositoryException"""
        for method, call, rolls_back in (
            # `create` writes two rows in one transaction and `delete` writes
            # one, so a failure has to undo them; the others either only read,
            # or — like `activate_user` — never reach the commit, and the
            # repository does not undo them on the way out, so asserting a
            # rollback there would be a claim about the repository and not
            # about the test.
            ("create", lambda: self.sut.create(User(**self.user)), True),
            ("get_by_email", lambda: self.sut.get_by_email(self.user["email"]), False),
            ("activate_user", lambda: self.sut.activate_user(User(**self.user)), False),
            ("delete", lambda: self.sut.delete(user_id=self.user["id"]), True),
            ("get_by_username", lambda: self.sut.get_by_username("erroruser"), False),
        ):
            with self.subTest(method=method):
                # Each round starts from a clean slate. The calls recorded by
                # the previous one would make `rollback.assert_called_once()`
                # fail from the second write on, and dropping that assertion
                # is exactly the coverage this loop cannot afford to lose.
                self._conn_mock.reset_mock()
                self._cursor_mock.reset_mock()
                self._cursor_mock.execute.side_effect = Exception("DB error")

                with self.assertRaises(RepositoryException):
                    call()

                # It gives up on the first statement.
                self._cursor_mock.execute.assert_called_once()

                # Nothing a failed call did is kept.
                self._conn_mock.commit.assert_not_called()

                if rolls_back:
                    self._conn_mock.rollback.assert_called_once()

    def test_reset_password_writes_the_hash_confirms_the_email_and_commits(self):
        """One statement sets the password and status, guarded by the old hash"""
        self._cursor_mock.fetchone.return_value = {"id": 1}

        result = self.sut.reset_password(user_id=1, old_password="old", new_password="new")

        self.assertTrue(result)
        self.assertEqual(self._queries(), [RESET_USER_PASSWORD])
        self.assertEqual(
            self._executed(RESET_USER_PASSWORD),
            [{"id": 1, "old_password": "old", "new_password": "new"}],
        )
        self.assertIn("status = TRUE", RESET_USER_PASSWORD)
        self.assertIn("AND password = %(old_password)s", RESET_USER_PASSWORD)
        self.assertIn("deleted_at IS NULL", RESET_USER_PASSWORD)
        self._conn_mock.commit.assert_called_once()

    def test_reset_password_when_the_hash_already_changed(self):
        """No row matched: the link was used, and the answer is False"""
        self._cursor_mock.fetchone.return_value = None

        self.assertFalse(self.sut.reset_password(user_id=1, old_password="old", new_password="new"))

    def test_reset_password_rolls_back_on_error(self):
        """A database error is a RepositoryException, after a rollback"""
        self._cursor_mock.execute.side_effect = Exception("boom")

        with self.assertRaises(RepositoryException):
            self.sut.reset_password(user_id=1, old_password="old", new_password="new")

        self._conn_mock.rollback.assert_called_once()

    def test_find_by_email_any_state_is_case_blind_and_includes_deleted(self):
        """The statement compares lowercase and does not filter deleted accounts"""
        self._cursor_mock.fetchone.return_value = {**self.user, "deleted_at": None}

        result = self.sut.find_by_email_any_state("ANA@Example.com")

        self.assertEqual(result.id, self.user["id"])
        self._cursor_mock.execute.assert_called_once_with(
            GET_USER_BY_EMAIL_ANY_STATE, {"email": "ANA@Example.com"}
        )
        self.assertIn("LOWER(email) = LOWER(%(email)s)", GET_USER_BY_EMAIL_ANY_STATE)
        self.assertNotIn("deleted_at IS NULL", GET_USER_BY_EMAIL_ANY_STATE)

    def test_find_by_email_any_state_unknown_is_none(self):
        """No row"""
        self._cursor_mock.fetchone.return_value = None

        self.assertIsNone(self.sut.find_by_email_any_state("nobody@example.com"))

    def test_find_by_email_any_state_wraps_database_errors(self):
        """RepositoryException"""
        self._cursor_mock.execute.side_effect = RuntimeError("down")

        with self.assertRaises(RepositoryException):
            self.sut.find_by_email_any_state("a@example.com")
