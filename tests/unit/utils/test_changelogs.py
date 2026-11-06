"""
@module: test_changelogs

The changelog of the card format (changeSet 046): registered in the master,
sequential after 045, with a rollback, and filling the tournaments that exist
with the very formats the code calls the default of each game.
"""

import re
from pathlib import Path
from unittest import TestCase

from application.domain.enums.card_game import CardGame
from application.domain.enums.registration_status import RegistrationStatus
from application.domain.models.deck_rules import default_card_format

MIGRATIONS = Path(__file__).resolve().parents[3] / "src/infrastructure/db/migrations"
CHANGELOG = MIGRATIONS / "changelogs/029-tournament-card-format.xml"


class TestCardFormatChangelog(TestCase):
    """029-tournament-card-format.xml"""

    def setUp(self):
        self.xml = CHANGELOG.read_text(encoding="utf-8")

    def test_the_master_includes_it_after_the_payment_account(self):
        """It runs right after the payment account of the store (028); the card
        catalog (030) comes after it"""
        master = (MIGRATIONS / "db.changelog-master.xml").read_text(encoding="utf-8")

        files = re.findall(r'file="changelogs/([^"]+)"', master)

        start = files.index("028-company-payment-account.xml")
        self.assertEqual(
            files[start:start + 3],
            [
                "028-company-payment-account.xml",
                "029-tournament-card-format.xml",
                "030-card-catalog.xml",
            ],
        )
        self.assertIn("025-card-cache.xml", files)

    def test_it_is_the_one_changeset_046_with_a_rollback(self):
        """Global sequence: 045 (payment of the registration) is the last one before it"""
        self.assertEqual(
            re.findall(r'<changeSet id="([^"]+)"', self.xml), ["046-tournament-card-format"]
        )
        self.assertIn("<rollback>", self.xml)
        self.assertIn('<dropColumn tableName="tournament" columnName="card_format"/>', self.xml)

        card_set = (MIGRATIONS / "changelogs/027-card-set.xml").read_text(encoding="utf-8")
        self.assertIn('id="043-create-card-set"', card_set)

    def test_the_column_is_filled_before_it_turns_not_null(self):
        """add, then update, then NOT NULL, in that order, on VARCHAR(30)"""
        order = [
            self.xml.index('<column name="card_format" type="VARCHAR(30)"'),
            self.xml.index("UPDATE tournament"),
            self.xml.index("<addNotNullConstraint"),
        ]

        self.assertEqual(order, sorted(order))

    def test_each_game_is_filled_with_its_default_format(self):
        """The CASE of the update says what default_card_format says"""
        filled = dict(re.findall(r"WHEN '(\w+)' THEN '(\w+)'", self.xml))

        # Digimon came after this migration: no tournament of it existed to fill.
        self.assertEqual(
            filled,
            {
                game.value: default_card_format(game).value
                for game in CardGame
                if game != CardGame.DIGIMON
            },
        )


class TestLorcanaDashTermsChangelog(TestCase):
    """changeSet 047, in the file of the card cache"""

    def setUp(self):
        text = (MIGRATIONS / "changelogs/025-card-cache.xml").read_text(encoding="utf-8")
        self.xml = text[text.index('<changeSet id="047-lorcana-dash-terms"') :]

    def test_it_comes_after_046_in_the_global_sequence(self):
        """The ids of the cache file are 038 to 041, then 047; 046 is the card format"""
        text = (MIGRATIONS / "changelogs/025-card-cache.xml").read_text(encoding="utf-8")

        ids = re.findall(r'<changeSet id="(\d+)-', text)

        self.assertEqual(ids, ["038", "039", "040", "041", "047"])

    def test_it_deletes_only_the_lorcana_terms_with_a_dash(self):
        """card_search of game lorcana whose term has " - ": nothing else is touched"""
        self.assertIn('<delete tableName="card_search">', self.xml)
        self.assertIn("game = 'lorcana' AND term LIKE '% - %'", self.xml)
        self.assertEqual(self.xml.count("<delete "), 1)
        self.assertNotIn('tableName="card"', self.xml)

    def test_its_rollback_is_empty_because_it_only_forgets_cache(self):
        """A cache term asked again comes back by itself: nothing to restore"""
        self.assertIn("<rollback/>", self.xml)


class TestStaleSentDecklistsChangelog(TestCase):
    """changeSet 048, in the file of the decklist"""

    def setUp(self):
        self.text = (MIGRATIONS / "changelogs/023-decklist.xml").read_text(encoding="utf-8")
        self.xml = self.text[self.text.index('<changeSet id="048-delete-stale-sent-decklists"') :]

    def _statuses(self) -> set[str]:
        """The statuses the changeSet deletes the sent lists of."""
        listed = re.search(r"status IN \(([^)]*)\)", self.xml)[1]

        return {part.strip(" '") for part in listed.split(",")}

    def test_it_follows_047_in_the_global_sequence(self):
        """036 creates the table, 048 is the next free number after the cache cleaning"""
        self.assertEqual(re.findall(r'<changeSet id="(\d+)-', self.text), ["036", "048"])

    def test_it_deletes_only_sent_lists_of_the_registrations_that_owe_or_wait(self):
        """A send date filled, and a registration in one of the four statuses of the
        real enum; nothing else"""
        self.assertIn('<delete tableName="decklist">', self.xml)
        self.assertIn("submitted_at IS NOT NULL", self.xml)
        self.assertEqual(
            sorted(self._statuses()),
            ["awaiting_payment", "held", "requires_decklist", "waitlisted"],
        )
        self.assertEqual(self.xml.count("<delete "), 1)

    def test_the_statuses_are_real_and_leave_out_the_ones_that_may_hold_a_send(self):
        """They exist in RegistrationStatus; confirmed, checked_in and cancelled, where a
        sent list is legitimate, are not among them"""
        statuses = self._statuses()

        self.assertLessEqual(statuses, {status.value for status in RegistrationStatus})
        self.assertFalse(statuses & {"confirmed", "checked_in", "cancelled"})

    def test_the_where_is_exactly_this_one(self):
        """The text of the condition, whitespace aside: the subquery picks the id of
        the registration, the list is matched by registration_id, and a send date is
        required. The changeSet is the author's own and fails loudly (no failOnError)"""
        where = re.search(r"<where>(.*?)</where>", self.xml, re.S)[1]

        self.assertEqual(
            " ".join(where.split()),
            "submitted_at IS NOT NULL AND registration_id IN ( SELECT id FROM registration "
            "WHERE status IN ('requires_decklist', 'awaiting_payment', 'held', 'waitlisted') )",
        )
        header = self.xml[: self.xml.index(">") + 1]
        self.assertEqual(
            header, '<changeSet id="048-delete-stale-sent-decklists" author="matheus">'
        )

    def test_its_rollback_is_empty_because_the_data_is_gone(self):
        """The player fills the list in again: nothing to restore"""
        self.assertIn("<rollback/>", self.xml)
