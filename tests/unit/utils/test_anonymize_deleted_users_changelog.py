"""
@module: test_anonymize_deleted_users_changelog

The changelog that anonymizes the accounts deleted before the delete anonymized (BP-78,
changeSet 072): registered in the master, the one changeSet of its file, the player first and
the account last, only the rows of a deleted account, the very wipe the delete runs, and a
rollback that is empty because the personal data is gone.
"""

import re
from pathlib import Path
from unittest import TestCase
from xml.etree import ElementTree

from infrastructure.db.queries.player_queries import ANONYMIZE_PLAYER_OF_USER
from infrastructure.db.queries.user_queries import ANONYMIZE_USER

MIGRATIONS = Path(__file__).resolve().parents[3] / "src/infrastructure/db/migrations"
FILE = "039-anonymize-deleted-users.xml"
CHANGELOG = MIGRATIONS / "changelogs" / FILE
CHANGE_SET_ID = "072-anonymize-deleted-users"
CUSTOMIZATION_CHANGE_SET_ID = "073-anonymize-deleted-customization"
NAMESPACE = "{http://www.liquibase.org/xml/ns/dbchangelog}"
DELETED_ACCOUNTS = "(SELECT id FROM users WHERE deleted_at IS NOT NULL)"


def _squeeze(text: str) -> str:
    """The text with every run of white space made one space."""
    return re.sub(r"\s+", " ", text).strip()


def _set_clause(statement: str) -> str:
    """What follows SET, up to WHERE, with the white space squeezed."""
    return _squeeze(statement).split(" SET ")[1].split(" WHERE ")[0]


class TestAnonymizeDeletedUsersChangelog(TestCase):
    """039-anonymize-deleted-users.xml"""

    def setUp(self):
        self.root = ElementTree.parse(CHANGELOG).getroot()
        self.change_set = self.root.find(f"{NAMESPACE}changeSet")
        self.statements = [
            _squeeze(sql.text) for sql in self.change_set.findall(f"{NAMESPACE}sql")
        ]

    def test_the_master_includes_the_file_once_after_the_payment_account_reconnect(self):
        """It comes right after 038 (payment account reconnect), and nothing includes it twice"""
        master = (MIGRATIONS / "db.changelog-master.xml").read_text(encoding="utf-8")

        files = re.findall(r'file="changelogs/([^"]+)"', master)

        self.assertEqual(files.count(FILE), 1)
        position = files.index(FILE)
        self.assertEqual(
            files[position - 1:position + 1], ["038-payment-account-reconnect.xml", FILE]
        )

    def test_it_is_one_changeset_with_an_id_no_other_changelog_uses(self):
        """One changeSet in the file, and its global sequence number is nobody else's"""
        ids = [item.get("id") for item in self.root.findall(f"{NAMESPACE}changeSet")]
        self.assertEqual(ids, [CHANGE_SET_ID, CUSTOMIZATION_CHANGE_SET_ID])
        self.assertEqual(self.change_set.get("id"), CHANGE_SET_ID)
        self.assertTrue(self.change_set.get("author"))

        owners = [
            changelog.name
            for changelog in (MIGRATIONS / "changelogs").glob("*.xml")
            if f'id="{CHANGE_SET_ID}"' in changelog.read_text(encoding="utf-8")
        ]

        self.assertEqual(owners, [FILE])

    def test_the_bio_and_the_photo_of_the_deleted_accounts_are_wiped_by_a_second_changeset(self):
        """072 was already applied, so the profile text is a changeSet of its own (073), reaching
        the player through the deleted accounts only"""
        second = self.root.findall(f"{NAMESPACE}changeSet")[1]
        statement = _squeeze(second.find(f"{NAMESPACE}sql").text)

        self.assertEqual(second.get("id"), CUSTOMIZATION_CHANGE_SET_ID)
        self.assertTrue(second.get("author"))
        self.assertEqual(_set_clause(statement), "bio = NULL, avatar_ext = NULL")
        self.assertIn(f"WHERE user_id IN {DELETED_ACCOUNTS}", statement)
        self.assertIsNotNone(second.find(f"{NAMESPACE}rollback"))

    def test_the_player_goes_first_then_the_logins_then_the_account(self):
        """The player is found through users.deleted_at and the logins through user_id, so
        the account, which is the row that says who is deleted, is rewritten last"""
        self.assertEqual(len(self.statements), 3)
        self.assertTrue(self.statements[0].startswith("UPDATE player SET"))
        self.assertTrue(self.statements[1].startswith("DELETE FROM user_identity WHERE"))
        self.assertTrue(self.statements[2].startswith("UPDATE users SET"))

    def test_only_the_rows_of_a_deleted_account_are_touched(self):
        """No statement runs without the filter: a live account must come out untouched"""
        player, identity, account = self.statements

        self.assertTrue(player.endswith(f"WHERE user_id IN {DELETED_ACCOUNTS};"))
        self.assertTrue(identity.endswith(f"WHERE user_id IN {DELETED_ACCOUNTS};"))
        self.assertTrue(account.endswith("WHERE deleted_at IS NOT NULL;"))

    def test_it_wipes_what_the_delete_wipes(self):
        """The same values as ANONYMIZE_PLAYER_OF_USER and ANONYMIZE_USER, so the accounts
        deleted before and after look the same to anyone reading the table"""
        player, _, account = self.statements

        self.assertEqual(_set_clause(player), _set_clause(ANONYMIZE_PLAYER_OF_USER))
        self.assertEqual(_set_clause(account), _set_clause(ANONYMIZE_USER))

    def test_the_email_stays_a_value_of_its_own_per_account(self):
        """users.email is NOT NULL and UNIQUE: one value per id, never NULL, never shared"""
        account = self.statements[2]

        self.assertIn("email = 'deleted-' || id || '@anonymized.invalid'", account)
        self.assertNotIn("email = NULL", account)

    def test_its_rollback_is_empty_because_the_personal_data_is_gone(self):
        """There is nothing to put back: the rollback is declared, and it does nothing"""
        rollbacks = self.change_set.findall(f"{NAMESPACE}rollback")

        self.assertEqual(len(rollbacks), 1)
        self.assertEqual(list(rollbacks[0]), [])
        self.assertEqual((rollbacks[0].text or "").strip(), "")
