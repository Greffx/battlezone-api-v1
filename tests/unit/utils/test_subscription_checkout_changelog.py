"""
@module: test_subscription_checkout_changelog

The changelog of the checkouts of the plan (changeSet 065): registered last in the master,
sequential after 064, with a rollback and the columns the payment of a plan is applied from.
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

    def test_the_master_includes_it_last_and_once(self):
        """It depends only on the main: 034 and 035 are the open pull requests"""
        master = (MIGRATIONS / "db.changelog-master.xml").read_text(encoding="utf-8")

        files = re.findall(r'file="changelogs/([^"]+)"', master)

        self.assertEqual(files[-1], "036-subscription-checkout.xml")
        self.assertEqual(files.count("036-subscription-checkout.xml"), 1)

    def test_it_is_the_one_changeset_065_and_no_id_repeats(self):
        """Global sequence: 064 was reserved by the open pull requests"""
        ids = []
        for path in sorted((MIGRATIONS / "changelogs").glob("*.xml")):
            ids += re.findall(r'changeSet id="([^"]+)"', path.read_text(encoding="utf-8"))

        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(
            re.findall(r'changeSet id="([^"]+)"', self.xml), ["065-create-subscription-checkout"]
        )
        self.assertEqual(max(int(change.split("-")[0]) for change in ids), 65)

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
