"""
@module: test_registrations_payment_repository
"""

from datetime import datetime

import pytest

from application.domain.enums.refund_status import RefundStatus
from application.domain.enums.registration_status import RegistrationStatus
from infrastructure.db.queries.registration_queries import (
    LIST_PAYMENT_CHECKS,
    CONFIRM_REGISTRATION_PAYMENT,
    GET_REGISTRATION_BY_ID,
    GET_REGISTRATION_BY_PAYMENT_REFERENCE,
    LIST_REFUNDABLE_REGISTRATIONS_BY_TOURNAMENT,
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

    def test_list_refundable_leaves_out_who_gave_the_seat_back(self):
        """A paid seat the player cancelled is not refunded when the tournament is"""
        self.assertIn(
            "AND (r.status IN ('confirmed', 'checked_in') OR r.status = 'requires_decklist')",
            LIST_REFUNDABLE_REGISTRATIONS_BY_TOURNAMENT,
        )
        self.assertNotIn("cancelled", LIST_REFUNDABLE_REGISTRATIONS_BY_TOURNAMENT)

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
        self.sut.set_refund(
            registration_id=50,
            payment_id="123",
            refund_status=RefundStatus.FAILED,
            refund_reason="late_payment",
        )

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
        self._cursor_mock.fetchall.return_value = [
            {
                "registration_id": 50,
                "tournament_id": 30,
                "company_id": 10,
                "status": "cancelled",
                "payment_reference": "ref-1",
                "payment_id": None,
                "refund_status": None,
            }
        ]

        checks = self.sut.list_payment_checks(since=since, limit=200)

        self.assertEqual([check.registration_id for check in checks], [50])
        self.assertEqual(
            self._executed(LIST_PAYMENT_CHECKS), [{"since": since, "limit": 200}]
        )
        self._conn_mock.commit.assert_called_once()

    def test_list_payment_checks_rolls_back_on_error(self):
        """A failing read is rolled back"""
        self._cursor_mock.execute.side_effect = Exception("db down")

        with self.assertRaises(RepositoryException):
            self.sut.list_payment_checks(since=datetime(2099, 8, 1), limit=200)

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

    def test_reactivate_starts_with_no_payment(self):
        """A revived row is a new attempt: no reference, payment or refund"""
        for column in ("payment_reference = NULL", "payment_id = NULL", "refund_status = NULL"):
            self.assertIn(column, REACTIVATE_REGISTRATION)
