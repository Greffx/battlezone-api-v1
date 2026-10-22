"""
@module: test_audit_entry
"""

import re
from pathlib import Path
from unittest import TestCase
from xml.etree import ElementTree

from application.domain.enums.audit_action import UNDOABLE_ACTIONS, AuditAction
from application.domain.enums.audit_entity import AuditEntity
from application.domain.models.address import Address
from application.domain.models.audit import (
    COMPANY_AUDITED_FIELDS,
    UNDOABLE_COMPANY_FIELDS,
    AuditEntry,
    company_audit_value,
    to_audit_value,
)
from application.domain.models.company import Company

CHANGELOGS = Path("src/infrastructure/db/migrations/changelogs")
CHANGELOG = CHANGELOGS / "022-audit-entry.xml"
LIQUIBASE_NS = "{http://www.liquibase.org/xml/ns/dbchangelog}"

# The widths of audit_entry, written out here rather than read from anywhere:
# this is the test that fails when a value outgrows its column, and reading the
# numbers from the same place the code reads them would make the check agree
# with itself.
ENTITY_COLUMN_WIDTH = 30
ACTION_COLUMN_WIDTH = 20
FIELD_COLUMN_WIDTH = 40
VALUE_COLUMN_WIDTH = 255

ADDRESS = Address(
    street="Av Ipiranga 100", city="Porto Alegre", state="RS", zip_code="90160091"
)


def _declared_width(column: str, changelog: Path = CHANGELOG) -> int:
    """Width of a VARCHAR column as a changeSet declares it to Postgres."""
    declared = re.search(
        rf'name="{column}" type="VARCHAR\((\d+)\)"',
        changelog.read_text(encoding="utf-8"),
    )

    assert declared is not None, f"the changeSet no longer declares `{column}`"

    return int(declared.group(1))


def _table_names() -> set:
    """Every table this schema creates, as the changeSets name them."""
    names = set()

    for changelog in sorted(CHANGELOGS.glob("*.xml")):
        root = ElementTree.parse(changelog).getroot()
        names.update(
            element.get("tableName")
            for element in root.iter(f"{LIQUIBASE_NS}createTable")
        )

    return names


def _column_names() -> set:
    """Every column name this schema declares, in any table."""
    names = set()

    for changelog in sorted(CHANGELOGS.glob("*.xml")):
        root = ElementTree.parse(changelog).getroot()
        names.update(
            element.get("name") for element in root.iter(f"{LIQUIBASE_NS}column")
        )

    return names - {None}


def _company_columns() -> dict:
    """The columns of `company`, by name, with the type they were declared as.

    Read out of the changeSets that build the table — the creation in 001 and
    the columns 002 adds — because the question this answers is what Postgres
    was told, and that is the only place it is written down.
    """
    columns = {}

    for changelog in sorted(CHANGELOGS.glob("*.xml")):
        root = ElementTree.parse(changelog).getroot()

        for tag in ("createTable", "addColumn"):
            for element in root.iter(f"{LIQUIBASE_NS}{tag}"):
                if element.get("tableName") != "company":
                    continue

                for column in element.iter(f"{LIQUIBASE_NS}column"):
                    columns[column.get("name")] = column.get("type")

    return columns


class TestAuditColumnWidths(TestCase):
    """The columns of audit_entry against the widest value they will hold"""

    def test_every_entity_fits_the_column_it_is_stored_in(self):
        """A value longer than the column is refused by Postgres on insert.

        This is not hypothetical: tournament_prize.kind was declared
        VARCHAR(10), `store_credit` did not fit, and the value is stored as
        the abbreviated `credit` to this day.
        """
        too_long = {
            entity.value
            for entity in AuditEntity
            if len(entity.value) > ENTITY_COLUMN_WIDTH
        }

        self.assertEqual(too_long, set())

    def test_the_entity_column_holds_the_name_of_any_table_of_this_schema(self):
        """`entity` is generic, so its real values are the names in here.

        The longest table of this database is
        `tournament_structure_guideline`, at exactly 30 characters, which is
        what the column was sized for. A longer table arriving is a reason to
        widen the column in a changeSet, and this is where that is noticed.
        """
        too_long = {
            table for table in _table_names() if len(table) > ENTITY_COLUMN_WIDTH
        }

        self.assertEqual(too_long, set())

    def test_every_action_fits_the_column_it_is_stored_in(self):
        """The vocabulary is closed, and the column is sized for it growing"""
        too_long = {
            action.value
            for action in AuditAction
            if len(action.value) > ACTION_COLUMN_WIDTH
        }

        self.assertEqual(too_long, set())

    def test_the_longest_action_is_the_deactivation(self):
        """Pins what the column was sized for, so a longer value is noticed"""
        longest = max(AuditAction, key=lambda action: len(action.value))

        self.assertEqual(longest, AuditAction.DEACTIVATED)
        self.assertEqual(len(longest.value), 11)

    def test_the_field_column_holds_the_name_of_any_column_of_this_schema(self):
        """`field` stores column names, and these are the ones that exist"""
        too_long = {
            column for column in _column_names() if len(column) > FIELD_COLUMN_WIDTH
        }

        self.assertEqual(too_long, set())

    def test_every_audited_field_fits_the_field_column(self):
        """The longest one today is `is_headquarters`, at 15 characters"""
        too_long = {
            field for field in COMPANY_AUDITED_FIELDS if len(field) > FIELD_COLUMN_WIDTH
        }

        self.assertEqual(too_long, set())

    def test_every_audited_field_is_a_real_column_of_the_company_table(self):
        """A typo in the tuple would log a field nothing can ever put back"""
        columns = _company_columns()

        self.assertEqual(
            [field for field in COMPANY_AUDITED_FIELDS if field not in columns], []
        )

    def test_the_log_can_hold_the_widest_value_of_every_audited_field(self):
        """`old_value` has to fit whatever the column it came from holds.

        `company.name` and `company.email` are VARCHAR(255), which is exactly
        the width of these two columns: a store with a 255 character name is
        logged as it is and never truncated. An audited column wider than that
        has to widen these as well, and this is where that is noticed.
        """
        columns = _company_columns()

        for field in COMPANY_AUDITED_FIELDS:
            with self.subTest(field=field):
                declared = columns[field]
                varchar = re.fullmatch(r"VARCHAR\((\d+)\)", declared)

                if varchar:
                    self.assertLessEqual(int(varchar.group(1)), VALUE_COLUMN_WIDTH)
                else:
                    # Anything that is not text is stored as the few
                    # characters to_audit_value writes for it.
                    self.assertEqual(declared, "BOOLEAN")
                    self.assertLessEqual(len("false"), VALUE_COLUMN_WIDTH)

    def test_the_migration_declares_the_columns_these_guards_assume(self):
        """The guards above are only worth anything if the XML really says so.

        Read out of the changeSet rather than trusted: the numbers live in
        different files written at different times, and the one that matters
        is the one Postgres is told about.
        """
        self.assertEqual(_declared_width("entity"), ENTITY_COLUMN_WIDTH)
        self.assertEqual(_declared_width("action"), ACTION_COLUMN_WIDTH)
        self.assertEqual(_declared_width("field"), FIELD_COLUMN_WIDTH)
        self.assertEqual(_declared_width("old_value"), VALUE_COLUMN_WIDTH)
        self.assertEqual(_declared_width("new_value"), VALUE_COLUMN_WIDTH)

    def test_the_migration_indexes_the_key_every_read_uses(self):
        """The pair locates the record and the id answers which is the last"""
        indexed = re.findall(
            r'<column name="(\w+)"/>',
            CHANGELOG.read_text(encoding="utf-8").split("createIndex")[1],
        )

        self.assertEqual(indexed, ["entity", "entity_id", "id"])


class TestUndoableVocabulary(TestCase):
    """Which entries an undo is allowed to put back"""

    def test_a_creation_is_not_undoable(self):
        """Undoing it would mean deleting a store, and nothing deletes here"""
        self.assertNotIn(AuditAction.CREATED, UNDOABLE_ACTIONS)

    def test_an_undo_is_not_undoable(self):
        """A redo nobody asked for, and a field bouncing between two rows"""
        self.assertNotIn(AuditAction.REVERTED, UNDOABLE_ACTIONS)

    def test_an_edit_and_a_deactivation_are_undoable(self):
        """The two that have an inverse: put the value back, bring it back"""
        self.assertEqual(
            UNDOABLE_ACTIONS, {AuditAction.UPDATED, AuditAction.DEACTIVATED}
        )

    def test_every_undoable_field_is_an_audited_one(self):
        """A rule about a field nobody logs would never be reached"""
        self.assertTrue(
            UNDOABLE_COMPANY_FIELDS.issubset(set(COMPANY_AUDITED_FIELDS))
        )

    def test_the_headquarters_is_logged_and_not_undoable(self):
        """Putting a `false` back would leave the organizer with none"""
        self.assertIn("is_headquarters", COMPANY_AUDITED_FIELDS)
        self.assertNotIn("is_headquarters", UNDOABLE_COMPANY_FIELDS)

    def test_the_address_of_a_store_is_not_audited(self):
        """It is geocoded and lives in its own table: see the tuple"""
        for field in ("street", "city", "state", "zip_code", "address_id"):
            with self.subTest(field=field):
                self.assertNotIn(field, COMPANY_AUDITED_FIELDS)

    def test_the_cnpj_is_not_audited_because_it_cannot_be_edited(self):
        """It identifies the store, and the edit route refuses to touch it"""
        self.assertNotIn("cnpj", COMPANY_AUDITED_FIELDS)


class TestAuditValues(TestCase):
    """How a field value reads once it is in the log"""

    def test_an_empty_field_stays_empty_instead_of_becoming_a_blank(self):
        """"The store had no phone" and "it had an empty phone" differ"""
        self.assertIsNone(to_audit_value(None))

    def test_a_boolean_reads_as_a_word(self):
        """What the state check compares against, so both ends must agree"""
        self.assertEqual(to_audit_value(True), "true")
        self.assertEqual(to_audit_value(False), "false")

    def test_a_number_reads_as_its_digits(self):
        """One pair of text columns holds every kind of field there is"""
        self.assertEqual(to_audit_value(10), "10")

    def test_a_store_reads_its_own_fields_the_same_way(self):
        """The edit writes the entry and the undo checks it with this"""
        company = Company(
            id=10,
            organizer_id=7,
            name="Loja Ferro",
            cnpj="12345678000199",
            email="contato@lojaferro.com.br",
            phone=None,
            is_headquarters=True,
            address=ADDRESS,
        )

        self.assertEqual(company_audit_value(company, "name"), "Loja Ferro")
        self.assertEqual(
            company_audit_value(company, "email"), "contato@lojaferro.com.br"
        )
        self.assertIsNone(company_audit_value(company, "phone"))
        self.assertEqual(company_audit_value(company, "is_headquarters"), "true")


class TestAuditEntryFactories(TestCase):
    """The four entries the log is written with"""

    def test_a_creation_names_no_field(self):
        """Every field was set at once, and none of them was changed"""
        entry = AuditEntry.created(
            entity=AuditEntity.COMPANY, entity_id=10, user_id=1
        )

        self.assertEqual(entry.action, AuditAction.CREATED)
        self.assertIsNone(entry.field)
        self.assertIsNone(entry.old_value)
        self.assertIsNone(entry.new_value)

    def test_an_edit_carries_the_field_and_both_values(self):
        """Which is what lets a screen print the line on its own"""
        entry = AuditEntry.updated(
            entity=AuditEntity.COMPANY,
            entity_id=10,
            user_id=1,
            field="name",
            old_value="Loja Ferro",
            new_value="Loja Nova",
        )

        self.assertEqual(entry.action, AuditAction.UPDATED)
        self.assertEqual(entry.field, "name")
        self.assertEqual(entry.old_value, "Loja Ferro")
        self.assertEqual(entry.new_value, "Loja Nova")

    def test_a_deactivation_is_about_the_record_and_not_a_field(self):
        """"Excluir loja" keeps the row, so there is no column to name"""
        entry = AuditEntry.deactivated(
            entity=AuditEntity.COMPANY, entity_id=10, user_id=1
        )

        self.assertEqual(entry.action, AuditAction.DEACTIVATED)
        self.assertIsNone(entry.field)

    def test_an_undo_restates_the_field_with_the_values_swapped(self):
        """It put the old value back, so that is its new value.

        Nothing is deleted: the undo is a line of the history too, which is
        what its own action says.
        """
        entry = AuditEntry.reverted(
            entity=AuditEntity.COMPANY,
            entity_id=10,
            user_id=1,
            field="name",
            old_value="Loja Nova",
            new_value="Loja Ferro",
        )

        self.assertEqual(entry.action, AuditAction.REVERTED)
        self.assertEqual(entry.old_value, "Loja Nova")
        self.assertEqual(entry.new_value, "Loja Ferro")

    def test_an_undo_of_a_deactivation_names_nothing(self):
        """The active flag has no field name in this vocabulary"""
        entry = AuditEntry.reverted(
            entity=AuditEntity.COMPANY, entity_id=10, user_id=1
        )

        self.assertEqual(entry.action, AuditAction.REVERTED)
        self.assertIsNone(entry.field)
        self.assertIsNone(entry.old_value)
        self.assertIsNone(entry.new_value)

    def test_every_entry_dates_itself_from_the_platform_clock(self):
        """Naive local time, like every TIMESTAMP column in this schema"""
        entry = AuditEntry.created(
            entity=AuditEntity.COMPANY, entity_id=10, user_id=1
        )

        self.assertIsNotNone(entry.created_at)
        self.assertIsNone(entry.created_at.tzinfo)

    def test_an_entry_is_not_undoable_until_a_read_says_so(self):
        """`can_undo` is a question about the present, answered per read"""
        entry = AuditEntry.created(
            entity=AuditEntity.COMPANY, entity_id=10, user_id=1
        )

        self.assertFalse(entry.can_undo)

    def test_an_entry_of_an_entity_this_version_does_not_know_still_reads(self):
        """A row written by a later version must not break a listing"""
        entry = AuditEntry(
            id=1,
            entity="whatever_comes_next",
            entity_id=10,
            user_id=1,
            action=AuditAction.CREATED,
        )

        self.assertEqual(entry.entity, "whatever_comes_next")
