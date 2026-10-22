"""
@module e2e.test_audit_e2e

End-to-end of the audit log of a store and of the undo: the real app, the real
database, no mocks.

Three skips guard this module, and they are different questions. The first is
the one every e2e suite here asks — is there a Postgres to talk to — and the
pipeline runner answers no. The second is `audit_entry`, which arrives in
changeSet 035 and is not in a database nobody migrated yet; the third is
`store_credit_entry`, from changeSet 034, which the undo of a credit movement
needs and the audit log does not. All three are computed once, at import, and
a missing table makes `table_exists` answer False rather than raise, so a
pending migration skips the suite instead of breaking collection.

What is pinned here is the half of the design that unit tests cannot reach:
that an entry and the change it describes really commit together, that an undo
really puts the stored row back, and that the three rules hold against the
real database — only the last entry, the state still matching, and nothing
ever deleted.

The seeded organizer owns one store, so this suite drives that store and hands
it back: every test snapshots the row, restores it afterwards, and deletes the
entries it wrote by id. Nothing is deleted by store: the history of a record
is not this suite's to wipe.
"""

import unittest
from unittest import TestCase

from fastapi.testclient import TestClient

from main import app
from tests.e2e.e2e_support import (
    ORGANIZER_EMAIL,
    PLAYER_EMAIL,
    STRANGER_EMAIL,
    active_company_id,
    audit_entries,
    auth_header,
    company_row,
    create_stranger_organizer,
    database_available,
    delete_stranger_organizer,
    player_totals,
    purge_audit,
    purge_store_credit,
    restore_company,
    store_credit_balance,
    table_exists,
)

HAS_DATABASE = database_available()
HAS_AUDIT = table_exists("audit_entry")
HAS_STORE_CREDIT = table_exists("store_credit_entry")

RUNS_AUDIT = HAS_DATABASE and HAS_AUDIT
WHY_AUDIT_SKIPPED = "needs a live database with changeSet 035 applied"
RUNS_CREDIT_UNDO = HAS_DATABASE and HAS_STORE_CREDIT
WHY_CREDIT_SKIPPED = "needs a live database with changeSet 034 applied"


class CompanyAuditCase(TestCase):
    """A store of the seeded organizer, driven and handed back"""

    def setUp(self):
        self.client = TestClient(app)
        self.organizer = auth_header(ORGANIZER_EMAIL)

        self.company_id = active_company_id()
        if self.company_id is None:
            raise unittest.SkipTest("the seeded organizer has no active company")

        # Whatever the store reads right now, and whatever history it already
        # had. Every assertion is a delta on both, because the development
        # database is shared.
        self.stored = company_row(self.company_id)
        self.known = {entry["id"] for entry in self._entries()}

    def tearDown(self):
        restore_company(self.company_id, self.stored)
        purge_audit(
            entry_ids=[
                entry["id"]
                for entry in self._entries()
                if entry["id"] not in self.known
            ]
        )

    def _entries(self) -> list:
        """The history of this store, newest first, straight from SQL."""
        return audit_entries(entity_id=self.company_id)

    def _written(self) -> list:
        """The entries this test is responsible for, newest first."""
        return [entry for entry in self._entries() if entry["id"] not in self.known]

    def _company_url(self) -> str:
        """The stores route of the store this suite drives."""
        return f"/companies/{self.company_id}"

    def _audit_url(self) -> str:
        """The history route of the store this suite drives."""
        return f"/organizers/me/companies/{self.company_id}/audit"

    def _organizer_name(self) -> str:
        """Name of the organizer profile, as the whole interface shows it."""
        response = self.client.get("/organizers/me", headers=self.organizer)
        self.assertEqual(response.status_code, 200, response.text)

        return response.json()["name"]

    def _rename(self, name: str):
        """Edit the store through the API, as the stores screen would."""
        return self.client.put(
            self._company_url(), json={"name": name}, headers=self.organizer
        )

    def _undo(self, entry_id: int):
        """Undo one entry of the history through the API."""
        return self.client.post(
            f"/organizers/me/audit/{entry_id}/undo", headers=self.organizer
        )


@unittest.skipUnless(RUNS_AUDIT, WHY_AUDIT_SKIPPED)
class TestCompanyAuditLogE2E(CompanyAuditCase):
    """What an edit of a store leaves behind, and what the screens read"""

    def test_an_edit_logs_the_field_with_the_value_it_had(self):
        """One row per field changed, and the old value is in it"""
        edited = self._rename("E2E - Loja Renomeada")

        self.assertEqual(edited.status_code, 200, edited.text)

        written = self._written()

        self.assertEqual(len(written), 1, written)
        self.assertEqual(written[0]["action"], "updated")
        self.assertEqual(written[0]["field"], "name")
        self.assertEqual(written[0]["old_value"], self.stored["name"])
        self.assertEqual(written[0]["new_value"], "E2E - Loja Renomeada")

    def test_an_edit_that_changes_nothing_logs_nothing(self):
        """A form saved without a change is not a line of history"""
        saved = self._rename(self.stored["name"])

        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(self._written(), [])

    def test_the_history_reads_newest_first_and_says_who_did_it(self):
        """The two questions of this screen: what changed and by whom"""
        self._rename("E2E - Loja Renomeada")

        history = self.client.get(self._audit_url(), headers=self.organizer)

        self.assertEqual(history.status_code, 200, history.text)
        line = history.json()[0]
        self.assertEqual(line["action"], "updated")
        self.assertEqual(line["field"], "name")
        self.assertEqual(line["newValue"], "E2E - Loja Renomeada")
        self.assertIsNotNone(line["userName"])
        self.assertTrue(line["canUndo"])

    def test_only_the_newest_entry_is_offered_the_undo(self):
        """Undoing the middle of a stack means guessing what is above it"""
        self._rename("E2E - Loja Renomeada")
        self._rename("E2E - Loja Renomeada De Novo")

        history = self.client.get(self._audit_url(), headers=self.organizer).json()
        mine = [line for line in history if line["id"] not in self.known]

        self.assertEqual([line["canUndo"] for line in mine], [True, False])

    def test_the_log_names_the_actor_by_their_profile_and_not_their_account(self):
        """The name in the log is the name the rest of the screen shows.

        The account and the organizer profile keep separate names, and they
        are routinely different: the seeded organizer signs in as an account
        called "teste" and appears as "Matheus" everywhere in the interface.
        The navbar of this very screen writes the profile name, so a log that
        said "teste mudou o nome de..." next to it names a stranger.
        """
        self._rename("E2E - Loja Renomeada")
        profile_name = self._organizer_name()

        history = self.client.get(self._audit_url(), headers=self.organizer)

        self.assertEqual(history.status_code, 200, history.text)
        self.assertEqual(history.json()[0]["userName"], profile_name)

    def test_the_whole_log_of_the_organizer_names_the_actor_the_same_way(self):
        """Two statements, one list: they cannot disagree about the person"""
        self._rename("E2E - Loja Renomeada")
        profile_name = self._organizer_name()

        history = self.client.get("/organizers/me/audit", headers=self.organizer)

        self.assertEqual(history.status_code, 200, history.text)
        mine = [
            line for line in history.json() if line["companyId"] == self.company_id
        ]
        self.assertEqual(mine[0]["userName"], profile_name)

    def test_the_whole_log_of_the_organizer_names_the_store(self):
        """Several stores are mixed in it, so every line says which"""
        self._rename("E2E - Loja Renomeada")

        history = self.client.get("/organizers/me/audit", headers=self.organizer)

        self.assertEqual(history.status_code, 200, history.text)
        mine = [
            line for line in history.json() if line["companyId"] == self.company_id
        ]
        self.assertEqual(mine[0]["newValue"], "E2E - Loja Renomeada")
        self.assertIsNotNone(mine[0]["companyName"])

    def test_the_history_needs_a_token(self):
        """401 before anything else is considered"""
        anonymous = self.client.get(self._audit_url())

        self.assertEqual(anonymous.status_code, 401, anonymous.text)


@unittest.skipUnless(RUNS_AUDIT, WHY_AUDIT_SKIPPED)
class TestCompanyAuditUndoE2E(CompanyAuditCase):
    """Undoing an edit, against the real row"""

    def test_undoing_an_edit_puts_the_stored_value_back(self):
        """The row, and not only the log: this is what the organizer asked"""
        self._rename("E2E - Loja Renomeada")
        entry_id = self._written()[0]["id"]

        undone = self._undo(entry_id)

        self.assertEqual(undone.status_code, 200, undone.text)
        self.assertEqual(company_row(self.company_id)["name"], self.stored["name"])

    def test_undoing_an_edit_logs_it_instead_of_deleting_anything(self):
        """A change that was undone still happened"""
        self._rename("E2E - Loja Renomeada")
        entry_id = self._written()[0]["id"]

        undone = self._undo(entry_id)

        entry = undone.json()["entry"]
        self.assertEqual(entry["action"], "reverted")
        # The values are swapped: it put the old one back.
        self.assertEqual(entry["oldValue"], "E2E - Loja Renomeada")
        self.assertEqual(entry["newValue"], self.stored["name"])
        self.assertFalse(entry["canUndo"])
        # And the entry it undid is still there, with the reversal above it.
        written = self._written()
        self.assertEqual([row["action"] for row in written], ["reverted", "updated"])

    def test_the_same_entry_cannot_be_undone_twice(self):
        """The reversal is the newest entry now, and this one is not"""
        self._rename("E2E - Loja Renomeada")
        entry_id = self._written()[0]["id"]

        self._undo(entry_id)
        again = self._undo(entry_id)

        self.assertEqual(again.status_code, 409, again.text)
        self.assertEqual(
            again.json()["resultData"]["reason"], "not_the_last_entry"
        )

    def test_an_entry_that_is_not_the_newest_cannot_be_undone(self):
        """Two edits, and only the second one is on offer"""
        self._rename("E2E - Loja Renomeada")
        first = self._written()[0]["id"]
        self._rename("E2E - Loja Renomeada De Novo")

        refused = self._undo(first)

        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertEqual(
            refused.json()["resultData"]["reason"], "not_the_last_entry"
        )
        self.assertEqual(
            company_row(self.company_id)["name"], "E2E - Loja Renomeada De Novo"
        )

    def test_an_undo_cannot_be_undone(self):
        """A redo nobody asked for"""
        self._rename("E2E - Loja Renomeada")
        self._undo(self._written()[0]["id"])

        refused = self._undo(self._written()[0]["id"])

        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertEqual(
            refused.json()["resultData"]["reason"], "action_not_undoable"
        )

    def test_an_entry_that_does_not_exist_answers_404(self):
        """Nothing to put back"""
        refused = self._undo(0)

        self.assertEqual(refused.status_code, 404, refused.text)

    def test_the_undo_needs_a_token(self):
        """401 before anything else is considered"""
        anonymous = self.client.post("/organizers/me/audit/1/undo")

        self.assertEqual(anonymous.status_code, 401, anonymous.text)


@unittest.skipUnless(RUNS_AUDIT, WHY_AUDIT_SKIPPED)
class TestCompanyDeactivationUndoE2E(CompanyAuditCase):
    """Undoing the deactivation that "excluir loja" really is"""

    def test_deactivating_a_store_is_logged(self):
        """The row stays, with active false, and the log says who did it"""
        deleted = self.client.delete(self._company_url(), headers=self.organizer)

        self.assertEqual(deleted.status_code, 204, deleted.text)
        self.assertFalse(company_row(self.company_id)["active"])
        self.assertEqual(self._written()[0]["action"], "deactivated")
        self.assertIsNone(self._written()[0]["field"])

    def test_undoing_a_deactivation_brings_the_store_back(self):
        """Which is the whole point of the entry being on offer"""
        self.client.delete(self._company_url(), headers=self.organizer)
        entry_id = self._written()[0]["id"]

        undone = self._undo(entry_id)

        self.assertEqual(undone.status_code, 200, undone.text)
        self.assertTrue(company_row(self.company_id)["active"])
        self.assertEqual(undone.json()["entry"]["action"], "reverted")

    def test_a_store_that_came_back_on_its_own_cannot_be_undone(self):
        """The activation route is not logged, and the state check is why"""
        self.client.delete(self._company_url(), headers=self.organizer)
        entry_id = self._written()[0]["id"]
        activated = self.client.patch(self._company_url(), headers=self.organizer)
        self.assertEqual(activated.status_code, 204, activated.text)

        refused = self._undo(entry_id)

        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertEqual(refused.json()["resultData"]["reason"], "state_changed")

    def test_the_history_stops_offering_an_undone_deactivation(self):
        """The reversal is the newest entry, and it is not undoable"""
        self.client.delete(self._company_url(), headers=self.organizer)
        self._undo(self._written()[0]["id"])

        history = self.client.get(self._audit_url(), headers=self.organizer).json()
        mine = [line for line in history if line["id"] not in self.known]

        self.assertEqual([line["action"] for line in mine], ["reverted", "deactivated"])
        self.assertEqual([line["canUndo"] for line in mine], [False, False])


@unittest.skipUnless(RUNS_AUDIT, WHY_AUDIT_SKIPPED)
class TestAuditOfAnotherOrganizerE2E(CompanyAuditCase):
    """What an organizer sees of a store that is not theirs: nothing"""

    def setUp(self):
        super().setUp()
        create_stranger_organizer()
        self.stranger = auth_header(STRANGER_EMAIL)

    def tearDown(self):
        super().tearDown()
        delete_stranger_organizer()

    def test_reading_the_history_of_another_store_answers_404(self):
        """The ownership rule of the stores routes, which this one is"""
        refused = self.client.get(self._audit_url(), headers=self.stranger)

        self.assertEqual(refused.status_code, 404, refused.text)

    def test_undoing_an_entry_of_another_store_answers_404(self):
        """The one that matters: nobody undoes somebody else's edit"""
        self._rename("E2E - Loja Renomeada")
        entry_id = self._written()[0]["id"]

        refused = self.client.post(
            f"/organizers/me/audit/{entry_id}/undo", headers=self.stranger
        )

        self.assertEqual(refused.status_code, 404, refused.text)
        self.assertEqual(
            company_row(self.company_id)["name"], "E2E - Loja Renomeada"
        )

    def test_the_whole_log_of_a_stranger_is_empty(self):
        """They own no store, so they see no history"""
        self._rename("E2E - Loja Renomeada")

        history = self.client.get("/organizers/me/audit", headers=self.stranger)

        self.assertEqual(history.status_code, 200, history.text)
        self.assertEqual(history.json(), [])


@unittest.skipUnless(RUNS_CREDIT_UNDO, WHY_CREDIT_SKIPPED)
class TestStoreCreditUndoE2E(TestCase):
    """Taking the newest movement of a balance back, against the real table"""

    def setUp(self):
        self.client = TestClient(app)
        self.organizer = auth_header(ORGANIZER_EMAIL)
        self.written: list[int] = []

        self.company_id = active_company_id()
        if self.company_id is None:
            raise unittest.SkipTest("the seeded organizer has no active company")

        totals = player_totals(PLAYER_EMAIL)
        if totals is None:
            raise unittest.SkipTest("the seeded player has no player profile")

        self.player_id = totals["id"]
        self.before = store_credit_balance(self.company_id, self.player_id)

    def tearDown(self):
        purge_store_credit(entry_ids=self.written)

    def _entries_url(self) -> str:
        """The counter route for the player this suite drives."""
        return (
            f"/organizers/me/companies/{self.company_id}"
            f"/credits/{self.player_id}/entries"
        )

    def _grant(self, amount_cents: int = 5000):
        """Hand the player credit over the counter."""
        response = self.client.post(
            self._entries_url(),
            json={
                "amountCents": amount_cents,
                "reason": "manual",
                "note": "Troca de carta avulsa",
            },
            headers=self.organizer,
        )

        if response.status_code == 201:
            self.written.append(response.json()["entry"]["id"])

        return response

    def _undo(self, entry_id: int):
        """Take one movement back through the API."""
        response = self.client.post(
            f"{self._entries_url()}/{entry_id}/undo", headers=self.organizer
        )

        if response.status_code == 200:
            self.written.append(response.json()["entry"]["id"])

        return response

    def test_a_movement_just_keyed_in_says_it_can_be_taken_back(self):
        """The screen draws the arrow off this flag and nothing else"""
        granted = self._grant()

        self.assertEqual(granted.status_code, 201, granted.text)
        self.assertTrue(granted.json()["entry"]["canUndo"])

    def test_undoing_a_movement_writes_the_opposite_one(self):
        """Nothing is deleted: the balance moves back by a movement"""
        granted = self._grant(5000)

        undone = self._undo(granted.json()["entry"]["id"])

        self.assertEqual(undone.status_code, 200, undone.text)
        self.assertEqual(undone.json()["entry"]["amountCents"], -5000)
        self.assertEqual(undone.json()["entry"]["reason"], "adjustment")
        self.assertIn(
            str(granted.json()["entry"]["id"]), undone.json()["entry"]["note"]
        )
        self.assertEqual(undone.json()["balanceCents"], self.before)
        self.assertEqual(
            store_credit_balance(self.company_id, self.player_id), self.before
        )

    def test_the_undo_is_signed_by_whoever_undid_it(self):
        """Behind the counter the question is who did this"""
        granted = self._grant()

        undone = self._undo(granted.json()["entry"]["id"])

        self.assertIsNotNone(undone.json()["entry"]["createdByName"])

    def test_the_statement_moves_the_undo_arrow_to_the_reversal(self):
        """The reversal is the newest movement now, and it reverses in turn"""
        granted = self._grant()
        self._undo(granted.json()["entry"]["id"])

        statement = self.client.get(self._entries_url(), headers=self.organizer)

        self.assertEqual(statement.status_code, 200, statement.text)
        mine = [row for row in statement.json() if row["id"] in self.written]
        self.assertEqual([row["canUndo"] for row in mine], [True, False])

    def test_undoing_the_undo_puts_the_movement_back(self):
        """Both of them stay in the statement, which is what happened"""
        granted = self._grant(5000)
        undone = self._undo(granted.json()["entry"]["id"])

        again = self._undo(undone.json()["entry"]["id"])

        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(again.json()["balanceCents"], self.before + 5000)

    def test_a_movement_that_is_not_the_newest_cannot_be_taken_back(self):
        """A sale was rung up after the screen was drawn"""
        granted = self._grant()
        self._grant()

        refused = self._undo(granted.json()["entry"]["id"])

        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertEqual(
            refused.json()["resultData"]["reason"], "not_the_last_entry"
        )

    def test_a_movement_of_another_player_answers_404(self):
        """The pair in the path is checked and not trusted"""
        entry_id = self._grant().json()["entry"]["id"]

        refused = self.client.post(
            f"/organizers/me/companies/{self.company_id}"
            f"/credits/0/entries/{entry_id}/undo",
            headers=self.organizer,
        )

        self.assertEqual(refused.status_code, 404, refused.text)

    def test_the_undo_needs_a_token(self):
        """401 before anything else is considered"""
        anonymous = self.client.post(f"{self._entries_url()}/1/undo")

        self.assertEqual(anonymous.status_code, 401, anonymous.text)
