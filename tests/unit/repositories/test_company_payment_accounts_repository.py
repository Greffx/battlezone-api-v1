"""
@module: test_company_payment_accounts_repository
"""

from datetime import datetime
from unittest.mock import patch

from cryptography.fernet import Fernet

from application.domain.models.payment_account import PaymentAccount
from infrastructure.db.queries.company_payment_account_queries import (
    CREATE_COMPANY_PAYMENT_ACCOUNT,
    GET_COMPANY_PAYMENT_ACCOUNT_BY_COMPANY_ID,
    GET_COMPANY_PAYMENT_ACCOUNT_BY_ID,
    MARK_COMPANY_PAYMENT_ACCOUNT_RECONNECT,
    UPDATE_COMPANY_PAYMENT_ACCOUNT_TOKENS,
)
from infrastructure.repositories.company_payment_accounts_repository import (
    CompanyPaymentAccountsRepository,
)
from utils import token_cipher
from utils.exceptions.common_exceptions import RepositoryException

from tests.unit.unit_support import RepositoryTestCase

KEY = Fernet.generate_key().decode()
WHEN = datetime(2026, 10, 1, 10)


def _account() -> PaymentAccount:
    """Build an account with plain tokens."""
    return PaymentAccount(
        id=1,
        company_id=10,
        mp_user_id=123456,
        access_token="APP_USR-plain",
        refresh_token="TG-plain",
        expires_at=datetime(2027, 4, 1),
        created_at=WHEN,
        updated_at=WHEN,
    )


@patch("utils.token_cipher.ApiConfig.mercado_pago_token_key", return_value=KEY)
class TestCompanyPaymentAccountsRepository(RepositoryTestCase):
    """Tests for CompanyPaymentAccountsRepository"""

    repository = CompanyPaymentAccountsRepository

    @staticmethod
    def _row(**overrides) -> dict:
        """A stored row, with the tokens encrypted the way the table holds them."""
        row = {
            "id": 1,
            "company_id": 10,
            "mp_user_id": 123456,
            "access_token": token_cipher.encrypt("APP_USR-plain"),
            "refresh_token": token_cipher.encrypt("TG-plain"),
            "expires_at": datetime(2027, 4, 1),
            "created_at": WHEN,
            "updated_at": WHEN,
        }
        row.update(overrides)
        return row

    def test_save_encrypts_the_tokens_and_commits(self, unused_key):
        """The table never receives a plain token"""
        self._cursor_mock.fetchone.side_effect = [{"id": 1}, self._row()]

        result = self.sut.save(_account())

        params = self._executed(CREATE_COMPANY_PAYMENT_ACCOUNT)[0]
        self.assertNotEqual(params["access_token"], "APP_USR-plain")
        self.assertNotEqual(params["refresh_token"], "TG-plain")
        self.assertEqual(token_cipher.decrypt(params["access_token"]), "APP_USR-plain")
        self.assertEqual(token_cipher.decrypt(params["refresh_token"]), "TG-plain")
        self.assertEqual(params["company_id"], 10)
        self.assertEqual(params["mp_user_id"], 123456)
        self.assertEqual(
            self._queries(), [CREATE_COMPANY_PAYMENT_ACCOUNT, GET_COMPANY_PAYMENT_ACCOUNT_BY_ID]
        )
        self.assertEqual(result.access_token, "APP_USR-plain")
        self._conn_mock.commit.assert_called_once()

    def test_save_replaces_the_row_of_the_same_store(self, unused_key):
        """Connecting again is an upsert on the store"""
        self.assertIn("ON CONFLICT (company_id) DO UPDATE", CREATE_COMPANY_PAYMENT_ACCOUNT)

    def test_save_brings_a_lost_connection_back(self, unused_key):
        """Connecting again replaces the row and clears the mark of the lost connection"""
        self.assertIn("reconnect_required_at = NULL", CREATE_COMPANY_PAYMENT_ACCOUNT)

    def test_the_account_is_read_with_its_mark(self, unused_key):
        """The mark travels with the account, so the service knows the connection fell"""
        moment = datetime(2026, 11, 9, 8)
        self._cursor_mock.fetchone.return_value = self._row(reconnect_required_at=moment)

        account = self.sut.get_by_company_id(company_id=10)

        self.assertTrue(account.needs_reconnect)
        self.assertEqual(account.reconnect_required_at, moment)
        self.assertIn("reconnect_required_at", GET_COMPANY_PAYMENT_ACCOUNT_BY_COMPANY_ID)

    def test_mark_reconnect_required_answers_true_for_the_first_mark_and_commits(self, unused_key):
        """The row that changed is the one that was not marked yet, matched by the stored
        (encrypted) text of the token that was refused"""
        row = self._row()
        self._cursor_mock.fetchone.side_effect = [row, {"id": 1}]

        self.assertTrue(
            self.sut.mark_reconnect_required(company_id=10, access_token="APP_USR-plain")
        )

        self.assertEqual(
            self._queries(),
            [GET_COMPANY_PAYMENT_ACCOUNT_BY_COMPANY_ID, MARK_COMPANY_PAYMENT_ACCOUNT_RECONNECT],
        )
        self.assertEqual(
            self._executed(MARK_COMPANY_PAYMENT_ACCOUNT_RECONNECT),
            [{"company_id": 10, "access_token": row["access_token"]}],
        )
        self._conn_mock.commit.assert_called_once()

    def test_mark_reconnect_required_answers_false_when_nothing_changed(self, unused_key):
        """A store already marked changes no row: nobody is told twice"""
        self._cursor_mock.fetchone.side_effect = [self._row(), None]

        self.assertFalse(
            self.sut.mark_reconnect_required(company_id=10, access_token="APP_USR-plain")
        )

    def test_mark_reconnect_required_without_an_account_changes_nothing(self, unused_key):
        """A store with no account has nothing to mark"""
        self._cursor_mock.fetchone.return_value = None

        self.assertFalse(
            self.sut.mark_reconnect_required(company_id=10, access_token="APP_USR-plain")
        )

        self.assertEqual(self._queries(), [GET_COMPANY_PAYMENT_ACCOUNT_BY_COMPANY_ID])

    def test_mark_reconnect_required_ignores_a_token_the_store_no_longer_holds(self, unused_key):
        """A late refusal of an old token, after the store connected again: no row changes"""
        self._cursor_mock.fetchone.return_value = self._row(
            access_token=token_cipher.encrypt("BRAND-NEW")
        )

        self.assertFalse(
            self.sut.mark_reconnect_required(company_id=10, access_token="APP_USR-plain")
        )

        self.assertEqual(self._executed(MARK_COMPANY_PAYMENT_ACCOUNT_RECONNECT), [])
        self._conn_mock.commit.assert_called_once()

    def test_the_mark_is_made_on_the_row_of_the_store_holding_the_refused_token(self, unused_key):
        """Filtered by company_id (not by the row id) and by the token as stored, so another
        store and a reconnected account are never marked"""
        self.assertIn("WHERE company_id = %(company_id)s", MARK_COMPANY_PAYMENT_ACCOUNT_RECONNECT)
        self.assertIn("AND access_token = %(access_token)s", MARK_COMPANY_PAYMENT_ACCOUNT_RECONNECT)
        self.assertNotIn("WHERE id =", MARK_COMPANY_PAYMENT_ACCOUNT_RECONNECT)

    def test_the_mark_only_touches_a_row_that_is_not_marked(self, unused_key):
        """The guard is in the SQL, so two refusals at once mark (and tell) only once"""
        self.assertIn("reconnect_required_at IS NULL", MARK_COMPANY_PAYMENT_ACCOUNT_RECONNECT)
        self.assertIn("LOCALTIMESTAMP", MARK_COMPANY_PAYMENT_ACCOUNT_RECONNECT)
        self.assertIn("RETURNING id", MARK_COMPANY_PAYMENT_ACCOUNT_RECONNECT)

    def test_mark_reconnect_required_rolls_back_on_error(self, unused_key):
        """A failing write is rolled back and surfaces as a RepositoryException"""
        self._cursor_mock.execute.side_effect = Exception("db down")

        with self.assertRaises(RepositoryException):
            self.sut.mark_reconnect_required(company_id=10, access_token="APP_USR-plain")

        self._conn_mock.rollback.assert_called_once()
        self._conn_mock.commit.assert_not_called()

    def test_save_rolls_back_on_error(self, unused_key):
        """A failing write is rolled back"""
        self._cursor_mock.execute.side_effect = Exception("db down")

        with self.assertRaises(RepositoryException):
            self.sut.save(_account())

        self._conn_mock.rollback.assert_called_once()
        self._conn_mock.commit.assert_not_called()

    def test_update_tokens_encrypts_and_commits(self, unused_key):
        """The renewal stores the new tokens encrypted"""
        self._cursor_mock.fetchone.return_value = self._row()

        self.sut.update_tokens(_account())

        params = self._executed(UPDATE_COMPANY_PAYMENT_ACCOUNT_TOKENS)[0]
        self.assertEqual(params["id"], 1)
        self.assertEqual(token_cipher.decrypt(params["access_token"]), "APP_USR-plain")
        self._conn_mock.commit.assert_called_once()

    def test_update_tokens_rolls_back_on_error(self, unused_key):
        """A failing write is rolled back"""
        self._cursor_mock.execute.side_effect = Exception("db down")

        with self.assertRaises(RepositoryException):
            self.sut.update_tokens(_account())

        self._conn_mock.rollback.assert_called_once()

    def test_get_by_company_id_decrypts_the_tokens(self, unused_key):
        """What is read back carries the plain tokens"""
        self._cursor_mock.fetchone.return_value = self._row()

        result = self.sut.get_by_company_id(company_id=10)

        self.assertEqual(result.access_token, "APP_USR-plain")
        self.assertEqual(result.refresh_token, "TG-plain")
        self.assertEqual(
            self._executed(GET_COMPANY_PAYMENT_ACCOUNT_BY_COMPANY_ID), [{"company_id": 10}]
        )

    def test_get_by_company_id_not_found(self, unused_key):
        """A store that never connected answers None"""
        self._cursor_mock.fetchone.return_value = None

        self.assertIsNone(self.sut.get_by_company_id(company_id=10))

    def test_get_by_company_id_error(self, unused_key):
        """A failing read surfaces as a RepositoryException"""
        self._cursor_mock.execute.side_effect = Exception("db down")

        with self.assertRaises(RepositoryException):
            self.sut.get_by_company_id(company_id=10)

        # A read that fails must not leave the shared transaction aborted for the next write.
        self._conn_mock.rollback.assert_called_once()

    def test_release_ends_the_transaction(self, unused_key):
        """A failed refund hands the connection back clean"""
        self.sut.release()

        self._conn_mock.rollback.assert_called_once()
