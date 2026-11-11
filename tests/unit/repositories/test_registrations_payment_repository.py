"""
@module: test_registrations_payment_repository
"""

from datetime import datetime

import pytest

from application.domain.enums.refund_status import RefundStatus
from application.domain.enums.registration_status import RegistrationStatus
from application.domain.models.payment_check import PaymentCheckList
from infrastructure.db.queries.registration_queries import (
    CONFIRM_REGISTRATION_PAYMENT,
    GET_REGISTRATION_BY_ID,
    GET_REGISTRATION_BY_PAYMENT_REFERENCE,
    HAS_DECKLIST_CREDIT,
    LIST_CANCELLED_PAYMENT_CHECKS,
    LIST_DUPLICATE_PAYMENT_CHECKS,
    LIST_FAILED_REFUND_CHECKS,
    LIST_GIVEN_BACK_PAYMENT_CHECKS,
    LIST_REFUNDABLE_REGISTRATIONS_BY_TOURNAMENT,
    LIST_SEAT_PAYMENT_CHECKS,
    REACTIVATE_REGISTRATION,
    SET_REGISTRATION_PAYMENT_REFERENCE,
    SET_REGISTRATION_PAYMENT_STATE,
    SET_REGISTRATION_REFUND,
)
from infrastructure.repositories.registrations_repository import RegistrationsRepository
from utils.exceptions.common_exceptions import RepositoryException

from tests.unit.unit_support import RepositoryTestCase


@pytest.mark.usefixtures("registration_row")
class TestRegistrationsPaymentRepository(RepositoryTestCase):
    """Tests for the payment side of RegistrationsRepository"""

    repository = RegistrationsRepository

    def _paid_row(self) -> dict:
        """The registration row with a payment on it."""
        return {
            **self.registration_row,
            "payment_reference": "ref-1",
            "payment_id": "123",
            "refund_status": "refunded",
        }

    def test_get_by_payment_reference_reads_the_payment_columns(self):
        """The reference finds the row, and the payment columns reach the model"""
        self._cursor_mock.fetchone.return_value = self._paid_row()

        result = self.sut.get_by_payment_reference(payment_reference="ref-1")

        self.assertEqual(result.payment_reference, "ref-1")
        self.assertEqual(result.payment_id, "123")
        self.assertEqual(result.refund_status, RefundStatus.REFUNDED)
        self.assertEqual(
            self._executed(GET_REGISTRATION_BY_PAYMENT_REFERENCE),
            [{"payment_reference": "ref-1"}],
        )

    def test_get_by_payment_reference_not_found(self):
        """An unknown reference answers None"""
        self._cursor_mock.fetchone.return_value = None

        self.assertIsNone(self.sut.get_by_payment_reference(payment_reference="nope"))

    def test_get_by_payment_reference_error(self):
        """A failing read surfaces as a RepositoryException"""
        self._cursor_mock.execute.side_effect = Exception("db down")

        with self.assertRaises(RepositoryException):
            self.sut.get_by_payment_reference(payment_reference="ref-1")

    def test_list_refundable_reads_the_tournament(self):
        """The paid and unrefunded seats of one tournament"""
        self._cursor_mock.fetchall.return_value = [self._paid_row()]

        result = self.sut.list_refundable(tournament_id=30)

        self.assertEqual([registration.payment_id for registration in result], ["123"])
        self.assertEqual(
            self._executed(LIST_REFUNDABLE_REGISTRATIONS_BY_TOURNAMENT),
            [{"tournament_id": 30}],
        )

    def test_list_refundable_takes_the_paid_seat_that_was_given_back_too(self):
        """A paid seat cancelled before it was refunded on the spot is refunded with the
        tournament: the status is not a filter"""
        where = LIST_REFUNDABLE_REGISTRATIONS_BY_TOURNAMENT.split("WHERE", 1)[1]

        self.assertNotIn("r.status", where)

    def test_list_refundable_takes_only_paid_seats_with_no_refund_yet(self):
        """A seat never paid has nothing to refund, and one already refunded or
        marked failed is not refunded a second time"""
        self.assertIn("AND r.payment_id IS NOT NULL", LIST_REFUNDABLE_REGISTRATIONS_BY_TOURNAMENT)
        self.assertIn("AND r.refund_status IS NULL", LIST_REFUNDABLE_REGISTRATIONS_BY_TOURNAMENT)

    def test_list_refundable_error(self):
        """A failing read surfaces as a RepositoryException"""
        self._cursor_mock.execute.side_effect = Exception("db down")

        with self.assertRaises(RepositoryException):
            self.sut.list_refundable(tournament_id=30)

    def test_set_payment_reference_writes_and_commits(self):
        """The new reference is stored, the row read back and committed"""
        self._cursor_mock.fetchone.return_value = self.registration_row

        self.sut.set_payment_reference(registration_id=50, payment_reference="ref-2")

        self.assertEqual(
            self._queries(), [SET_REGISTRATION_PAYMENT_REFERENCE, GET_REGISTRATION_BY_ID]
        )
        self.assertEqual(
            self._executed(SET_REGISTRATION_PAYMENT_REFERENCE),
            [{"id": 50, "payment_reference": "ref-2"}],
        )
        self._conn_mock.commit.assert_called_once()

    def test_set_payment_reference_rolls_back_on_error(self):
        """A failing write is rolled back"""
        self._cursor_mock.execute.side_effect = Exception("db down")

        with self.assertRaises(RepositoryException):
            self.sut.set_payment_reference(registration_id=50, payment_reference="ref-2")

        self._conn_mock.rollback.assert_called_once()
        self._conn_mock.commit.assert_not_called()

    def test_mark_paid_writes_status_and_payment_in_one_statement(self):
        """The status and the payment id land together, in one commit"""
        self._cursor_mock.fetchone.return_value = self.registration_row

        self.sut.mark_paid(
            registration_id=50, status=RegistrationStatus.CONFIRMED, payment_id="123"
        )

        self.assertEqual(self._queries(), [CONFIRM_REGISTRATION_PAYMENT, GET_REGISTRATION_BY_ID])
        self.assertEqual(
            self._executed(CONFIRM_REGISTRATION_PAYMENT),
            [{"id": 50, "status": "confirmed", "payment_id": "123"}],
        )
        self._conn_mock.commit.assert_called_once()

    def test_mark_paid_rolls_back_on_error(self):
        """A failing write is rolled back"""
        self._cursor_mock.execute.side_effect = Exception("db down")

        with self.assertRaises(RepositoryException):
            self.sut.mark_paid(
                registration_id=50, status=RegistrationStatus.CONFIRMED, payment_id="123"
            )

        self._conn_mock.rollback.assert_called_once()

    def test_set_refund_writes_and_commits(self):
        """The refund outcome is stored with the payment it is about"""
        self._cursor_mock.rowcount = 1

        changed = self.sut.set_refund(
            registration_id=50,
            payment_id="123",
            refund_status=RefundStatus.FAILED,
            refund_reason="late_payment",
        )

        self.assertTrue(changed)

        self.assertEqual(
            self._executed(SET_REGISTRATION_REFUND),
            [
                {
                    "id": 50,
                    "payment_id": "123",
                    "refund_status": "failed",
                    "refund_reason": "late_payment",
                }
            ],
        )
        self._conn_mock.commit.assert_called_once()

    def test_set_refund_says_when_it_changed_nothing(self):
        """A row already refunded, or holding another payment, is left alone and says so"""
        self._cursor_mock.rowcount = 0

        changed = self.sut.set_refund(
            registration_id=50, payment_id="123", refund_status=RefundStatus.REFUNDED
        )

        self.assertFalse(changed)
        self._conn_mock.commit.assert_called_once()

    def test_set_payment_state_writes_and_commits(self):
        """The state the webhook found is stored with the payment it is about"""
        created = datetime(2099, 10, 1, 12)
        expires = datetime(2099, 10, 1, 12, 30)

        self.sut.set_payment_state(
            registration_id=50,
            status="pending",
            payment_id="123",
            created_at=created,
            expires_at=expires,
        )

        self.assertEqual(
            self._executed(SET_REGISTRATION_PAYMENT_STATE),
            [
                {
                    "id": 50,
                    "status": "pending",
                    "payment_id": "123",
                    "created_at": created,
                    "expires_at": expires,
                }
            ],
        )
        self._conn_mock.commit.assert_called_once()
        # An older payment never overwrites a newer one; the same payment always does.
        self.assertIn("last_payment_at <= %(created_at)s", SET_REGISTRATION_PAYMENT_STATE)
        self.assertIn("last_payment_id = %(payment_id)s", SET_REGISTRATION_PAYMENT_STATE)

    def test_set_payment_state_rolls_back_on_error(self):
        """A failing write is rolled back"""
        self._cursor_mock.execute.side_effect = Exception("db down")

        with self.assertRaises(RepositoryException):
            self.sut.set_payment_state(
                registration_id=50,
                status="pending",
                payment_id="123",
                created_at=None,
                expires_at=None,
            )

        self._conn_mock.rollback.assert_called_once()

    def test_list_payment_checks_reads_and_ends_the_transaction(self):
        """The rows come back as checks, and the read holds nothing open"""
        since = datetime(2099, 8, 1)
        row = {
            "registration_id": 50,
            "tournament_id": 30,
            "company_id": 10,
            "status": "cancelled",
            "payment_reference": "ref-1",
            "payment_id": None,
            "refund_status": None,
        }
        self._cursor_mock.fetchall.return_value = [row]

        checks, left_out = self.sut.list_payment_checks(
            which=PaymentCheckList.CANCELLED, since=since, limit=200
        )

        self.assertEqual([check.registration_id for check in checks], [50])
        self.assertEqual(left_out, set())
        self.assertEqual(self._executed(LIST_CANCELLED_PAYMENT_CHECKS), [{"since": since}])
        self._conn_mock.commit.assert_called_once()

    def test_each_list_runs_its_own_query(self):
        """The five lists are five queries"""
        self._cursor_mock.fetchall.return_value = []

        for which, query in (
            (PaymentCheckList.CANCELLED, LIST_CANCELLED_PAYMENT_CHECKS),
            (PaymentCheckList.FAILED_REFUND, LIST_FAILED_REFUND_CHECKS),
            (PaymentCheckList.SEAT, LIST_SEAT_PAYMENT_CHECKS),
            (PaymentCheckList.DUPLICATE, LIST_DUPLICATE_PAYMENT_CHECKS),
            (PaymentCheckList.GIVEN_BACK, LIST_GIVEN_BACK_PAYMENT_CHECKS),
        ):
            with self.subTest(which=which):
                self._cursor_mock.execute.reset_mock()

                self.sut.list_payment_checks(which=which, since=datetime(2099, 8, 1), limit=5)

                self.assertEqual(len(self._executed(query)), 1)

    def test_the_duplicates_are_searched_in_seats_held_and_in_every_one_given_back(self):
        """A payment is applied to a held seat, or to a given-back one, refunded or not: a row
        that only stores a refunded stray is left out, the webhook may still be bringing the
        payment that pays it"""
        query = " ".join(LIST_DUPLICATE_PAYMENT_CHECKS.split())

        self.assertIn("AND r.payment_id IS NOT NULL AND r.payment_reference IS NOT NULL", query)
        self.assertIn(
            "AND r.status IN ('confirmed', 'checked_in', 'requires_decklist', 'cancelled') "
            "ORDER BY",
            query,
        )
        self.assertNotIn("refund_status IS", query)
        self.assertIn("t.entry_fee > 0 AND r.registered_at >= %(since)s", query)
        self.assertIn("ORDER BY r.registered_at DESC, r.id DESC", query)

    def test_the_seats_given_back_are_the_cancelled_ones_holding_an_unrefunded_payment(self):
        """The process stopped between the cancellation and the gateway. A seat the start took
        back for a missing decklist is not one: its entry fee came back as store credit"""
        query = " ".join(LIST_GIVEN_BACK_PAYMENT_CHECKS.split())

        self.assertIn(
            "AND r.status = 'cancelled' AND r.payment_id IS NOT NULL "
            "AND r.refund_status IS NULL AND NOT EXISTS ( SELECT 1 FROM store_credit_entry c "
            "WHERE c.tournament_id = r.tournament_id AND c.player_id = r.player_id "
            "AND c.reason = 'decklist_refund' ) ORDER BY r.registered_at DESC, r.id DESC",
            query,
        )
        self.assertIn("t.entry_fee > 0 AND r.registered_at >= %(since)s", query)

    def test_an_empty_list_leaves_nothing_out(self):
        """No row: nothing was left out, so the job is not 'partial'"""
        self._cursor_mock.fetchall.return_value = []

        for which in PaymentCheckList:
            with self.subTest(which=which):
                checks, left_out = self.sut.list_payment_checks(
                    which=which, since=datetime(2099, 8, 1), limit=5
                )

                self.assertEqual(checks, [])
                self.assertEqual(left_out, set())

    def test_the_limit_keeps_the_newest_and_gives_the_ids_it_left_out(self):
        """The rows come newest first: the first `limit` are checked, the rest are told by id"""
        base = {
            "tournament_id": 30,
            "company_id": 10,
            "status": "confirmed",
            "payment_reference": "ref",
            "payment_id": "1",
            "refund_status": None,
        }
        self._cursor_mock.fetchall.return_value = [
            {**base, "registration_id": 50 + i} for i in range(7)
        ]

        checks, left_out = self.sut.list_payment_checks(
            which=PaymentCheckList.SEAT, since=datetime(2099, 8, 1), limit=2
        )

        self.assertEqual([check.registration_id for check in checks], [50, 51])
        self.assertEqual(left_out, {52, 53, 54, 55, 56})

    def test_list_payment_checks_rolls_back_on_error(self):
        """A failing read is rolled back"""
        self._cursor_mock.execute.side_effect = Exception("db down")

        with self.assertRaises(RepositoryException):
            self.sut.list_payment_checks(
                which=PaymentCheckList.SEAT, since=datetime(2099, 8, 1), limit=200
            )

        self._conn_mock.rollback.assert_called_once()

    def test_has_decklist_credit_asks_the_same_rule_as_the_list_of_the_seats_given_back(self):
        """A decklist credit of this tournament for this player, read and committed"""
        self._cursor_mock.fetchone.return_value = {"found": True}

        self.assertIs(self.sut.has_decklist_credit(tournament_id=30, player_id=7), True)

        self.assertEqual(
            self._executed(HAS_DECKLIST_CREDIT), [{"tournament_id": 30, "player_id": 7}]
        )
        self.assertEqual(
            " ".join(HAS_DECKLIST_CREDIT.split()),
            "SELECT EXISTS ( SELECT 1 FROM store_credit_entry c "
            "WHERE c.tournament_id = %(tournament_id)s AND c.player_id = %(player_id)s "
            "AND c.reason = 'decklist_refund' ) AS found",
        )
        self._conn_mock.commit.assert_called_once()

    def test_has_decklist_credit_rolls_back_on_error(self):
        """A failing read is rolled back"""
        self._cursor_mock.execute.side_effect = Exception("db down")

        with self.assertRaises(RepositoryException):
            self.sut.has_decklist_credit(tournament_id=30, player_id=7)

        self._conn_mock.rollback.assert_called_once()

    def test_set_refund_rolls_back_on_error(self):
        """A failing write is rolled back"""
        self._cursor_mock.execute.side_effect = Exception("db down")

        with self.assertRaises(RepositoryException):
            self.sut.set_refund(
                registration_id=50, payment_id="123", refund_status=RefundStatus.REFUNDED
            )

        self._conn_mock.rollback.assert_called_once()

    def test_set_refund_keeps_a_row_holding_another_payment(self):
        """The statement only writes a row with no payment or with this same one"""
        self.assertIn("payment_id IS NULL OR payment_id = %(payment_id)s", SET_REGISTRATION_REFUND)

    def test_set_refund_never_writes_over_a_refunded_row(self):
        """A failure of a repeated notification does not undo a refund, nor a second one count"""
        self.assertIn("refund_status IS DISTINCT FROM 'refunded'", SET_REGISTRATION_REFUND)

    def test_reactivate_starts_with_no_payment(self):
        """A revived row is a new attempt: no reference, payment or refund"""
        for column in (
            "payment_reference = NULL",
            "payment_id = NULL",
            "refund_status = NULL",
            "refund_reason = NULL",
            "last_payment_status = NULL",
            "last_payment_id = NULL",
            "last_payment_at = NULL",
            "last_payment_expires_at = NULL",
        ):
            with self.subTest(column=column):
                self.assertIn(column, REACTIVATE_REGISTRATION)

    def test_a_confirmed_payment_clears_the_refund_it_may_have_had(self):
        """A revived seat that was marked refunded or failed is a paid seat again"""
        for column in ("refund_status = NULL", "refund_reason = NULL", "held_until = NULL"):
            with self.subTest(column=column):
                self.assertIn(column, CONFIRM_REGISTRATION_PAYMENT)
