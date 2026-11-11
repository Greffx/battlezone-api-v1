"""
@module: test_registration
"""

from datetime import timedelta
from unittest import TestCase

from application.domain.enums.registration_status import RegistrationStatus
from application.domain.models.player import Player
from application.domain.models.registration import OFFER_DURATION, PAYMENT_DURATION, Registration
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

    def test_rules_fall_back_to_the_clock(self):
        """Without a reference time the rules read the platform clock"""
        registration = _registration(
            status=RegistrationStatus.HELD, held_until=now() + timedelta(minutes=5)
        )

        self.assertTrue(registration.occupies_seat(starts_at=now() + timedelta(days=1)))

    def test_the_offer_lasts_thirty_minutes_and_a_direct_payment_twenty(self):
        """The seat reserved for the first of the queue is theirs for 30 minutes, no more; a fresh
        sign-up has 20 to pay"""
        self.assertEqual(OFFER_DURATION, timedelta(minutes=30))
        self.assertEqual(PAYMENT_DURATION, timedelta(minutes=20))

    def test_waitlist_position_is_empty_until_the_read_fills_it(self):
        """The position comes from the query, and only for a waitlisted registration"""
        self.assertIsNone(_registration().waitlist_position)
        self.assertEqual(
            _registration(
                status=RegistrationStatus.WAITLISTED, waitlist_position=3
            ).waitlist_position,
            3,
        )


class TestLostToDeadline(TestCase):
    """What tells a cancellation by the deadline from the others"""

    def test_only_a_cancelled_registration_that_kept_its_deadline_lost_to_it(self):
        """cancelled with a deadline: yes; cancelled without one, or still alive: no"""
        deadline = now()

        for status, held_until, expected in (
            (RegistrationStatus.CANCELLED, deadline, True),
            (RegistrationStatus.CANCELLED, None, False),
            (RegistrationStatus.HELD, deadline, False),
            (RegistrationStatus.AWAITING_PAYMENT, deadline, False),
            (RegistrationStatus.CONFIRMED, None, False),
        ):
            with self.subTest(status=status, held_until=held_until):
                registration = _registration(status=status, held_until=held_until)

                self.assertEqual(registration.lost_to_deadline(), expected)


class TestPaymentInProgress(TestCase):
    """What blocks a second "Pagar": the last state the webhook reported"""

    def test_a_pix_waiting_or_a_card_in_analysis_is_in_progress_until_it_resolves(self):
        """pending and in_process, on a seat still waiting for the payment"""
        for state in ("pending", "in_process"):
            for status in (RegistrationStatus.HELD, RegistrationStatus.AWAITING_PAYMENT):
                with self.subTest(state=state, status=status):
                    registration = _registration(status=status, last_payment_status=state)

                    self.assertTrue(registration.payment_in_progress())

    def test_every_other_state_leaves_the_button_free(self):
        """Refused, cancelled, expired, refunded, charged back, approved, or never reported"""
        for state in (
            "rejected",
            "cancelled",
            "expired",
            "refunded",
            "charged_back",
            "approved",
            None,
        ):
            with self.subTest(state=state):
                registration = _registration(
                    status=RegistrationStatus.AWAITING_PAYMENT, last_payment_status=state
                )

                self.assertFalse(registration.payment_in_progress())

    def test_a_pix_past_its_hour_is_no_longer_in_progress(self):
        """The Pix runs out by itself: the button comes back with no word from the gateway"""
        moment = now()
        registration = _registration(
            status=RegistrationStatus.AWAITING_PAYMENT,
            last_payment_status="pending",
            last_payment_expires_at=moment,
        )

        self.assertTrue(registration.payment_in_progress(moment - timedelta(seconds=1)))
        self.assertFalse(registration.payment_in_progress(moment))

    def test_a_registration_that_is_not_waiting_for_payment_has_nothing_in_progress(self):
        """Confirmed, cancelled or queued: no button to block"""
        for status in (
            RegistrationStatus.CONFIRMED,
            RegistrationStatus.CANCELLED,
            RegistrationStatus.WAITLISTED,
        ):
            with self.subTest(status=status):
                self.assertFalse(
                    _registration(
                        status=status, last_payment_status="pending"
                    ).payment_in_progress()
                )
