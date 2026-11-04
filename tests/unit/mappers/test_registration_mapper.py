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
