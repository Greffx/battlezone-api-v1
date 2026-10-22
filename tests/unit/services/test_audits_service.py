"""
@module: test_audits_service
"""

from datetime import datetime
from unittest import TestCase
from unittest.mock import MagicMock

from application.domain.enums.audit_action import AuditAction
from application.domain.enums.audit_entity import AuditEntity
from application.domain.models.address import Address
from application.domain.models.audit import AuditEntry
from application.domain.models.company import Company
from application.domain.models.organizer import Organizer
from application.services.audits_service import AuditsService
from utils.exceptions.common_exceptions import (
    ConflictException,
    NotFoundException,
    ProcessingError,
)

ORGANIZER_ID = 7
ORGANIZER = Organizer(
    id=ORGANIZER_ID, user_id=1, name="Matheus", email="matheus@example.com"
)
WHEN = datetime(2026, 3, 1, 19, 30)
ADDRESS = Address(
    street="Av Ipiranga 100", city="Porto Alegre", state="RS", zip_code="90160091"
)


def _company(**overrides) -> Company:
    """Build a store owned by the logged-in organizer."""
    data = {
        "id": 10,
        "organizer_id": ORGANIZER_ID,
        "name": "Loja Ferro",
        "cnpj": "12345678000199",
        "email": "contato@lojaferro.com.br",
        "phone": "5551999999999",
        "is_headquarters": True,
        "active": True,
        "address": ADDRESS,
    }
    data.update(overrides)
    return Company(**data)


def _entry(**overrides) -> AuditEntry:
    """Build an entry of the log as the repository answers it."""
    data = {
        "id": 900,
        "entity": AuditEntity.COMPANY,
        "entity_id": 10,
        "user_id": 1,
        "action": AuditAction.UPDATED,
        "field": "name",
        "old_value": "Loja Antiga",
        "new_value": "Loja Ferro",
        "created_at": WHEN,
        "user_name": "Matheus",
    }
    data.update(overrides)
    return AuditEntry(**data)


class TestAuditsServiceRead(TestCase):
    """Reading the history of a store, and the flag the screen draws with"""

    def setUp(self):
        self.repo = MagicMock()
        self.companies_repo = MagicMock()
        self.companies_service = MagicMock()
        self.companies_service.require_own_company.return_value = _company()

        self.sut = AuditsService(
            repo=self.repo,
            companies_repo=self.companies_repo,
            companies_service=self.companies_service,
        )

    def test_the_history_of_a_store_is_read_by_the_pair(self):
        """The log is keyed by the kind of record and its id"""
        self.repo.list_by_entity.return_value = []

        self.sut.list_company_entries(ORGANIZER, company_id=10)

        self.assertEqual(
            self.repo.list_by_entity.call_args.kwargs,
            {"entity": AuditEntity.COMPANY, "entity_id": 10},
        )

    def test_the_history_of_somebody_elses_store_is_refused(self):
        """The ownership rule of a store is the one the stores screen uses"""
        self.companies_service.require_own_company.side_effect = NotFoundException(
            "Company not found."
        )

        with self.assertRaises(NotFoundException):
            self.sut.list_company_entries(ORGANIZER, company_id=10)

    def test_only_the_last_entry_of_a_store_can_be_undone(self):
        """Undoing the middle of a stack means guessing what is above it"""
        self.repo.list_by_entity.return_value = [
            _entry(id=901, field="phone", old_value=None, new_value="5551999999999"),
            _entry(id=900),
        ]

        result = self.sut.list_company_entries(ORGANIZER, company_id=10)

        self.assertEqual([entry.can_undo for entry in result], [True, False])

    def test_the_last_entry_is_the_newest_id_and_not_the_first_row(self):
        """The order of the list is presentation; the rule is the id"""
        self.repo.list_by_entity.return_value = [
            _entry(id=900),
            _entry(id=901, field="phone", old_value=None, new_value="5551999999999"),
        ]

        result = self.sut.list_company_entries(ORGANIZER, company_id=10)

        self.assertEqual([entry.can_undo for entry in result], [False, True])

    def test_a_registration_is_never_undoable(self):
        """It has no inverse: nothing in this product deletes a store"""
        self.repo.list_by_entity.return_value = [
            _entry(id=900, action=AuditAction.CREATED, field=None,
                   old_value=None, new_value=None)
        ]

        result = self.sut.list_company_entries(ORGANIZER, company_id=10)

        self.assertFalse(result[0].can_undo)

    def test_an_undo_is_never_undoable(self):
        """Undoing an undo is a redo, and nobody asked for one"""
        self.repo.list_by_entity.return_value = [
            _entry(id=900, action=AuditAction.REVERTED)
        ]

        result = self.sut.list_company_entries(ORGANIZER, company_id=10)

        self.assertFalse(result[0].can_undo)

    def test_an_edit_of_the_headquarters_is_logged_and_not_undoable(self):
        """Putting a false back would leave the organizer with no headquarters"""
        self.repo.list_by_entity.return_value = [
            _entry(id=900, field="is_headquarters", old_value="false", new_value="true")
        ]

        result = self.sut.list_company_entries(ORGANIZER, company_id=10)

        self.assertFalse(result[0].can_undo)

    def test_an_edit_whose_field_moved_again_is_not_undoable(self):
        """Somebody else typed something else: undoing would overwrite it"""
        self.companies_service.require_own_company.return_value = _company(
            name="Loja Nova"
        )
        self.repo.list_by_entity.return_value = [_entry(id=900, new_value="Loja Ferro")]

        result = self.sut.list_company_entries(ORGANIZER, company_id=10)

        self.assertFalse(result[0].can_undo)

    def test_an_edit_the_store_still_agrees_with_is_undoable(self):
        """Last entry, and the store reads exactly what it left"""
        self.repo.list_by_entity.return_value = [_entry(id=900, new_value="Loja Ferro")]

        result = self.sut.list_company_entries(ORGANIZER, company_id=10)

        self.assertTrue(result[0].can_undo)

    def test_a_deactivation_of_a_store_that_is_still_off_is_undoable(self):
        """Which is the whole point: the store comes back"""
        self.companies_service.require_own_company.return_value = _company(active=False)
        self.repo.list_by_entity.return_value = [
            _entry(id=900, action=AuditAction.DEACTIVATED, field=None,
                   old_value=None, new_value=None)
        ]

        result = self.sut.list_company_entries(ORGANIZER, company_id=10)

        self.assertTrue(result[0].can_undo)

    def test_a_deactivation_of_a_store_that_came_back_is_not_undoable(self):
        """Somebody activated it from the stores screen, which is not logged"""
        self.companies_service.require_own_company.return_value = _company(active=True)
        self.repo.list_by_entity.return_value = [
            _entry(id=900, action=AuditAction.DEACTIVATED, field=None,
                   old_value=None, new_value=None)
        ]

        result = self.sut.list_company_entries(ORGANIZER, company_id=10)

        self.assertFalse(result[0].can_undo)

    def test_an_edit_that_emptied_nothing_is_undoable_with_a_null_value(self):
        """A store that had no phone and got one: null is a value here"""
        self.companies_service.require_own_company.return_value = _company(
            phone="5551999999999"
        )
        self.repo.list_by_entity.return_value = [
            _entry(id=900, field="phone", old_value=None, new_value="5551999999999")
        ]

        result = self.sut.list_company_entries(ORGANIZER, company_id=10)

        self.assertTrue(result[0].can_undo)


class TestAuditsServiceOrganizerLog(TestCase):
    """The log of every store of an organizer, deactivated ones included"""

    def setUp(self):
        self.repo = MagicMock()
        self.companies_repo = MagicMock()
        self.companies_service = MagicMock()

        self.sut = AuditsService(
            repo=self.repo,
            companies_repo=self.companies_repo,
            companies_service=self.companies_service,
        )

    def test_the_log_is_read_for_the_organizer_behind_the_token(self):
        """Ownership is the join in the query, and this is what it is given"""
        self.companies_repo.list_by_organizer.return_value = []
        self.repo.list_companies_by_organizer.return_value = []

        self.sut.list_organizer_entries(ORGANIZER)

        self.assertEqual(
            self.repo.list_companies_by_organizer.call_args.kwargs,
            {"organizer_id": ORGANIZER_ID},
        )

    def test_the_stores_are_read_once_and_not_once_per_entry(self):
        """Fifty lines over three stores are three reads, not fifty"""
        self.companies_repo.list_by_organizer.return_value = [
            _company(id=10),
            _company(id=11, name="Loja Centro", is_headquarters=False),
        ]
        self.repo.list_companies_by_organizer.return_value = [
            _entry(id=902, entity_id=11, new_value="Loja Centro"),
            _entry(id=901, entity_id=10),
            _entry(id=900, entity_id=10),
        ]

        self.sut.list_organizer_entries(ORGANIZER)

        self.companies_repo.list_by_organizer.assert_called_once_with(
            organizer_id=ORGANIZER_ID
        )

    def test_each_store_has_its_own_last_entry(self):
        """The rule is per record, and this screen mixes several of them"""
        self.companies_repo.list_by_organizer.return_value = [
            _company(id=10, name="Loja Ferro"),
            _company(id=11, name="Loja Centro", is_headquarters=False),
        ]
        self.repo.list_companies_by_organizer.return_value = [
            _entry(id=902, entity_id=11, new_value="Loja Centro"),
            _entry(id=901, entity_id=10, new_value="Loja Ferro"),
            _entry(id=900, entity_id=10, new_value="Loja Ferro"),
        ]

        result = self.sut.list_organizer_entries(ORGANIZER)

        self.assertEqual([entry.can_undo for entry in result], [True, True, False])

    def test_an_entry_of_a_store_that_could_not_be_read_is_not_undoable(self):
        """Without the state of the record there is nothing to compare against"""
        self.companies_repo.list_by_organizer.return_value = []
        self.repo.list_companies_by_organizer.return_value = [_entry(id=900)]

        result = self.sut.list_organizer_entries(ORGANIZER)

        self.assertFalse(result[0].can_undo)


class TestAuditsServiceUndo(TestCase):
    """Undoing the last change of a store"""

    def setUp(self):
        self.repo = MagicMock()
        self.companies_repo = MagicMock()
        self.companies_service = MagicMock()
        self.companies_service.require_own_company.return_value = _company()
        self.companies_service.revert_audit_entry.return_value = 901

        self.sut = AuditsService(
            repo=self.repo,
            companies_repo=self.companies_repo,
            companies_service=self.companies_service,
        )

    def _undoing(self, entry: AuditEntry, reverted: AuditEntry = None) -> None:
        """Make the repository answer this entry, and the one the undo wrote."""
        self.repo.get_by_id.side_effect = [
            entry,
            reverted
            or _entry(
                id=901,
                action=AuditAction.REVERTED,
                old_value=entry.new_value,
                new_value=entry.old_value,
            ),
        ]
        self.repo.get_last_entry_id.return_value = entry.id

    def test_an_entry_that_does_not_exist_answers_404(self):
        """Nothing to undo, and nothing to say about it"""
        self.repo.get_by_id.return_value = None

        with self.assertRaises(NotFoundException):
            self.sut.undo(ORGANIZER, entry_id=900)

    def test_an_entry_about_something_else_answers_404(self):
        """Ownership of an unknown entity cannot be checked at all"""
        self.repo.get_by_id.return_value = _entry(entity="tournament")

        with self.assertRaises(NotFoundException):
            self.sut.undo(ORGANIZER, entry_id=900)

    def test_an_entry_of_somebody_elses_store_is_refused(self):
        """An organizer only ever undoes what is theirs"""
        self.repo.get_by_id.return_value = _entry()
        self.companies_service.require_own_company.side_effect = NotFoundException(
            "Company not found."
        )

        with self.assertRaises(NotFoundException):
            self.sut.undo(ORGANIZER, entry_id=900)

    def test_an_entry_that_is_no_longer_the_last_one_answers_409(self):
        """The listing was read in the past; the rule is about now"""
        self.repo.get_by_id.return_value = _entry(id=900)
        self.repo.get_last_entry_id.return_value = 901

        with self.assertRaises(ConflictException) as refused:
            self.sut.undo(ORGANIZER, entry_id=900)

        self.assertEqual(refused.exception.reason, "not_the_last_entry")
        self.companies_service.revert_audit_entry.assert_not_called()

    def test_an_entry_whose_field_moved_again_answers_409(self):
        """Refusing beats overwriting an edit this undo knows nothing about"""
        self.companies_service.require_own_company.return_value = _company(
            name="Loja Nova"
        )
        self._undoing(_entry(id=900, new_value="Loja Ferro"))

        with self.assertRaises(ConflictException) as refused:
            self.sut.undo(ORGANIZER, entry_id=900)

        self.assertEqual(refused.exception.reason, "state_changed")
        self.assertEqual(
            refused.exception.details,
            {
                "field": "name",
                "currentValue": "Loja Nova",
                "expectedValue": "Loja Ferro",
            },
        )
        self.companies_service.revert_audit_entry.assert_not_called()

    def test_a_registration_cannot_be_undone(self):
        """There is no inverse of registering a store here"""
        self._undoing(
            _entry(id=900, action=AuditAction.CREATED, field=None,
                   old_value=None, new_value=None)
        )

        with self.assertRaises(ConflictException) as refused:
            self.sut.undo(ORGANIZER, entry_id=900)

        self.assertEqual(refused.exception.reason, "action_not_undoable")

    def test_an_undo_cannot_be_undone(self):
        """It would only put the change back, which is not an undo"""
        self._undoing(_entry(id=900, action=AuditAction.REVERTED))

        with self.assertRaises(ConflictException) as refused:
            self.sut.undo(ORGANIZER, entry_id=900)

        self.assertEqual(refused.exception.reason, "action_not_undoable")

    def test_the_headquarters_cannot_be_put_back_by_an_undo(self):
        """Exactly one store is the headquarters, and this would leave none"""
        self._undoing(
            _entry(id=900, field="is_headquarters", old_value="false", new_value="true")
        )

        with self.assertRaises(ConflictException) as refused:
            self.sut.undo(ORGANIZER, entry_id=900)

        self.assertEqual(refused.exception.reason, "field_not_undoable")

    def test_a_deactivation_of_a_store_that_came_back_answers_409(self):
        """Somebody activated it in the meantime: there is nothing to undo"""
        self.companies_service.require_own_company.return_value = _company(active=True)
        self._undoing(
            _entry(id=900, action=AuditAction.DEACTIVATED, field=None,
                   old_value=None, new_value=None)
        )

        with self.assertRaises(ConflictException) as refused:
            self.sut.undo(ORGANIZER, entry_id=900)

        self.assertEqual(refused.exception.reason, "state_changed")

    def test_the_undo_is_applied_by_the_service_that_owns_the_store(self):
        """The plan limit and the headquarters are rules of stores, not of a log"""
        entry = _entry(id=900, new_value="Loja Ferro")
        self._undoing(entry)

        self.sut.undo(ORGANIZER, entry_id=900)

        self.assertEqual(
            self.companies_service.revert_audit_entry.call_args.kwargs["entry"].id, 900
        )
        self.assertEqual(
            self.companies_service.revert_audit_entry.call_args.kwargs["organizer"],
            ORGANIZER,
        )

    def test_the_answer_is_the_entry_the_undo_wrote(self):
        """It is the last entry of the store now, and the screen prepends it"""
        self._undoing(_entry(id=900, new_value="Loja Ferro"))

        result = self.sut.undo(ORGANIZER, entry_id=900)

        self.assertEqual(result.id, 901)
        self.assertEqual(result.action, AuditAction.REVERTED)
        # Read back by the id the write answered, not guessed.
        self.assertEqual(
            self.repo.get_by_id.call_args_list[-1].kwargs, {"entry_id": 901}
        )

    def test_an_entry_that_was_written_and_cannot_be_read_back_is_an_error(self):
        """It committed, so a missing row is a broken database and not a 404"""
        self._undoing(_entry(id=900, new_value="Loja Ferro"), reverted=None)
        self.repo.get_by_id.side_effect = [_entry(id=900, new_value="Loja Ferro"), None]

        with self.assertRaises(ProcessingError):
            self.sut.undo(ORGANIZER, entry_id=900)

    def test_a_deactivation_is_undone_without_touching_a_field(self):
        """Reverting it means bringing the store back, not restoring a value"""
        self.companies_service.require_own_company.return_value = _company(active=False)
        self._undoing(
            _entry(id=900, action=AuditAction.DEACTIVATED, field=None,
                   old_value=None, new_value=None)
        )

        result = self.sut.undo(ORGANIZER, entry_id=900)

        self.assertEqual(result.id, 901)
        self.companies_service.revert_audit_entry.assert_called_once()
