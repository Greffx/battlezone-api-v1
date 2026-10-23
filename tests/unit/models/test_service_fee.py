"""
@module: test_service_fee
"""

from unittest import TestCase

from application.domain.models.service_fee import (
    SERVICE_FEE_PERCENT,
    service_fee,
    total_due,
)


class TestServiceFee(TestCase):
    """Test class for the service fee charged on top of the entry fee"""

    def test_service_fee_percent_is_seven(self):
        """The contract fixes the share at 7%"""
        self.assertEqual(SERVICE_FEE_PERCENT, 7)

    def test_service_fee_rounds_to_the_cent(self):
        """Exact, small and free entry fees, in cents"""
        cases = {
            0: 0,
            1: 0,
            7: 0,  # 0.49 goes down
            8: 1,  # 0.56 goes up
            15: 1,  # 1.05
            4000: 280,
        }
        for entry_fee, expected in cases.items():
            with self.subTest(entry_fee=entry_fee):
                self.assertEqual(service_fee(entry_fee), expected)

    def test_service_fee_rounds_half_up(self):
        """A half cent goes up, even where half to even would go down"""
        cases = {
            50: 4,  # 3.5
            150: 11,  # 10.5, which round() on a float takes to 10
            350: 25,  # 24.5, which round() on a float takes to 24
        }
        for entry_fee, expected in cases.items():
            with self.subTest(entry_fee=entry_fee):
                self.assertEqual(service_fee(entry_fee), expected)

    def test_total_due_adds_the_fee_to_the_entry_fee(self):
        """The player pays the entry fee plus the fee on top"""
        self.assertEqual(total_due(4000), 4280)
        self.assertEqual(total_due(150), 161)
        self.assertEqual(total_due(0), 0)
