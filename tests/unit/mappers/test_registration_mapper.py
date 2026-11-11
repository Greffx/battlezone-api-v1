"""
@module: test_registration_mapper
"""

from datetime import timedelta
from unittest import TestCase

from api.mappers.registration_mapper import (
    to_my_tournament_response,
    to_player_registration_response,
    to_response,
    to_tournament_response,
)
from application.domain.enums.refund_status import RefundStatus
from application.domain.enums.registration_status import RegistrationStatus
from application.domain.enums.tournament_status import TournamentStatus
from application.domain.models.player import Player
from application.domain.models.registration import Registration
from tests.unit.controllers.test_player_controller import _registered_tournament
from tests.unit.services.test_registrations_service import _player_registration
from utils.datetime_utils import now

PLAYER = Player(id=40, user_id=1, name="Gilson", email="gilson@email.com")


class TestTotalDueOfTheOrganizerRow(TestCase):
    """What goes back when the organizer removes a paid seat"""

    def test_the_organizer_row_carries_the_total_and_it_is_published_as_total_due(self):
        """Entry fee plus service fee, in cents; null when the read did not fill it"""
        filled = Registration(
            id=50,
            player=PLAYER,
            tournament_id=30,
            status=RegistrationStatus.CONFIRMED,
            registered_at=now(),
            total_due=1070,
        )
        empty = filled.model_copy(update={"total_due": None})

        published = to_tournament_response(filled).model_dump(by_alias=True)

        self.assertEqual(published["totalDue"], 1070)
        self.assertIsNone(to_tournament_response(empty).total_due)


class TestRefundStatusOfTheResponses(TestCase):
    """`refundStatus` on the reads the cancel dialogs open from"""

    def test_every_read_of_a_registration_publishes_its_refund_mark(self):
        """The player's own registration, a row of "my registrations" and the organizer row:
        `refunded`, `failed` or null; the reason only on the player's own two, the payment id
        on none"""
        for mark, expected, reason in (
            (RefundStatus.FAILED, "failed", "late_payment"),
            (RefundStatus.REFUNDED, "refunded", "seat_taken"),
            (None, None, None),
        ):
            with self.subTest(mark=mark):
                registration = Registration(
                    id=50,
                    player=PLAYER,
                    tournament_id=30,
                    status=RegistrationStatus.CANCELLED,
                    registered_at=now(),
                    payment_id="111",
                    refund_status=mark,
                    refund_reason=reason,
                )
                own = _player_registration(
                    status=RegistrationStatus.CANCELLED, refund_status=mark, refund_reason=reason
                )

                players = [
                    to_response(registration).model_dump(by_alias=True),
                    to_player_registration_response(own).model_dump(by_alias=True),
                ]
                organizer = to_tournament_response(registration).model_dump(by_alias=True)

                for row in [*players, organizer]:
                    self.assertEqual(row["refundStatus"], expected)
                    self.assertNotIn("paymentId", row)
                for row in players:
                    self.assertEqual(row["refundReason"], reason)
                self.assertNotIn("refundReason", organizer)


class TestDeadlineOfTheResponse(TestCase):
    """The deadline the screens read"""

    @staticmethod
    def _registration(status: RegistrationStatus) -> Registration:
        return Registration(
            id=50,
            player=PLAYER,
            tournament_id=30,
            status=status,
            registered_at=now(),
            held_until=now() - timedelta(minutes=6),
        )

    def test_a_cancelled_registration_shows_no_deadline_though_the_job_kept_it(self):
        """The deadline kept to revive a late payment is not published"""
        cancelled = self._registration(RegistrationStatus.CANCELLED)

        self.assertIsNone(to_response(cancelled).held_until)
        self.assertIsNone(to_tournament_response(cancelled).held_until)

    def test_a_held_or_awaiting_registration_shows_its_deadline(self):
        """The deadline is the reason it is there"""
        for status in (RegistrationStatus.HELD, RegistrationStatus.AWAITING_PAYMENT):
            with self.subTest(status=status):
                registration = self._registration(status)

                self.assertEqual(to_response(registration).held_until, registration.held_until)
                self.assertEqual(
                    to_tournament_response(registration).held_until, registration.held_until
                )


class TestPaymentInProgressOfTheResponse(TestCase):
    """The flag the screens read to keep the pay button off"""

    def test_the_player_responses_carry_it_and_the_organizer_one_does_not(self):
        """True for a Pix waiting, false once it is refused"""
        waiting = Registration(
            id=50,
            player=PLAYER,
            tournament_id=30,
            status=RegistrationStatus.AWAITING_PAYMENT,
            held_until=now() + timedelta(minutes=5),
            last_payment_status="pending",
        )
        refused = waiting.model_copy(update={"last_payment_status": "rejected"})

        self.assertTrue(to_response(waiting).payment_in_progress)
        self.assertFalse(to_response(refused).payment_in_progress)
        self.assertTrue(to_response(waiting).model_dump(by_alias=True)["paymentInProgress"])
        self.assertNotIn(
            "paymentInProgress", to_tournament_response(waiting).model_dump(by_alias=True)
        )


class TestPlayerRegistrationResponse(TestCase):
    """The row of "Minhas inscrições": the card takes its pay button state from here"""

    def test_it_carries_the_deadline_of_a_seat_that_waits_and_none_for_a_cancelled_one(self):
        """The deadline the job kept to revive a late payment is not published"""
        held_until = now() + timedelta(minutes=5)
        cases = (
            (RegistrationStatus.AWAITING_PAYMENT, held_until, held_until),
            (RegistrationStatus.HELD, held_until, held_until),
            (RegistrationStatus.CANCELLED, held_until, None),
        )
        for status, kept, shown in cases:
            with self.subTest(status=status):
                response = to_player_registration_response(
                    _player_registration(status=status, held_until=kept)
                )

                self.assertEqual(response.held_until, shown)
                self.assertEqual(response.model_dump(by_alias=True)["heldUntil"], shown)

    def test_it_says_when_a_payment_is_in_progress(self):
        """True for a Pix waiting, false once it is refused, in the key the front reads"""
        for state, expected in (("pending", True), ("in_process", True), ("rejected", False)):
            with self.subTest(state=state):
                response = to_player_registration_response(
                    _player_registration(
                        status=RegistrationStatus.AWAITING_PAYMENT,
                        held_until=now() + timedelta(minutes=5),
                        last_payment_status=state,
                    )
                )

                self.assertIs(response.payment_in_progress, expected)
                self.assertIs(response.model_dump(by_alias=True)["paymentInProgress"], expected)


class TestMyTournamentResponse(TestCase):
    """The read-only view of a tournament the player signed up for"""

    def test_the_registration_carries_the_refund_status_and_nothing_else_of_the_payment(self):
        """refunded, failed or null, in the key the screen reads"""
        for stored, shown in (
            (RefundStatus.REFUNDED, "refunded"),
            (RefundStatus.FAILED, "failed"),
            (None, None),
        ):
            with self.subTest(stored=stored):
                response = to_my_tournament_response(
                    _registered_tournament(
                        status=TournamentStatus.CANCELLED,
                        payment_id="800000123",
                        refund_status=stored,
                        refund_reason="tournament_cancelled",
                    )
                )
                registration = response.model_dump(by_alias=True)["registration"]

                self.assertEqual(registration["refundStatus"], shown)
                self.assertEqual(
                    set(registration),
                    {
                        "status",
                        "placement",
                        "pointsAwarded",
                        "coinsAwarded",
                        "refundStatus",
                        "heldUntil",
                        "paymentInProgress",
                    },
                )

    def test_the_deadline_is_published_only_while_it_is_one(self):
        """Awaiting payment shows it; a cancelled seat that kept it for a late
        payment shows null, as the list does"""
        held_until = now() + timedelta(minutes=5)

        for status, shown in (
            (RegistrationStatus.AWAITING_PAYMENT, held_until),
            (RegistrationStatus.HELD, held_until),
            (RegistrationStatus.CANCELLED, None),
        ):
            with self.subTest(status=status):
                response = to_my_tournament_response(
                    _registered_tournament(
                        status=TournamentStatus.OPEN,
                        registration_status=status,
                        held_until=held_until,
                    )
                )

                self.assertEqual(
                    response.model_dump(by_alias=True)["registration"]["heldUntil"], shown
                )

    def test_it_says_when_a_payment_is_in_progress(self):
        """True for a Pix waiting, false once it is refused, in the key the screen reads"""
        for state, expected in (("pending", True), ("in_process", True), ("rejected", False)):
            with self.subTest(state=state):
                response = to_my_tournament_response(
                    _registered_tournament(
                        status=TournamentStatus.OPEN,
                        held_until=now() + timedelta(minutes=5),
                        last_payment_status=state,
                        registration_status=RegistrationStatus.AWAITING_PAYMENT,
                    )
                )

                self.assertIs(
                    response.model_dump(by_alias=True)["registration"]["paymentInProgress"],
                    expected,
                )
