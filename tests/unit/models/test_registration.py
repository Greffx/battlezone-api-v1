"""
@module: test_registration
"""

from datetime import timedelta
from unittest import TestCase

from application.domain.enums.registration_status import RegistrationStatus
from application.domain.models.player import Player
from application.domain.models.registration import (
    WAITLIST_NOTICE_COOLDOWN,
    Registration,
)
from utils.datetime_utils import now

PLAYER = Player(id=40, user_id=1, name="Gilson", email="gilson@email.com")


def _registration(**overrides) -> Registration:
    """Build a registration of the player in a tournament."""
    data = {
        "id": 50,
        "player": PLAYER,
        "tournament_id": 30,
        "status": RegistrationStatus.CONFIRMED,
        "registered_at": now(),
    }
    data.update(overrides)
    return Registration(**data)


class TestRegistration(TestCase):
    """Tests for the state rules of a registration"""

    def setUp(self):
        self.now = now()
        self.starts_at = self.now + timedelta(days=1)

    def test_occupies_seat_when_confirmed(self):
        """A confirmed player is taking a seat"""
        self.assertTrue(_registration().occupies_seat(self.now, starts_at=self.starts_at))

    def test_occupies_seat_when_checked_in(self):
        """A player already at the store is taking a seat"""
        registration = _registration(status=RegistrationStatus.CHECKED_IN)

        self.assertTrue(registration.occupies_seat(self.now, starts_at=self.starts_at))

    def test_occupies_seat_while_the_hold_stands(self):
        """A hold inside its deadline is taking a seat"""
        registration = _registration(
            status=RegistrationStatus.HELD, held_until=self.now + timedelta(minutes=5)
        )

        self.assertTrue(registration.occupies_seat(self.now, starts_at=self.starts_at))

    def test_does_not_occupy_seat_with_an_expired_hold(self):
        """An expired hold takes nothing, so the seat counts as free again"""
        registration = _registration(
            status=RegistrationStatus.HELD, held_until=self.now - timedelta(seconds=1)
        )

        self.assertFalse(registration.occupies_seat(self.now, starts_at=self.starts_at))
        self.assertFalse(registration.has_valid_hold(self.now))

    def test_does_not_occupy_seat_without_a_deadline(self):
        """A held row with no deadline is broken data, and holds nothing"""
        registration = _registration(status=RegistrationStatus.HELD)

        self.assertFalse(registration.occupies_seat(self.now, starts_at=self.starts_at))

    def test_does_not_occupy_seat_when_waitlisted(self):
        """Waiting in the queue is not having a seat"""
        registration = _registration(status=RegistrationStatus.WAITLISTED)

        self.assertFalse(registration.occupies_seat(self.now, starts_at=self.starts_at))

    def test_does_not_occupy_seat_when_cancelled(self):
        """A cancelled registration gave the seat back"""
        registration = _registration(status=RegistrationStatus.CANCELLED)

        self.assertFalse(registration.occupies_seat(self.now, starts_at=self.starts_at))

    def test_occupies_seat_while_the_payment_is_due(self):
        """A sign-up inside its payment deadline is taking a seat"""
        registration = _registration(
            status=RegistrationStatus.AWAITING_PAYMENT,
            held_until=self.now + timedelta(minutes=5),
        )

        self.assertTrue(registration.occupies_seat(self.now, starts_at=self.starts_at))
        self.assertTrue(registration.has_valid_hold(self.now))

    def test_does_not_occupy_seat_once_the_payment_deadline_passed(self):
        """Nobody has to act: the deadline passing is what frees the seat"""
        registration = _registration(
            status=RegistrationStatus.AWAITING_PAYMENT,
            held_until=self.now - timedelta(seconds=1),
        )

        self.assertFalse(registration.occupies_seat(self.now, starts_at=self.starts_at))
        self.assertFalse(registration.has_valid_hold(self.now))

    def test_occupies_seat_while_the_decklist_is_not_due(self):
        """Owing a list keeps the seat until ten minutes before the start"""
        registration = _registration(status=RegistrationStatus.REQUIRES_DECKLIST)
        # Written out rather than read from DECKLIST_LEAD, so a change to the
        # lead fails here instead of travelling through the test.
        starts_at = self.now + timedelta(minutes=10, seconds=1)

        self.assertTrue(registration.occupies_seat(self.now, starts_at=starts_at))

    def test_does_not_occupy_seat_once_the_decklist_is_due(self):
        """Ten minutes before the start, a list still owed holds nothing"""
        registration = _registration(status=RegistrationStatus.REQUIRES_DECKLIST)

        self.assertFalse(
            registration.occupies_seat(
                self.now, starts_at=self.now + timedelta(minutes=10)
            )
        )

    def test_owing_a_decklist_is_not_playing(self):
        """Only confirmed or checked in is in the field the start counts"""
        registration = _registration(status=RegistrationStatus.REQUIRES_DECKLIST)

        self.assertFalse(registration.is_active())
        self.assertFalse(registration.has_valid_hold(self.now))

    def test_can_be_notified_when_never_told(self):
        """Nobody told this player about a seat yet"""
        self.assertTrue(_registration().can_be_notified_about_seat(self.now))

    def test_cannot_be_notified_inside_the_cooldown(self):
        """A player told minutes ago is not told again"""
        registration = _registration(
            waitlist_notified_at=self.now - WAITLIST_NOTICE_COOLDOWN + timedelta(minutes=1)
        )

        self.assertFalse(registration.can_be_notified_about_seat(self.now))

    def test_can_be_notified_after_the_cooldown(self):
        """Once the window passed, the next free seat is worth an email"""
        registration = _registration(
            waitlist_notified_at=self.now - WAITLIST_NOTICE_COOLDOWN - timedelta(minutes=1)
        )

        self.assertTrue(registration.can_be_notified_about_seat(self.now))

    def test_rules_fall_back_to_the_clock(self):
        """Without a reference time the rules read the platform clock"""
        registration = _registration(
            status=RegistrationStatus.HELD, held_until=now() + timedelta(minutes=5)
        )

        self.assertTrue(registration.occupies_seat(starts_at=now() + timedelta(days=1)))
        self.assertTrue(registration.can_be_notified_about_seat())
