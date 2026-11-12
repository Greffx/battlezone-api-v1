"""
@module: test_user_identities_repository
"""

from psycopg2 import errors

from application.domain.enums.social_provider import SocialProvider
from application.domain.models.social_profile import SocialProfile
from application.domain.models.user import User
from infrastructure.db.queries.player_queries import CREATE_PLAYER
from infrastructure.db.queries.user_identity_queries import (
    CONFIRM_SOCIAL_USER,
    CONSUME_LOGIN_CODE,
    CREATE_LOGIN_CODE,
    CREATE_USER_IDENTITY,
    DELETE_EXPIRED_LOGIN_CODES,
    GET_USER_BY_IDENTITY,
)
from infrastructure.db.queries.user_queries import CREATE_USER
from infrastructure.repositories.user_identities_repository import UserIdentitiesRepository
from utils.exceptions.common_exceptions import DuplicateRecordException, RepositoryException

from tests.unit.unit_support import RepositoryTestCase

PROFILE = SocialProfile(
    provider=SocialProvider.DISCORD, subject="777", email="bia@example.com", email_verified=True
)
ROW = {
    "id": 7,
    "name": "bia_01",
    "email": "bia@example.com",
    "phone": "51999999999",
    "status": True,
    "password": "hash",
    "deleted_at": None,
}


def _user(**changes) -> User:
    return User(**{**ROW, **changes})


class TestUserIdentitiesRepository(RepositoryTestCase):
    """Reads and writes of the identities and of the login codes"""

    repository = UserIdentitiesRepository

    def test_get_user_by_identity_searches_provider_and_subject(self):
        """The row of the linked user comes back as a User"""
        self._cursor_mock.fetchone.return_value = ROW

        result = self.sut.get_user_by_identity(PROFILE)

        self.assertEqual(result.id, 7)
        self._cursor_mock.execute.assert_called_once_with(
            GET_USER_BY_IDENTITY, {"provider": "discord", "subject": "777"}
        )

    def test_get_user_by_identity_unknown_is_none(self):
        """No row, no user"""
        self._cursor_mock.fetchone.return_value = None

        self.assertIsNone(self.sut.get_user_by_identity(PROFILE))

    def test_get_user_by_identity_wraps_database_errors(self):
        """RepositoryException"""
        self._cursor_mock.execute.side_effect = RuntimeError("down")

        with self.assertRaises(RepositoryException):
            self.sut.get_user_by_identity(PROFILE)

    def test_link_writes_the_identity_and_commits(self):
        """A confirmed account is only linked"""
        self.sut.link(_user(), PROFILE)

        self.assertEqual(self._queries(), [CREATE_USER_IDENTITY])
        self.assertEqual(
            self._executed(CREATE_USER_IDENTITY),
            [{"user_id": 7, "provider": "discord", "subject": "777", "email": "bia@example.com"}],
        )
        self._conn_mock.commit.assert_called_once()

    def test_link_confirms_an_unconfirmed_account_in_the_same_transaction(self):
        """status and the unknown password hash change together, with a single commit."""
        self.sut.link(_user(status=False, password="unknown-hash"), PROFILE)

        self.assertEqual(self._queries(), [CREATE_USER_IDENTITY, CONFIRM_SOCIAL_USER])
        self.assertEqual(
            self._executed(CONFIRM_SOCIAL_USER), [{"id": 7, "password": "unknown-hash"}]
        )
        self._conn_mock.commit.assert_called_once()

    def test_confirmation_failure_rolls_back_the_identity_too(self):
        """No identity can be committed while leaving the attacker password active."""
        self._cursor_mock.execute.side_effect = [None, RuntimeError("confirmation failed")]

        with self.assertRaises(RepositoryException):
            self.sut.link(_user(status=False, password="unknown-hash"), PROFILE)

        self._conn_mock.rollback.assert_called_once()
        self._conn_mock.commit.assert_not_called()

    def test_confirmation_does_not_replace_a_password_confirmed_concurrently(self):
        """A stale unconfirmed model must not override a now-confirmed account."""
        self.assertIn("AND status = FALSE", CONFIRM_SOCIAL_USER)

    def test_link_collision_is_a_duplicate_and_rolls_back(self):
        """Unique violation: nothing is kept, not even the confirmation"""
        self._cursor_mock.execute.side_effect = errors.UniqueViolation("dup")

        with self.assertRaises(DuplicateRecordException):
            self.sut.link(_user(status=False), PROFILE)

        self._conn_mock.rollback.assert_called_once()
        self._conn_mock.commit.assert_not_called()

    def test_link_failure_rolls_back(self):
        """Any other error"""
        self._cursor_mock.execute.side_effect = RuntimeError("down")

        with self.assertRaises(RepositoryException):
            self.sut.link(_user(), PROFILE)

        self._conn_mock.rollback.assert_called_once()

    def test_create_account_for_a_player_writes_user_player_and_identity_once(self):
        """Three statements, one commit"""
        self._cursor_mock.fetchone.return_value = ROW

        created = self.sut.create_account(_user(id=None), PROFILE, with_player_profile=True)

        self.assertEqual(created.id, 7)
        self.assertEqual(self._queries(), [CREATE_USER, CREATE_PLAYER, CREATE_USER_IDENTITY])
        self.assertEqual(
            self._executed(CREATE_PLAYER),
            [{"user_id": 7, "name": "bia_01", "email": "bia@example.com", "phone": "51999999999"}],
        )
        self.assertEqual(self._executed(CREATE_USER)[0]["status"], True)
        self._conn_mock.commit.assert_called_once()

    def test_create_account_for_an_organizer_has_no_player_row(self):
        """User and identity only"""
        self._cursor_mock.fetchone.return_value = ROW

        self.sut.create_account(_user(id=None), PROFILE, with_player_profile=False)

        self.assertEqual(self._queries(), [CREATE_USER, CREATE_USER_IDENTITY])
        self._conn_mock.commit.assert_called_once()

    def test_create_account_that_collides_rolls_everything_back(self):
        """The identity or the email exists: no half-created account"""
        self._cursor_mock.fetchone.return_value = ROW
        self._cursor_mock.execute.side_effect = [None, None, errors.UniqueViolation("dup")]

        with self.assertRaises(DuplicateRecordException):
            self.sut.create_account(_user(id=None), PROFILE, with_player_profile=True)

        self._conn_mock.rollback.assert_called_once()
        self._conn_mock.commit.assert_not_called()

    def test_create_account_failure_rolls_back(self):
        """Any other error"""
        self._cursor_mock.execute.side_effect = RuntimeError("down")

        with self.assertRaises(RepositoryException):
            self.sut.create_account(_user(id=None), PROFILE, with_player_profile=False)

        self._conn_mock.rollback.assert_called_once()

    def test_create_login_code_stores_the_hash_and_the_lifetime(self):
        """The database computes the expiry from its own clock"""
        self.sut.create_login_code("a" * 64, user_id=7, ttl_seconds=120)

        self.assertEqual(
            self._executed(CREATE_LOGIN_CODE),
            [{"code_hash": "a" * 64, "user_id": 7, "ttl_seconds": 120}],
        )
        self._conn_mock.commit.assert_called_once()

    def test_create_login_code_failure_rolls_back(self):
        """RepositoryException"""
        self._cursor_mock.execute.side_effect = RuntimeError("down")

        with self.assertRaises(RepositoryException):
            self.sut.create_login_code("a" * 64, user_id=7, ttl_seconds=120)

        self._conn_mock.rollback.assert_called_once()

    def test_consume_sweeps_the_expired_and_spends_the_code_in_one_commit(self):
        """Sweep first, then the compare-and-set, answered with the email"""
        self._cursor_mock.fetchone.return_value = {"user_id": 7, "email": "bia@example.com"}

        account = self.sut.consume_login_code("a" * 64)

        self.assertEqual(account, (7, "bia@example.com"))
        self.assertEqual(self._queries(), [DELETE_EXPIRED_LOGIN_CODES, CONSUME_LOGIN_CODE])
        self.assertEqual(self._executed(CONSUME_LOGIN_CODE), [{"code_hash": "a" * 64}])
        self._conn_mock.commit.assert_called_once()

    def test_consume_of_a_dead_code_is_none(self):
        """Unknown, expired, used or of a deleted account: no row comes back"""
        self._cursor_mock.fetchone.return_value = None

        self.assertIsNone(self.sut.consume_login_code("a" * 64))

    def test_consume_failure_rolls_back(self):
        """RepositoryException"""
        self._cursor_mock.execute.side_effect = RuntimeError("down")

        with self.assertRaises(RepositoryException):
            self.sut.consume_login_code("a" * 64)

        self._conn_mock.rollback.assert_called_once()

    def test_the_spend_is_atomic_and_only_for_live_codes_of_live_accounts(self):
        """The statement itself: used_at is null, not expired, account not deleted"""
        for fragment in (
            "SET used_at = NOW()",
            "c.used_at IS NULL",
            "c.expires_at > NOW()",
            "u.deleted_at IS NULL",
            "RETURNING c.user_id, u.email",
        ):
            self.assertIn(fragment, CONSUME_LOGIN_CODE)
