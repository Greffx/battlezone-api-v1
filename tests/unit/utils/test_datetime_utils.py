"""
@module: test_datetime_utils
"""

from datetime import datetime, timedelta, timezone
from unittest import TestCase

from utils.datetime_utils import APP_TIMEZONE, now


class TestDatetimeUtils(TestCase):
    """The platform clock has to mean the same thing on every machine"""

    def test_now_is_naive(self):
        """The TIMESTAMP columns carry no zone, so neither can the clock"""
        self.assertIsNone(now().tzinfo)

    def test_now_follows_sao_paulo_and_not_the_machine(self):
        """A server on UTC must still answer with the Brazilian wall clock"""
        esperado = datetime.now(APP_TIMEZONE).replace(tzinfo=None)

        self.assertLess(abs(now() - esperado), timedelta(seconds=2))

    def test_now_is_three_hours_behind_utc(self):
        """Brazil dropped daylight saving in 2019, so the offset is fixed"""
        utc = datetime.now(timezone.utc).replace(tzinfo=None)

        self.assertLess(abs((utc - now()) - timedelta(hours=3)), timedelta(seconds=2))
