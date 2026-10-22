"""
@module: test_audit_repository
"""

from datetime import datetime
from unittest import TestCase
from unittest.mock import MagicMock

from application.domain.enums.audit_action import AuditAction
from application.domain.enums.audit_entity import AuditEntity
from application.domain.models.audit import AuditEntry
from infrastructure.db.queries.audit_queries import (
    CREATE_AUDIT_ENTRY,
    GET_AUDIT_ENTRY_BY_ID,
    GET_LAST_AUDIT_ENTRY_ID,
    LIST_AUDIT_ENTRIES_BY_ENTITY,
    LIST_COMPANY_AUDIT_ENTRIES_BY_ORGANIZER,
)
from infrastructure.db.queries.shared_fragments import (
    ACTOR_DISPLAY_NAME,
    ACTOR_PROFILE_JOINS,
)
from infrastructure.repositories.audit_repository import (
    AuditRepository,
    audit_params,
    write_audit,
)
from utils.exceptions.common_exceptions import RepositoryException

WHEN = datetime(2026, 3, 1, 19, 30)


def _entry_row(**overrides) -> dict:
    """Build an audit_entry row as the cursor hands it over."""
    row = {
        "id": 900,
        "entity": "company",
        "entity_id": 10,
        "user_id": 1,
        "action": "updated",
        "field": "name",
        "old_value": "Loja Ferro",
        "new_value": "Loja Nova",
        "created_at": WHEN,
        "user_name": "Matheus",
    }
    row.update(overrides)
    return row


class TestAuditRepository(TestCase):
    """Tests for AuditRepository"""

    def setUp(self):
        self._conn_mock = MagicMock()
        self._cursor_mock = MagicMock()
        self._conn_mock.cursor.return_value.__enter__.return_value = self._cursor_mock

        self.sut = AuditRepository(connection=self._conn_mock)

    def _executed(self, query: str) -> list:
        """The parameters of every call the cursor got for one query."""
        return [
            call.args[1]
            for call in self._cursor_mock.execute.call_args_list
            if call.args[0] == query
        ]

    def test_get_by_id_reads_the_entry_with_the_name_behind_it(self):
        """An id answers nothing: the screen asks who did this"""
        self._cursor_mock.fetchone.return_value = _entry_row()

        result = self.sut.get_by_id(entry_id=900)

        self.assertEqual(result.id, 900)
        self.assertEqual(result.user_name, "Matheus")
        self.assertEqual(self._executed(GET_AUDIT_ENTRY_BY_ID), [{"id": 900}])

    def test_get_by_id_answers_none_when_there_is_no_such_entry(self):
        """The service turns that into a 404 of its own"""
        self._cursor_mock.fetchone.return_value = None

        self.assertIsNone(self.sut.get_by_id(entry_id=900))

    def test_the_history_of_a_record_is_read_by_the_pair(self):
        """The key of the log is the kind of record and its id"""
        self._cursor_mock.fetchall.return_value = [_entry_row()]

        result = self.sut.list_by_entity(entity=AuditEntity.COMPANY, entity_id=10)

        self.assertEqual(len(result), 1)
        self.assertEqual(
            self._executed(LIST_AUDIT_ENTRIES_BY_ENTITY),
            [{"entity": "company", "entity_id": 10}],
        )

    def test_the_history_of_a_record_is_ordered_by_the_id_descending(self):
        """Which entry is the last one is a rule, not a presentation choice"""
        self.assertIn("ORDER BY a.id DESC", LIST_AUDIT_ENTRIES_BY_ENTITY)

    def test_a_record_with_no_history_answers_an_empty_list(self):
        """A store registered before the log existed has nothing to show"""
        self._cursor_mock.fetchall.return_value = []

        self.assertEqual(
            self.sut.list_by_entity(entity=AuditEntity.COMPANY, entity_id=10), []
        )

    def test_the_log_of_an_organizer_names_the_store_of_every_line(self):
        """The entries of several stores are mixed in this one"""
        self._cursor_mock.fetchall.return_value = [
            _entry_row(company_name="Loja Ferro")
        ]

        result = self.sut.list_companies_by_organizer(organizer_id=7)

        self.assertEqual(result[0].company_name, "Loja Ferro")
        self.assertEqual(
            self._executed(LIST_COMPANY_AUDIT_ENTRIES_BY_ORGANIZER),
            [{"entity": "company", "organizer_id": 7}],
        )

    def test_the_log_of_an_organizer_is_not_filtered_by_active(self):
        """The deactivation of a store is the entry they came looking for"""
        self.assertNotIn("c.active", LIST_COMPANY_AUDIT_ENTRIES_BY_ORGANIZER)

    def test_the_log_of_an_organizer_is_owned_through_the_company(self):
        """An entity_id is not ownership: this join is what makes it so"""
        self.assertIn(
            "c.organizer_id = %(organizer_id)s",
            LIST_COMPANY_AUDIT_ENTRIES_BY_ORGANIZER,
        )

    def test_the_log_names_the_profile_and_not_the_account(self):
        """The log identifies the actor with the name the screen shows.

        `organizer` and `player` each keep a `name` of their own, copied from
        `users` when the profile is created, so the two drift apart: the same
        screen whose navbar reads "Organizador - Matheus" was writing "teste
        mudou o telefone de...". A name the reader has never seen identifies
        nobody, which is the one thing a log of changes cannot do.
        """
        self.assertIn(
            ACTOR_DISPLAY_NAME + " AS user_name", LIST_AUDIT_ENTRIES_BY_ENTITY
        )
        self.assertIn(ACTOR_PROFILE_JOINS.strip(), LIST_AUDIT_ENTRIES_BY_ENTITY)
        self.assertNotIn("u.name AS user_name", LIST_AUDIT_ENTRIES_BY_ENTITY)
        self.assertIn(
            ACTOR_DISPLAY_NAME + " AS user_name", GET_AUDIT_ENTRY_BY_ID
        )

    def test_the_log_of_an_organizer_names_the_actor_the_same_way(self):
        """Both reads feed the same screen, so one spelling of the rule.

        The log of one store and the log of every store are two statements
        behind one list. With the rule written in only one of them, the two
        would disagree about who the person is.
        """
        self.assertIn(
            ACTOR_DISPLAY_NAME + " AS user_name",
            LIST_COMPANY_AUDIT_ENTRIES_BY_ORGANIZER,
        )
        self.assertIn(
            ACTOR_PROFILE_JOINS.strip(), LIST_COMPANY_AUDIT_ENTRIES_BY_ORGANIZER
        )
        self.assertNotIn(
            "u.name AS user_name", LIST_COMPANY_AUDIT_ENTRIES_BY_ORGANIZER
        )

    def test_the_account_is_the_last_resort_and_not_dropped(self):
        """A user with no profile still has to come back with a name.

        `user_id` is mandatory, so every entry has an account behind it, but
        not every account has an organizer or a player row. The COALESCE keeps
        `u.name` at the end: a worse name beats an empty column.
        """
        self.assertTrue(ACTOR_DISPLAY_NAME.endswith("u.name)"), ACTOR_DISPLAY_NAME)
        self.assertIn("LEFT JOIN organizer", ACTOR_PROFILE_JOINS)
        self.assertIn("LEFT JOIN player", ACTOR_PROFILE_JOINS)

    def test_the_last_entry_of_a_record_is_read_by_the_pair(self):
        """Asked again by the undo, because the rule is about the present"""
        self._cursor_mock.fetchone.return_value = {"last_id": 901}

        result = self.sut.get_last_entry_id(
            entity=AuditEntity.COMPANY, entity_id=10
        )

        self.assertEqual(result, 901)
        self.assertEqual(
            self._executed(GET_LAST_AUDIT_ENTRY_ID),
            [{"entity": "company", "entity_id": 10}],
        )

    def test_a_record_with_no_history_has_no_last_entry(self):
        """MAX over nothing is null, and nothing is undoable"""
        self._cursor_mock.fetchone.return_value = {"last_id": None}

        self.assertIsNone(
            self.sut.get_last_entry_id(entity=AuditEntity.COMPANY, entity_id=10)
        )

    def test_a_failed_read_is_raised_as_a_repository_exception(self):
        """The log is read on screens that must say so instead of guessing"""
        self._cursor_mock.execute.side_effect = Exception("boom")

        for call in (
            lambda: self.sut.get_by_id(entry_id=900),
            lambda: self.sut.list_by_entity(entity=AuditEntity.COMPANY, entity_id=10),
            lambda: self.sut.list_companies_by_organizer(organizer_id=7),
            lambda: self.sut.get_last_entry_id(
                entity=AuditEntity.COMPANY, entity_id=10
            ),
        ):
            with self.subTest(call=call):
                with self.assertRaises(RepositoryException):
                    call()


class TestAuditParams(TestCase):
    """What the insert is given"""

    def test_every_column_of_the_row_is_bound(self):
        """One spelling of this row, shared by every writer"""
        params = audit_params(
            AuditEntry(
                entity=AuditEntity.COMPANY,
                entity_id=10,
                user_id=1,
                action=AuditAction.UPDATED,
                field="name",
                old_value="Loja Ferro",
                new_value="Loja Nova",
                created_at=WHEN,
            )
        )

        self.assertEqual(
            params,
            {
                "entity": "company",
                "entity_id": 10,
                "user_id": 1,
                "action": "updated",
                "field": "name",
                "old_value": "Loja Ferro",
                "new_value": "Loja Nova",
                "created_at": WHEN,
            },
        )

    def test_the_enums_are_bound_as_the_words_they_read_as(self):
        """The column is a VARCHAR and the values are stored unabbreviated"""
        params = audit_params(
            AuditEntry(
                entity=AuditEntity.COMPANY,
                entity_id=10,
                user_id=1,
                action=AuditAction.DEACTIVATED,
            )
        )

        self.assertEqual(params["entity"], "company")
        self.assertEqual(params["action"], "deactivated")

    def test_an_entry_with_no_date_is_dated_from_the_platform_clock(self):
        """Never from the column default, which is the database clock"""
        params = audit_params(
            AuditEntry(
                entity=AuditEntity.COMPANY,
                entity_id=10,
                user_id=1,
                action=AuditAction.CREATED,
                created_at=None,
            )
        )

        self.assertIsNotNone(params["created_at"])
        self.assertIsNone(params["created_at"].tzinfo)


class TestWriteAudit(TestCase):
    """Writing the log on the cursor that is changing the record"""

    def setUp(self):
        self.cursor = MagicMock()
        self.cursor.fetchone.side_effect = [{"id": 900}, {"id": 901}]

    def test_the_entries_are_written_on_the_cursor_it_is_given(self):
        """An entry and the change it describes commit together or not at all"""
        entries = [
            AuditEntry.updated(
                entity=AuditEntity.COMPANY,
                entity_id=10,
                user_id=1,
                field="name",
                old_value="Loja Ferro",
                new_value="Loja Nova",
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

        result = write_audit(self.cursor, entries)

        self.assertEqual(
            [call.args[0] for call in self.cursor.execute.call_args_list],
            [CREATE_AUDIT_ENTRY, CREATE_AUDIT_ENTRY],
        )
        self.assertEqual(result, 901)

    def test_nothing_to_log_writes_nothing(self):
        """An edit where nothing really changed is the ordinary case"""
        self.assertIsNone(write_audit(self.cursor, []))
        self.cursor.execute.assert_not_called()
