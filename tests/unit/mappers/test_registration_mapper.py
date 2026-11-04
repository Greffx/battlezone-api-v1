"""
@module: test_registration_mapper
"""

from datetime import timedelta
from unittest import TestCase

from api.mappers.registration_mapper import to_response, to_tournament_response
from application.domain.enums.registration_status import RegistrationStatus
from application.domain.models.player import Player
from application.domain.models.registration import Registration
from utils.datetime_utils import now

PLAYER = Player(id=40, user_id=1, name="Gilson", email="gilson@email.com")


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
        self.assertNotIn("paymentInProgress", to_tournament_response(waiting).model_dump(by_alias=True))
