"""
@module: test_store_credit_reason
"""

import re
from pathlib import Path
from unittest import TestCase

from application.domain.enums.store_credit_reason import (
    CLIENT_REASONS,
    REASONS_REQUIRING_NOTE,
    StoreCreditReason,
)

CHANGELOG = Path("src/infrastructure/db/migrations/changelogs/021-store-credit.xml")

# The width of store_credit_entry.reason, written out here rather than read
# from anywhere: this is the test that fails when a reason outgrows the column,
# and reading the number from the same place the code reads it would make the
# check agree with itself.
REASON_COLUMN_WIDTH = 20


class TestStoreCreditReason(TestCase):
    """The reasons a store credit movement can carry"""

    def test_every_reason_fits_the_column_it_is_stored_in(self):
        """A value longer than the column is refused by Postgres on insert.

        This is not hypothetical: tournament_prize.kind was declared
        VARCHAR(10), `store_credit` did not fit, and the value is stored as
        the abbreviated `credit` to this day. The longest reason here is
        `tournament_cashback` at 19 characters, and a new one that does not
        fit has to widen the column in a changeSet rather than be shortened.
        """
        too_long = {
            reason.value
            for reason in StoreCreditReason
            if len(reason.value) > REASON_COLUMN_WIDTH
        }

        self.assertEqual(too_long, set())

    def test_the_longest_reason_is_the_tournament_cashback(self):
        """Pins what the column was sized for, so a longer value is noticed"""
        longest = max(StoreCreditReason, key=lambda reason: len(reason.value))

        self.assertEqual(longest, StoreCreditReason.TOURNAMENT_CASHBACK)
        self.assertEqual(len(longest.value), 19)

    def test_the_migration_declares_a_column_wide_enough_for_every_reason(self):
        """The guard above is only worth anything if the column really is 20.

        Read out of the changeSet rather than trusted: the two numbers live in
        different files written at different times, and the one that matters
        is the one Postgres is told about.
        """
        declared = re.search(
            r'name="reason" type="VARCHAR\((\d+)\)"',
            CHANGELOG.read_text(encoding="utf-8"),
        )

        self.assertIsNotNone(declared, "the changeSet no longer declares `reason`")
        self.assertEqual(int(declared.group(1)), REASON_COLUMN_WIDTH)
        self.assertGreaterEqual(
            REASON_COLUMN_WIDTH,
            max(len(reason.value) for reason in StoreCreditReason),
        )

    def test_the_values_are_stored_as_they_read(self):
        """The payload and the column carry the same words, unabbreviated"""
        self.assertEqual(
            sorted(reason.value for reason in StoreCreditReason),
            [
                "adjustment",
                "decklist_refund",
                "manual",
                "redemption",
                "tournament_cashback",
                "tournament_prize",
            ],
        )

    def test_the_counter_has_exactly_three_reasons(self):
        """Granting, spending and correcting: nothing else is keyed in.

        Which is also what keeps the two tournament reasons out of it: only
        the close of a tournament writes them, never a request.
        """
        self.assertEqual(
            CLIENT_REASONS,
            {
                StoreCreditReason.MANUAL,
                StoreCreditReason.REDEMPTION,
                StoreCreditReason.ADJUSTMENT,
            },
        )

    def test_the_decklist_refund_is_written_by_the_system_alone(self):
        """The start of a tournament writes it, so the counter cannot"""
        self.assertNotIn(StoreCreditReason.DECKLIST_REFUND, CLIENT_REASONS)
        self.assertLessEqual(
            len(StoreCreditReason.DECKLIST_REFUND.value), REASON_COLUMN_WIDTH
        )

    def test_a_redemption_explains_itself_and_needs_no_note(self):
        """The player walked out with something: that is the explanation"""
        self.assertNotIn(StoreCreditReason.REDEMPTION, REASONS_REQUIRING_NOTE)

    def test_every_reason_that_needs_a_note_is_one_a_client_sends(self):
        """A rule about a note nobody can type would never be met"""
        self.assertTrue(REASONS_REQUIRING_NOTE.issubset(CLIENT_REASONS))
