"""
@module: test_payment_state_changelog

The changelog of the last state of the payment (changeSet 056): registered last in the master,
sequential after 055, every column nullable, with a rollback that drops each one.
"""

import re
from pathlib import Path
from unittest import TestCase

MIGRATIONS = Path(__file__).resolve().parents[3] / "src/infrastructure/db/migrations"
CHANGELOG = MIGRATIONS / "changelogs/033-payment-state.xml"
COLUMNS = (
    "last_payment_status",
    "last_payment_id",
    "last_payment_at",
    "last_payment_expires_at",
    "refund_reason",
)


class TestPaymentStateChangelog(TestCase):
    """033-payment-state.xml"""

    def setUp(self):
        self.xml = CHANGELOG.read_text(encoding="utf-8")

    def test_the_master_includes_it_last_and_once(self):
        """After the rules of the waitlist, until the customization (034)"""
        master = (MIGRATIONS / "db.changelog-master.xml").read_text(encoding="utf-8")

        files = re.findall(r'file="changelogs/([^"]+)"', master)

        self.assertEqual(
            files[: files.index("034-customization.xml") + 1][-2:],
            ["033-payment-state.xml", "034-customization.xml"],
        )
        self.assertEqual(files.count("033-payment-state.xml"), 1)

    def test_it_is_the_one_changeset_056_after_055(self):
        """Global sequence: 055 was the last id; ids never repeat"""
        ids = []
        for path in sorted((MIGRATIONS / "changelogs").glob("*.xml")):
            ids += re.findall(r'changeSet id="([^"]+)"', path.read_text(encoding="utf-8"))

        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(
            re.findall(r'changeSet id="([^"]+)"', self.xml), ["056-registration-payment-state"]
        )
        self.assertIn("055-registration-waitlist-rules", ids)
        self.assertGreaterEqual(max(int(change.split("-")[0]) for change in ids), 56)

    def test_every_column_is_nullable_and_the_rollback_drops_each_one(self):
        """NULL until a webhook says something; the rollback undoes all of them"""
        self.assertNotIn('nullable="false"', self.xml)
        self.assertIn("<rollback>", self.xml)

        for column in COLUMNS:
            with self.subTest(column=column):
                self.assertIn(f'<column name="{column}"', self.xml)
                self.assertIn(
                    f'<dropColumn tableName="registration" columnName="{column}"/>', self.xml
                )
