"""
@module: test_social_login_changelog

The changelog of the social sign-in (changeSets 053 and 054): registered last in
the master, sequential after 052, with a rollback in each and the constraints
the contract asks for.
"""

import re
from pathlib import Path
from unittest import TestCase

MIGRATIONS = Path(__file__).resolve().parents[3] / "src/infrastructure/db/migrations"
CHANGELOG = MIGRATIONS / "changelogs/031-social-login.xml"


class TestSocialLoginChangelog(TestCase):
    """The file that creates user_identity and social_login_code"""

    def setUp(self):
        self.xml = CHANGELOG.read_text(encoding="utf-8")

    def test_the_master_includes_it_last(self):
        """Included after every other file, until the rules of the waitlist (032) and the
        payment state (033)"""
        master = (MIGRATIONS / "db.changelog-master.xml").read_text(encoding="utf-8")

        files = re.findall(r'file="changelogs/([^"]+)"', master)

        self.assertEqual(
            files[: files.index("034-customization.xml") + 1][-4:],
            [
                "031-social-login.xml",
                "032-waitlist-rules.xml",
                "033-payment-state.xml",
                "034-customization.xml",
            ],
        )
        self.assertEqual(files.count("031-social-login.xml"), 1)

    def test_the_change_sets_follow_the_last_id_without_gaps_or_repeats(self):
        """053 and 054, after the 052 that was the last, and no id appears twice"""
        ids = []
        for path in sorted((MIGRATIONS / "changelogs").glob("*.xml")):
            ids += re.findall(r'changeSet id="([^"]+)"', path.read_text(encoding="utf-8"))
        numbers = sorted(int(change.split("-")[0]) for change in ids)

        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(numbers[numbers.index(52):numbers.index(52) + 3], [52, 53, 54])
        self.assertEqual(
            re.findall(r'changeSet id="([^"]+)"', self.xml),
            ["053-create-user-identity", "054-create-social-login-code"],
        )

    def test_every_change_set_has_a_rollback(self):
        """A rollback block for each of the two"""
        self.assertEqual(self.xml.count("<changeSet "), 2)
        self.assertEqual(self.xml.count("<rollback>"), 2)
        self.assertIn('<dropTable tableName="user_identity"/>', self.xml)
        self.assertIn('<dropTable tableName="social_login_code"/>', self.xml)

    def test_the_identity_is_unique_per_provider_account_and_per_user_and_provider(self):
        """(provider, subject) and (user_id, provider)"""
        self.assertIn('columnNames="provider, subject"', self.xml)
        self.assertIn('columnNames="user_id, provider"', self.xml)
        self.assertIn('references="users(id)"', self.xml)

    def test_the_code_table_keeps_a_hash_and_a_nullable_used_at(self):
        """code_hash is the key, used_at starts empty, expires_at is required"""
        table = self.xml[self.xml.index("054-create-social-login-code"):]

        self.assertIn('name="code_hash" type="VARCHAR(64)"', table)
        self.assertIn('<constraints primaryKey="true" nullable="false"/>', table)
        self.assertIn('<column name="used_at" type="TIMESTAMP"/>', table)
        self.assertRegex(
            table, r'name="expires_at" type="TIMESTAMP">\s*<constraints nullable="false"'
        )

    def test_no_column_of_users_changes(self):
        """The accounts table is not touched"""
        self.assertNotIn('tableName="users"', self.xml.replace('references="users(id)"', ""))
