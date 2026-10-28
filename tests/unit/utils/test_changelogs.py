"""
@module: test_changelogs

The changelog of the card format (changeSet 044): registered in the master,
sequential after 043, with a rollback, and filling the tournaments that exist
with the very formats the code calls the default of each game.
"""

import re
from pathlib import Path
from unittest import TestCase

from application.domain.enums.card_game import CardGame
from application.domain.models.deck_rules import default_card_format

MIGRATIONS = Path(__file__).resolve().parents[3] / "src/infrastructure/db/migrations"
CHANGELOG = MIGRATIONS / "changelogs/028-tournament-card-format.xml"


class TestCardFormatChangelog(TestCase):
    """028-tournament-card-format.xml"""

    def setUp(self):
        self.xml = CHANGELOG.read_text(encoding="utf-8")

    def test_the_master_includes_it_after_the_card_set(self):
        """It runs last, after 027"""
        master = (MIGRATIONS / "db.changelog-master.xml").read_text(encoding="utf-8")

        files = re.findall(r'file="changelogs/([^"]+)"', master)

        self.assertEqual(files[-2:], ["027-card-set.xml", "028-tournament-card-format.xml"])

    def test_it_is_the_one_changeset_044_with_a_rollback(self):
        """Global sequence: 043 is the last one before it"""
        self.assertEqual(re.findall(r'<changeSet id="([^"]+)"', self.xml), ["044-tournament-card-format"])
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

        self.assertEqual(
            filled, {game.value: default_card_format(game).value for game in CardGame}
        )
