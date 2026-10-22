"""
@module: test_store_credits_repository
"""

from datetime import datetime
from unittest import TestCase
from unittest.mock import MagicMock

from application.domain.enums.store_credit_reason import StoreCreditReason
from application.domain.models.store_credit import StoreCreditEntry
from infrastructure.db.queries.store_credit_queries import (
    CREATE_STORE_CREDIT_ENTRY_IF_COVERED,
    GET_LAST_STORE_CREDIT_ENTRY_ID,
    GET_STORE_CREDIT_BALANCE,
    GET_STORE_CREDIT_ENTRY_BY_ID,
    LIST_STORE_CREDIT_BALANCES_BY_PLAYER,
    LIST_STORE_CREDIT_ENTRIES,
    LOCK_PLAYER_FOR_CREDIT,
    SEARCH_STORE_CREDIT_BALANCES_BY_COMPANY,
)
from infrastructure.db.queries.shared_fragments import (
    ACTOR_DISPLAY_NAME,
    ACTOR_PROFILE_JOINS,
)
from infrastructure.repositories.store_credits_repository import (
    StoreCreditsRepository,
    entry_params,
    escape_like,
)
from utils.exceptions.common_exceptions import RepositoryException

WHEN = datetime(2026, 3, 1, 19, 30)


def _entry(**overrides) -> StoreCreditEntry:
    """Build a movement about to be written at the counter."""
    data = {
        "company_id": 10,
        "player_id": 40,
        "amount_cents": -2500,
        "reason": StoreCreditReason.REDEMPTION,
        "note": "Booster de Magic",
        "created_by": 1,
    }
    data.update(overrides)
    return StoreCreditEntry(**data)


def _entry_row(**overrides) -> dict:
    """Build a store_credit_entry row as the cursor hands it over."""
    row = {
        "id": 500,
        "company_id": 10,
        "player_id": 40,
        "amount_cents": -2500,
        "reason": "redemption",
        "note": "Booster de Magic",
        "created_by": 1,
        "tournament_id": None,
        "created_at": WHEN,
        "tournament_name": None,
        "created_by_name": "Matheus",
    }
    row.update(overrides)
    return row


def _balance_row(**overrides) -> dict:
    """Build a grouped balance row, company and address joined in."""
    row = {
        "id": 10,
        "organizer_id": 7,
        "address_id": 3,
        "name": "Loja Ferro",
        "email": "contato@lojaferro.com.br",
        "cnpj": "12345678000199",
        "phone": "5551999999999",
        "is_headquarters": True,
        "active": True,
        "street": "Av Ipiranga 100",
        "city": "Porto Alegre",
        "state": "RS",
        "zip_code": "90160091",
        "latitude": None,
        "longitude": None,
        "balance_cents": 7500,
    }
    row.update(overrides)
    return row


class TestStoreCreditsRepository(TestCase):
    """Tests for StoreCreditsRepository"""

    def setUp(self):
        self._conn_mock = MagicMock()
        self._cursor_mock = MagicMock()
        self._conn_mock.cursor.return_value.__enter__.return_value = self._cursor_mock

        self.sut = StoreCreditsRepository(connection=self._conn_mock)

    def _executed(self, query: str) -> list:
        """The parameters of every call the cursor got for one query."""
        return [
            call.args[1]
            for call in self._cursor_mock.execute.call_args_list
            if call.args[0] == query
        ]

    def _queries(self) -> list:
        """Every query the cursor was given, in order."""
        return [call.args[0] for call in self._cursor_mock.execute.call_args_list]

    def test_get_balance_reads_the_sum_of_the_movements(self):
        """There is no balance column: the sum is the balance"""
        self._cursor_mock.fetchone.return_value = {"balance_cents": 7500}

        result = self.sut.get_balance(company_id=10, player_id=40)

        self.assertEqual(result, 7500)
        self.assertEqual(
            self._executed(GET_STORE_CREDIT_BALANCE),
            [{"company_id": 10, "player_id": 40}],
        )

    def test_get_balance_of_a_player_with_no_movement(self):
        """COALESCE answers zero, so no caller has to handle a null"""
        self._cursor_mock.fetchone.return_value = {"balance_cents": 0}

        self.assertEqual(self.sut.get_balance(company_id=10, player_id=40), 0)

    def test_get_balance_wraps_a_failure(self):
        """A read that blows up leaves the layer as a RepositoryException"""
        self._cursor_mock.execute.side_effect = Exception("boom")

        with self.assertRaises(RepositoryException):
            self.sut.get_balance(company_id=10, player_id=40)

    def test_list_balances_builds_the_store_and_its_address(self):
        """The wallet is drawn from this row alone, address included"""
        self._cursor_mock.fetchall.return_value = [_balance_row()]

        result = self.sut.list_balances_by_player(player_id=40)

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].balance_cents, 7500)
        self.assertEqual(result[0].company.id, 10)
        self.assertEqual(result[0].company.name, "Loja Ferro")
        self.assertEqual(result[0].company.address.city, "Porto Alegre")
        self.assertEqual(
            self._executed(LIST_STORE_CREDIT_BALANCES_BY_PLAYER),
            [{"player_id": 40}],
        )

    def test_list_balances_of_a_player_with_nothing_anywhere(self):
        """An empty wallet is an empty list, not a failure"""
        self._cursor_mock.fetchall.return_value = []

        self.assertEqual(self.sut.list_balances_by_player(player_id=40), [])

    def test_list_entries_reads_the_statement_with_its_joins(self):
        """The tournament and the author of a movement come from the joins"""
        self._cursor_mock.fetchall.return_value = [
            _entry_row(
                amount_cents=1000,
                reason="tournament_cashback",
                note=None,
                created_by=None,
                tournament_id=30,
                tournament_name="Cup do Bairro",
                created_by_name=None,
            )
        ]

        result = self.sut.list_entries(company_id=10, player_id=40)

        self.assertEqual(result[0].reason, StoreCreditReason.TOURNAMENT_CASHBACK)
        self.assertEqual(result[0].tournament_name, "Cup do Bairro")
        self.assertIsNone(result[0].created_by_name)
        self.assertEqual(
            self._executed(LIST_STORE_CREDIT_ENTRIES),
            [{"company_id": 10, "player_id": 40}],
        )

    def test_the_statement_names_the_profile_and_not_the_account(self):
        """Who keyed a movement in is named as the screen names them.

        `organizer` and `player` each keep a `name` of their own, copied from
        `users` when the profile is created, and the interface shows that one
        everywhere: the same screen that writes "Organizador - Matheus" in the
        navbar cannot credit the movement to an account called "teste". The
        account name stays last, for whoever has no profile at all.
        """
        self.assertIn(
            ACTOR_DISPLAY_NAME + " AS created_by_name", LIST_STORE_CREDIT_ENTRIES
        )
        self.assertIn(ACTOR_PROFILE_JOINS.strip(), LIST_STORE_CREDIT_ENTRIES)
        self.assertNotIn("u.name AS created_by_name", LIST_STORE_CREDIT_ENTRIES)

    def test_the_account_is_the_last_resort_and_not_dropped(self):
        """A user with no profile still has to come back with a name.

        Not every account has an organizer or a player row, so the COALESCE
        keeps `u.name` at the end. Dropping it would answer the counter with
        an empty column instead of a worse name.
        """
        self.assertTrue(ACTOR_DISPLAY_NAME.endswith("u.name)"), ACTOR_DISPLAY_NAME)
        self.assertIn(
            ACTOR_DISPLAY_NAME + " AS created_by_name", GET_STORE_CREDIT_ENTRY_BY_ID
        )

    def test_search_balances_wraps_the_term_in_a_like_pattern(self):
        """The organizer types a piece of a name, not the whole of it"""
        self._cursor_mock.fetchall.return_value = []

        self.sut.search_balances_by_company(company_id=10, term="gil")

        self.assertEqual(
            self._executed(SEARCH_STORE_CREDIT_BALANCES_BY_COMPANY),
            [{"company_id": 10, "pattern": "%gil%"}],
        )

    def test_search_balances_without_a_term_asks_for_every_customer(self):
        """A null pattern is how the statement says "no search box filled in" """
        self._cursor_mock.fetchall.return_value = []

        self.sut.search_balances_by_company(company_id=10)

        self.assertEqual(
            self._executed(SEARCH_STORE_CREDIT_BALANCES_BY_COMPANY),
            [{"company_id": 10, "pattern": None}],
        )

    def test_search_balances_escapes_the_like_metacharacters(self):
        """A single % must not list every customer of the store"""
        self._cursor_mock.fetchall.return_value = []

        self.sut.search_balances_by_company(company_id=10, term="100%_a")

        self.assertEqual(
            self._executed(SEARCH_STORE_CREDIT_BALANCES_BY_COMPANY),
            [{"company_id": 10, "pattern": "%100\\%\\_a%"}],
        )

    def test_search_balances_builds_one_row_per_player(self):
        """What the counter reads: a name and what is left of their credit"""
        self._cursor_mock.fetchall.return_value = [
            {"player_id": 40, "player_name": "Gilson", "balance_cents": 0}
        ]

        result = self.sut.search_balances_by_company(company_id=10, term="gil")

        self.assertEqual(result[0].player_id, 40)
        self.assertEqual(result[0].player_name, "Gilson")
        self.assertEqual(result[0].balance_cents, 0)

    def test_add_entry_locks_the_player_before_the_guarded_insert(self):
        """Two sales at once must not both fit inside the same balance.

        The guard in the insert reads the sum in its own snapshot, so without
        the lock both statements would see the balance they started from. The
        order of the two is the whole protection, which is why it is pinned.
        """
        self._cursor_mock.rowcount = 1
        self._cursor_mock.fetchone.side_effect = [{"id": 500}, _entry_row()]

        self.sut.add_entry(_entry())

        self.assertEqual(
            self._queries(),
            [
                LOCK_PLAYER_FOR_CREDIT,
                CREATE_STORE_CREDIT_ENTRY_IF_COVERED,
                GET_STORE_CREDIT_ENTRY_BY_ID,
            ],
        )
        self.assertEqual(
            self._executed(LOCK_PLAYER_FOR_CREDIT), [{"player_id": 40}]
        )

    def test_add_entry_writes_the_movement_and_rereads_it(self):
        """The answer is the stored row, with the joined names filled in"""
        self._cursor_mock.rowcount = 1
        self._cursor_mock.fetchone.side_effect = [{"id": 500}, _entry_row()]

        result = self.sut.add_entry(_entry())

        self.assertEqual(result.id, 500)
        self.assertEqual(result.amount_cents, -2500)
        self.assertEqual(result.reason, StoreCreditReason.REDEMPTION)
        self.assertEqual(result.created_by_name, "Matheus")
        self.assertEqual(result.created_at, WHEN)
        self._conn_mock.commit.assert_called_once()

    def test_add_entry_dates_the_movement_from_the_platform_clock(self):
        """Never CURRENT_TIMESTAMP: the columns are naive local time"""
        self._cursor_mock.rowcount = 1
        self._cursor_mock.fetchone.side_effect = [{"id": 500}, _entry_row()]

        self.sut.add_entry(_entry())

        written = self._executed(CREATE_STORE_CREDIT_ENTRY_IF_COVERED)[0]

        self.assertIsNotNone(written["created_at"])
        self.assertIsNone(written["created_at"].tzinfo)

    def test_add_entry_refused_by_the_guard_writes_nothing(self):
        """The statement wrote no row, so the balance never went negative"""
        self._cursor_mock.rowcount = 0

        result = self.sut.add_entry(_entry())

        self.assertIsNone(result)
        self._conn_mock.rollback.assert_called_once()
        self._conn_mock.commit.assert_not_called()

    def test_add_entry_rolls_back_a_failing_transaction(self):
        """A half-written movement is money nobody can account for"""
        self._cursor_mock.rowcount = 1
        self._cursor_mock.fetchone.side_effect = Exception("boom")

        with self.assertRaises(RepositoryException):
            self.sut.add_entry(_entry())

        self._conn_mock.rollback.assert_called_once()


class TestStoreCreditHelpers(TestCase):
    """The two pure helpers the repository and the tournament close share"""

    def test_entry_params_binds_every_column(self):
        """The close writes these rows too, so one spelling serves both"""
        params = entry_params(
            StoreCreditEntry(
                company_id=10,
                player_id=40,
                amount_cents=1000,
                reason=StoreCreditReason.TOURNAMENT_CASHBACK,
                tournament_id=30,
                created_at=WHEN,
            )
        )

        self.assertEqual(
            params,
            {
                "company_id": 10,
                "player_id": 40,
                "amount_cents": 1000,
                "reason": "tournament_cashback",
                "note": None,
                "created_by": None,
                "tournament_id": 30,
                "created_at": WHEN,
            },
        )

    def test_entry_params_stores_the_reason_as_a_plain_string(self):
        """The column is a VARCHAR, not a database enum"""
        params = entry_params(_entry(reason=StoreCreditReason.ADJUSTMENT))

        self.assertIsInstance(params["reason"], str)
        self.assertEqual(params["reason"], "adjustment")

    def test_escape_like_escapes_the_backslash_first(self):
        """Otherwise it would escape the escapes added after it"""
        self.assertEqual(escape_like("a\\b%c_d"), "a\\\\b\\%c\\_d")

    def test_escape_like_leaves_an_ordinary_name_alone(self):
        """Most names carry none of the three characters"""
        self.assertEqual(escape_like("Gilson"), "Gilson")


class TestStoreCreditReversal(TestCase):
    """Reading a movement back, and writing the opposite of it"""

    def setUp(self):
        self._conn_mock = MagicMock()
        self._cursor_mock = MagicMock()
        self._conn_mock.cursor.return_value.__enter__.return_value = self._cursor_mock

        self.sut = StoreCreditsRepository(connection=self._conn_mock)

    def _executed(self, query: str) -> list:
        """The parameters of every call the cursor got for one query."""
        return [
            call.args[1]
            for call in self._cursor_mock.execute.call_args_list
            if call.args[0] == query
        ]

    def _queries(self) -> list:
        """Every query the cursor was given, in order."""
        return [call.args[0] for call in self._cursor_mock.execute.call_args_list]

    def test_get_entry_reads_one_movement_with_its_joined_names(self):
        """The undo needs the amount and the reason of what it reverses"""
        self._cursor_mock.fetchone.return_value = _entry_row()

        result = self.sut.get_entry(entry_id=500)

        self.assertEqual(result.id, 500)
        self.assertEqual(result.amount_cents, -2500)
        self.assertEqual(self._executed(GET_STORE_CREDIT_ENTRY_BY_ID), [{"id": 500}])

    def test_get_entry_answers_none_when_there_is_no_such_movement(self):
        """The service turns that into a 404 of its own"""
        self._cursor_mock.fetchone.return_value = None

        self.assertIsNone(self.sut.get_entry(entry_id=500))

    def test_the_last_movement_is_read_by_the_pair(self):
        """The key of every read of this table is (company, player)"""
        self._cursor_mock.fetchone.return_value = {"last_id": 501}

        result = self.sut.get_last_entry_id(company_id=10, player_id=40)

        self.assertEqual(result, 501)
        self.assertEqual(
            self._executed(GET_LAST_STORE_CREDIT_ENTRY_ID),
            [{"company_id": 10, "player_id": 40}],
        )

    def test_a_player_with_no_movement_has_no_last_one(self):
        """MAX over nothing is null, and nothing is undoable"""
        self._cursor_mock.fetchone.return_value = {"last_id": None}

        self.assertIsNone(self.sut.get_last_entry_id(company_id=10, player_id=40))

    def test_a_reversal_checks_the_last_movement_inside_the_lock(self):
        """Two undos arriving together would otherwise both reverse it.

        The order is the whole protection: the lock serializes the player, the
        read of the last movement then sees whatever was written a millisecond
        earlier, and only then is the opposite movement inserted.
        """
        self._cursor_mock.rowcount = 1
        self._cursor_mock.fetchone.side_effect = [
            {"last_id": 500},
            {"id": 501},
            _entry_row(id=501, amount_cents=2500, reason="adjustment"),
        ]

        result = self.sut.add_reversal(
            _entry(amount_cents=2500, reason=StoreCreditReason.ADJUSTMENT),
            undone_id=500,
        )

        self.assertEqual(result.id, 501)
        self.assertEqual(
            self._queries(),
            [
                LOCK_PLAYER_FOR_CREDIT,
                GET_LAST_STORE_CREDIT_ENTRY_ID,
                CREATE_STORE_CREDIT_ENTRY_IF_COVERED,
                GET_STORE_CREDIT_ENTRY_BY_ID,
            ],
        )
        self._conn_mock.commit.assert_called_once()

    def test_a_movement_that_is_no_longer_the_last_one_writes_nothing(self):
        """A sale was rung up between the decision and this write"""
        self._cursor_mock.rowcount = 1
        self._cursor_mock.fetchone.side_effect = [{"last_id": 502}]

        result = self.sut.add_reversal(
            _entry(amount_cents=2500, reason=StoreCreditReason.ADJUSTMENT),
            undone_id=500,
        )

        self.assertIsNone(result)
        self.assertEqual(
            self._queries(), [LOCK_PLAYER_FOR_CREDIT, GET_LAST_STORE_CREDIT_ENTRY_ID]
        )
        self._conn_mock.rollback.assert_called_once()
        self._conn_mock.commit.assert_not_called()

    def test_a_reversal_that_would_overdraw_the_balance_writes_nothing(self):
        """The same guard every movement goes through, and the same refusal"""
        self._cursor_mock.rowcount = 0
        self._cursor_mock.fetchone.side_effect = [{"last_id": 500}]

        result = self.sut.add_reversal(
            _entry(amount_cents=-2500, reason=StoreCreditReason.ADJUSTMENT),
            undone_id=500,
        )

        self.assertIsNone(result)
        self._conn_mock.rollback.assert_called_once()
        self._conn_mock.commit.assert_not_called()

    def test_a_reversal_rolls_back_a_failing_transaction(self):
        """A half-written movement is money nobody can account for"""
        self._cursor_mock.rowcount = 1
        self._cursor_mock.fetchone.side_effect = Exception("boom")

        with self.assertRaises(RepositoryException):
            self.sut.add_reversal(_entry(), undone_id=500)

        self._conn_mock.rollback.assert_called_once()
