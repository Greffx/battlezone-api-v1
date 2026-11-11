"""
@module: test_waitlist_rules_changelog

The changelog of the rules accepted when entering the waitlist (changeSet 055):
registered last in the master, sequential after 054, nullable, with a rollback.
"""

import re
from pathlib import Path
from unittest import TestCase

MIGRATIONS = Path(__file__).resolve().parents[3] / "src/infrastructure/db/migrations"
CHANGELOG = MIGRATIONS / "changelogs/032-waitlist-rules.xml"


class TestWaitlistRulesChangelog(TestCase):
    """032-waitlist-rules.xml"""

    def setUp(self):
        self.xml = CHANGELOG.read_text(encoding="utf-8")

    def test_the_master_includes_it_last_and_once(self):
        """After the social login, followed by the payment state (033) and the customization
        (034)"""
        master = (MIGRATIONS / "db.changelog-master.xml").read_text(encoding="utf-8")

        files = re.findall(r'file="changelogs/([^"]+)"', master)

        self.assertEqual(
            files[: files.index("034-customization.xml") + 1][-3:],
            ["032-waitlist-rules.xml", "033-payment-state.xml", "034-customization.xml"],
        )
        self.assertEqual(files.count("032-waitlist-rules.xml"), 1)

    def test_it_is_the_one_changeset_055_after_054_with_a_rollback(self):
        """Global sequence: 054 was the last id; ids never repeat"""
        ids = []
        for path in sorted((MIGRATIONS / "changelogs").glob("*.xml")):
            ids += re.findall(r'changeSet id="([^"]+)"', path.read_text(encoding="utf-8"))

        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(
            re.findall(r'changeSet id="([^"]+)"', self.xml), ["055-registration-waitlist-rules"]
        )
        self.assertIn("054-create-social-login-code", ids)
        self.assertGreaterEqual(max(int(change.split("-")[0]) for change in ids), 56)
        self.assertIn("<rollback>", self.xml)
        self.assertIn(
            '<dropColumn tableName="registration" columnName="waitlist_rules_accepted_at"/>',
            self.xml,
        )

    def test_the_column_is_a_nullable_timestamp(self):
        """NULL for whoever took a seat directly and for every older registration"""
        self.assertIn('<column name="waitlist_rules_accepted_at" type="TIMESTAMP"/>', self.xml)
        self.assertNotIn("nullable=\"false\"", self.xml)
