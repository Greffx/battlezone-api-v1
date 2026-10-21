"""
@module: test_companies_repository

The half of CompaniesRepository the audit log added: that the entries are
written on the cursor that is changing the store, and that the two writes an
undo needs refuse to go through when the store stopped looking the way the
entry left it. The reads and the plain writes are exercised through
CompaniesService, which is where their rules live.
"""

from unittest import TestCase
from unittest.mock import MagicMock

from application.domain.enums.audit_action import AuditAction
from application.domain.enums.audit_entity import AuditEntity
from application.domain.models.address import Address
from application.domain.models.audit import AuditEntry
from application.domain.models.company import Company
from infrastructure.db.queries.audit_queries import CREATE_AUDIT_ENTRY
from infrastructure.db.queries.company_queries import (
    CREATE_ADDRESS,
    CREATE_COMPANY,
    DEACTIVATE_COMPANY,
    REACTIVATE_INACTIVE_COMPANY,
    RESTORE_COMPANY_FIELD,
    UPDATE_COMPANY,
)
from infrastructure.repositories.companies_repository import CompaniesRepository
from utils.exceptions.common_exceptions import RepositoryException

ADDRESS = Address(
    street="Av Ipiranga 100", city="Porto Alegre", state="RS", zip_code="90160091"
)
ADDRESS_ROW = {
    "id": 3,
    "street": "Av Ipiranga 100",
    "city": "Porto Alegre",
    "state": "RS",
    "zip_code": "90160091",
    "latitude": None,
    "longitude": None,
}
COMPANY_ROW = {
    "id": 10,
    "organizer_id": 7,
    "address_id": 3,
    "name": "Loja Ferro",
    "email": "contato@lojaferro.com.br",
    "cnpj": "12345678000199",
    "phone": "5551999999999",
    "is_headquarters": True,
    "active": True,
}


def _company() -> Company:
    """Build the store the repository is asked to write."""
    return Company.model_validate({**COMPANY_ROW, "address": ADDRESS})


def _reverted(field: str = "name") -> AuditEntry:
    """Build the entry an undo writes."""
    return AuditEntry.reverted(
        entity=AuditEntity.COMPANY,
        entity_id=10,
        user_id=1,
        field=field,
        old_value="Loja Nova",
        new_value="Loja Ferro",
    )


class TestCompaniesRepositoryAudit(TestCase):
    """The log is written by the transaction that changes the store"""

    def setUp(self):
        self._conn_mock = MagicMock()
        self._cursor_mock = MagicMock()
        self._conn_mock.cursor.return_value.__enter__.return_value = self._cursor_mock

        self.sut = CompaniesRepository(connection=self._conn_mock)

    def _queries(self) -> list:
        """Every query the cursor was given, in order."""
        return [call.args[0] for call in self._cursor_mock.execute.call_args_list]

    def _logged(self) -> list:
        """The parameters of every audit insert the cursor got."""
        return [
            call.args[1]
            for call in self._cursor_mock.execute.call_args_list
            if call.args[0] == CREATE_AUDIT_ENTRY
        ]

    def test_a_registration_is_logged_before_the_insert_commits(self):
        """The entry points at the id this very insert generated"""
        self._cursor_mock.fetchone.side_effect = [
            ADDRESS_ROW,
            COMPANY_ROW,
            {"id": 900},
        ]

        self.sut.create(_company(), audit_user_id=1)

        self.assertEqual(
            self._queries(), [CREATE_ADDRESS, CREATE_COMPANY, CREATE_AUDIT_ENTRY]
        )
        self.assertEqual(self._logged()[0]["entity_id"], COMPANY_ROW["id"])
        self.assertEqual(self._logged()[0]["action"], "created")
        self.assertEqual(self._logged()[0]["user_id"], 1)
        self._conn_mock.commit.assert_called_once()

    def test_a_registration_with_nobody_to_log_writes_no_entry(self):
        """The backfill script and the tests that predate the log"""
        self._cursor_mock.fetchone.side_effect = [ADDRESS_ROW, COMPANY_ROW]

        self.sut.create(_company())

        self.assertEqual(self._queries(), [CREATE_ADDRESS, CREATE_COMPANY])

    def test_a_failed_registration_logs_nothing_at_all(self):
        """An entry about a store that was not created is worse than no log"""
        self._cursor_mock.execute.side_effect = Exception("boom")

        with self.assertRaises(RepositoryException):
            self.sut.create(_company(), audit_user_id=1)

        self._conn_mock.rollback.assert_called_once()
        self._conn_mock.commit.assert_not_called()

    def test_an_edit_logs_one_entry_per_field_on_the_same_cursor(self):
        """Three fields changed is three rows, and one transaction"""
        self._cursor_mock.fetchone.side_effect = [
            COMPANY_ROW,
            {"id": 900},
            {"id": 901},
        ]
        entries = [
            AuditEntry.updated(
                entity=AuditEntity.COMPANY,
                entity_id=10,
                user_id=1,
                field="name",
                old_value="Loja Antiga",
                new_value="Loja Ferro",
            ),
            AuditEntry.updated(
                entity=AuditEntity.COMPANY,
                entity_id=10,
                user_id=1,
                field="phone",
                old_value=None,
                new_value="5551999999999",
            ),
        ]

        self.sut.update(_company(), audit=entries)

        self.assertEqual(
            self._queries(),
            [UPDATE_COMPANY, CREATE_AUDIT_ENTRY, CREATE_AUDIT_ENTRY],
        )
        self.assertEqual(
            [params["field"] for params in self._logged()], ["name", "phone"]
        )

    def test_an_edit_with_nothing_to_log_writes_no_entry(self):
        """The ordinary case of a form saved without a change"""
        self._cursor_mock.fetchone.side_effect = [COMPANY_ROW]

        self.sut.update(_company(), audit=[])

        self.assertEqual(self._queries(), [UPDATE_COMPANY])

    def test_a_deactivation_is_logged_on_the_same_cursor(self):
        """What makes "excluir loja" undoable at all"""
        self._cursor_mock.fetchone.side_effect = [{"id": 900}]

        self.sut.deactivate(
            10,
            audit=AuditEntry.deactivated(
                entity=AuditEntity.COMPANY, entity_id=10, user_id=1
            ),
        )

        self.assertEqual(self._queries(), [DEACTIVATE_COMPANY, CREATE_AUDIT_ENTRY])
        self.assertEqual(self._logged()[0]["action"], "deactivated")


class TestCompaniesRepositoryUndo(TestCase):
    """The two guarded writes an undo needs"""

    def setUp(self):
        self._conn_mock = MagicMock()
        self._cursor_mock = MagicMock()
        self._conn_mock.cursor.return_value.__enter__.return_value = self._cursor_mock

        self.sut = CompaniesRepository(connection=self._conn_mock)

    def _queries(self) -> list:
        """Every query the cursor was given, in order."""
        return [call.args[0] for call in self._cursor_mock.execute.call_args_list]

    def test_a_store_that_is_still_inactive_comes_back_and_is_logged(self):
        """One transaction: the store is active and the log says who did it"""
        self._cursor_mock.rowcount = 1
        self._cursor_mock.fetchone.return_value = {"id": 901}

        result = self.sut.reactivate(10, audit=_reverted(field=None))

        self.assertEqual(result, 901)
        self.assertEqual(
            self._queries(), [REACTIVATE_INACTIVE_COMPANY, CREATE_AUDIT_ENTRY]
        )
        self._conn_mock.commit.assert_called_once()

    def test_a_store_that_came_back_already_is_refused_without_a_log(self):
        """Writing nothing is how the statement refuses it"""
        self._cursor_mock.rowcount = 0

        result = self.sut.reactivate(10, audit=_reverted(field=None))

        self.assertIsNone(result)
        self.assertEqual(self._queries(), [REACTIVATE_INACTIVE_COMPANY])
        self._conn_mock.rollback.assert_called_once()
        self._conn_mock.commit.assert_not_called()

    def test_a_field_that_still_holds_what_it_left_is_put_back_and_logged(self):
        """The undo and its entry commit together or not at all"""
        self._cursor_mock.rowcount = 1
        self._cursor_mock.fetchone.return_value = {"id": 901}

        result = self.sut.restore_field(
            company_id=10,
            field="name",
            value="Loja Ferro",
            expected="Loja Nova",
            audit=_reverted(),
        )

        self.assertEqual(result, 901)
        self.assertEqual(
            self._queries(), [RESTORE_COMPANY_FIELD["name"], CREATE_AUDIT_ENTRY]
        )
        self.assertEqual(
            self._cursor_mock.execute.call_args_list[0].args[1],
            {"id": 10, "value": "Loja Ferro", "expected": "Loja Nova"},
        )

    def test_a_field_that_moved_in_the_meantime_is_refused_without_a_log(self):
        """Refusing beats overwriting an edit this undo knows nothing about"""
        self._cursor_mock.rowcount = 0

        result = self.sut.restore_field(
            company_id=10,
            field="name",
            value="Loja Ferro",
            expected="Loja Nova",
            audit=_reverted(),
        )

        self.assertIsNone(result)
        self.assertEqual(self._queries(), [RESTORE_COMPANY_FIELD["name"]])
        self._conn_mock.rollback.assert_called_once()

    def test_the_guard_compares_a_null_as_a_value_and_not_as_unknown(self):
        """A store that never had a phone has to match on NULL"""
        for field, query in RESTORE_COMPANY_FIELD.items():
            with self.subTest(field=field):
                self.assertIn(f"{field} IS NOT DISTINCT FROM %(expected)s", query)

    def test_only_the_undoable_fields_have_a_statement(self):
        """A column name is never built out of a row of the log"""
        self.assertEqual(
            sorted(RESTORE_COMPANY_FIELD), ["email", "name", "phone"]
        )

    def test_a_field_with_no_statement_is_refused_before_anything_is_written(self):
        """The last line of defence of the field whitelist"""
        with self.assertRaises(RepositoryException):
            self.sut.restore_field(
                company_id=10,
                field="cnpj",
                value="1",
                expected="2",
                audit=_reverted(field="cnpj"),
            )

        self._cursor_mock.execute.assert_not_called()

    def test_a_failed_undo_writes_nothing(self):
        """The entry and the change go together, including into the rollback"""
        self._cursor_mock.execute.side_effect = Exception("boom")

        for call in (
            lambda: self.sut.reactivate(10, audit=_reverted(field=None)),
            lambda: self.sut.restore_field(
                company_id=10,
                field="name",
                value="Loja Ferro",
                expected="Loja Nova",
                audit=_reverted(),
            ),
        ):
            with self.subTest(call=call):
                with self.assertRaises(RepositoryException):
                    call()

        self._conn_mock.commit.assert_not_called()


class TestRestoredFieldAction(TestCase):
    """What the entry of an undo says it did"""

    def test_the_entry_of_an_undo_is_a_reversal(self):
        """Nothing is deleted: the undo is a line of the history too"""
        self.assertEqual(_reverted().action, AuditAction.REVERTED)
