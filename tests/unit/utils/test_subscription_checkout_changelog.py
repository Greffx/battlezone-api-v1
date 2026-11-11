"""
@module: test_subscription_checkout_changelog

The changelog of the checkouts of the plan (changeSet 065): registered in the master after the
achievements (035),
sequential after 064, with a rollback and the columns the payment of a plan is applied from;
and the copy of the checkouts that were open before the deploy (changeSet 066).
"""

import re
from pathlib import Path
from unittest import TestCase

MIGRATIONS = Path(__file__).resolve().parents[3] / "src/infrastructure/db/migrations"
CHANGELOG = MIGRATIONS / "changelogs/036-subscription-checkout.xml"


class TestSubscriptionCheckoutChangelog(TestCase):
    """036-subscription-checkout.xml"""

    def setUp(self):
        self.xml = CHANGELOG.read_text(encoding="utf-8")

    def test_the_master_includes_it_after_the_achievements_and_once(self):
        """034 and 035 come before it; whatever is added after it later does not matter"""
        master = (MIGRATIONS / "db.changelog-master.xml").read_text(encoding="utf-8")

        files = re.findall(r'file="changelogs/([^"]+)"', master)

        self.assertEqual(files.count("036-subscription-checkout.xml"), 1)
        self.assertEqual(
            files[: files.index("036-subscription-checkout.xml") + 1][-3:],
            ["034-customization.xml", "035-achievements.xml", "036-subscription-checkout.xml"],
        )

    def test_it_holds_changesets_065_and_066_and_no_id_repeats(self):
        """Global sequence: 057 to 064 belong to the customization and the achievements"""
        ids = []
        for path in sorted((MIGRATIONS / "changelogs").glob("*.xml")):
            ids += re.findall(r'changeSet id="([^"]+)"', path.read_text(encoding="utf-8"))

        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(
            re.findall(r'changeSet id="([^"]+)"', self.xml),
            ["065-create-subscription-checkout", "066-copy-pending-subscription-checkouts"],
        )
        self.assertGreaterEqual(max(int(change.split("-")[0]) for change in ids), 66)

    def test_the_columns_and_the_constraints_of_the_contract(self):
        """Reference unique, amount in cents, paid_at and payment_id nullable"""
        for fragment in (
            'tableName="subscription_checkout"',
            'references="organizer(id)"',
            'references="plan(id)"',
            '<column name="reference" type="VARCHAR(64)">',
            'unique="true"',
            '<column name="amount_cents" type="INTEGER">',
            '<column name="paid_at" type="TIMESTAMP"/>',
            '<column name="payment_id" type="VARCHAR(64)"/>',
            'indexName="idx_subscription_checkout_organizer"',
        ):
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, self.xml)

    def test_it_has_a_rollback_that_drops_the_table(self):
        """Undoing it leaves the schema as it was"""
        self.assertIn("<rollback>", self.xml)
        self.assertIn('<dropTable tableName="subscription_checkout"/>', self.xml)

    def _copy(self) -> str:
        """The part of the file that is the changeSet 066."""
        return self.xml[self.xml.index('id="066-copy-pending-subscription-checkouts"'):]

    def test_the_065_is_left_as_it_ran(self):
        """It already ran in the sandbox: the copy is a changeSet of its own, after it"""
        before_066 = self.xml[: self.xml.index('<changeSet id="066')]

        self.assertIn('<dropTable tableName="subscription_checkout"/>', before_066)
        self.assertNotIn("INSERT INTO", before_066)

    def test_the_copy_takes_the_pending_subscriptions_that_have_a_reference(self):
        """Reference, organizer, plan, the price of the plan and the creation date of the row"""
        copy = self._copy()

        for fragment in (
            "INSERT INTO subscription_checkout (organizer_id, plan_id, reference, amount_cents, "
            "created_at)",
            "SELECT s.organizer_id, s.plan_id, s.payment_reference, p.price, s.created_at",
            "JOIN plan p ON p.id = s.plan_id",
            "s.status = 'pending'",
            "s.payment_reference IS NOT NULL",
            "ON CONFLICT (reference) DO NOTHING",
        ):
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, copy)

        # paid_at stays NULL: the payment of that checkout is what the deploy waits for.
        self.assertNotIn("paid_at", copy.split("<rollback>")[0])

    def test_the_copy_fits_the_column_of_the_reference(self):
        """payment_reference is VARCHAR(255) and the new column is VARCHAR(64)"""
        self.assertIn("LENGTH(s.payment_reference) &lt;= 64", self._copy())

    def test_the_copy_has_a_rollback_that_removes_only_what_it_copied(self):
        """By the same reference, and never a checkout that was already paid"""
        rollback = self._copy().split("<rollback>")[1]

        self.assertIn("DELETE FROM subscription_checkout", rollback)
        self.assertIn("paid_at IS NULL", rollback)
        self.assertIn(
            "reference IN (SELECT payment_reference FROM subscription "
            "WHERE payment_reference IS NOT NULL)",
            rollback,
        )
