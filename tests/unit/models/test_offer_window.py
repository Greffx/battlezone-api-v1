"""
@module: test_offer_window
"""

from datetime import datetime, timedelta
from unittest import TestCase

from application.domain.models.offer_window import (
    in_quiet_hours,
    next_offer_time,
    offer_deadline,
)


class TestOfferWindow(TestCase):
    """No offers from 22:00 to 08:00, and the 30 minutes only run outside the night"""

    def test_the_night_goes_from_22_to_the_first_second_before_8(self):
        """The edges: 21:59:59 is day, 22:00 is night, 07:59:59 is night, 08:00 is day"""
        for moment, night in (
            (datetime(2026, 11, 3, 21, 59, 59), False),
            (datetime(2026, 11, 3, 22, 0), True),
            (datetime(2026, 11, 3, 23, 30), True),
            (datetime(2026, 11, 4, 0, 0), True),
            (datetime(2026, 11, 4, 7, 59, 59), True),
            (datetime(2026, 11, 4, 8, 0), False),
            (datetime(2026, 11, 4, 12, 0), False),
        ):
            with self.subTest(moment=moment):
                self.assertEqual(in_quiet_hours(moment), night)

    def test_a_seat_that_opens_at_night_is_offered_at_8(self):
        """23:00 waits for 08:00 of the next day; 03:00 waits for 08:00 of the same day"""
        self.assertEqual(
            next_offer_time(datetime(2026, 11, 3, 23, 0)), datetime(2026, 11, 4, 8, 0)
        )
        self.assertEqual(
            next_offer_time(datetime(2026, 11, 4, 3, 0)), datetime(2026, 11, 4, 8, 0)
        )
        self.assertEqual(
            next_offer_time(datetime(2026, 11, 4, 14, 5)), datetime(2026, 11, 4, 14, 5)
        )

    def test_an_offer_by_day_lasts_30_minutes(self):
        """08:00 gives 08:30, and 21:30 gives exactly 22:00"""
        self.assertEqual(
            offer_deadline(datetime(2026, 11, 4, 8, 0)), datetime(2026, 11, 4, 8, 30)
        )
        self.assertEqual(
            offer_deadline(datetime(2026, 11, 4, 14, 30)), datetime(2026, 11, 4, 15, 0)
        )
        self.assertEqual(
            offer_deadline(datetime(2026, 11, 3, 21, 30)), datetime(2026, 11, 3, 22, 0)
        )

    def test_an_offer_that_reaches_the_night_is_paused_until_8(self):
        """21:50 has 10 minutes until 22:00 and 20 more from 08:00; 21:40 has 20 and 10"""
        self.assertEqual(
            offer_deadline(datetime(2026, 11, 3, 21, 50)), datetime(2026, 11, 4, 8, 20)
        )
        self.assertEqual(
            offer_deadline(datetime(2026, 11, 3, 21, 59, 30)),
            datetime(2026, 11, 4, 8, 29, 30),
        )
        self.assertEqual(
            offer_deadline(datetime(2026, 11, 3, 21, 40)), datetime(2026, 11, 4, 8, 10)
        )

    def test_the_pause_crosses_the_end_of_the_month_and_of_the_year(self):
        """The next morning may be another month or another year"""
        self.assertEqual(
            offer_deadline(datetime(2026, 11, 30, 21, 50)), datetime(2026, 12, 1, 8, 20)
        )
        self.assertEqual(
            offer_deadline(datetime(2026, 12, 31, 21, 55)), datetime(2027, 1, 1, 8, 25)
        )
        self.assertEqual(
            offer_deadline(datetime(2028, 2, 28, 21, 50)), datetime(2028, 2, 29, 8, 20)
        )

    def test_a_start_inside_the_night_is_read_as_8(self):
        """Never made, but the function answers all the same"""
        self.assertEqual(
            offer_deadline(datetime(2026, 11, 3, 23, 0)), datetime(2026, 11, 4, 8, 30)
        )
        self.assertEqual(
            offer_deadline(datetime(2026, 11, 4, 2, 0)), datetime(2026, 11, 4, 8, 30)
        )

    def test_the_duration_can_be_given(self):
        """The same rule for any duration"""
        self.assertEqual(
            offer_deadline(datetime(2026, 11, 3, 21, 50), timedelta(minutes=5)),
            datetime(2026, 11, 3, 21, 55),
        )
