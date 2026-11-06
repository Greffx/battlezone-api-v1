"""
@module: test_achievements_changelog

The changelog of the achievement rules (changeSets 063 and 064): after the customization
tables it points at, sequential, with a rollback each, and the seed of the contract.
"""

import re
from pathlib import Path
from unittest import TestCase

MIGRATIONS = Path(__file__).resolve().parents[3] / "src/infrastructure/db/migrations"
CHANGELOG = MIGRATIONS / "changelogs/035-achievements.xml"

# item slug -> metric, target, game: the table of the contract.
RULES = {
    "title-estreante": ("tournaments_played", 1, None),
    "title-campeao": ("tournaments_won", 1, None),
    "frame-podio": ("podiums", 10, None),
    "border-veterana": ("tournaments_played", 50, None),
    "title-lenda-arena": ("tournaments_won", 10, None),
    "cosmic-frame-mythic": ("distinct_games_won", 3, None),
    "title-imortal": ("tournaments_won", 100, None),
    "border-imortal": ("tournaments_won", 100, None),
    "trilha-emblem": ("game_wins", 5, "pokemon"),
    "rede-emblem": ("game_wins", 5, "digimon"),
    "farao-emblem": ("game_wins", 5, "yugioh"),
    "arcano-emblem": ("game_wins", 5, "magic"),
    "corsarios-emblem": ("game_wins", 5, "one_piece"),
}


class TestAchievementsChangelog(TestCase):
    """035-achievements.xml"""

    def setUp(self):
        self.xml = CHANGELOG.read_text(encoding="utf-8")

    def test_the_master_includes_it_once_after_the_customization(self):
        """034 first, then this one"""
        master = (MIGRATIONS / "db.changelog-master.xml").read_text(encoding="utf-8")

        files = re.findall(r'file="changelogs/([^"]+)"', master)

        self.assertEqual(files.count("035-achievements.xml"), 1)
        self.assertEqual(files[files.index("034-customization.xml") + 1], "035-achievements.xml")

    def test_the_changesets_are_063_and_064_after_the_last_of_the_customization(self):
        """Global sequence; ids never repeat"""
        ids = []
        for path in sorted((MIGRATIONS / "changelogs").glob("*.xml")):
            ids += re.findall(r'changeSet id="([^"]+)"', path.read_text(encoding="utf-8"))

        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(
            re.findall(r'changeSet id="([^"]+)"', self.xml),
            ["063-create-achievement-rule", "064-seed-achievement-rule"],
        )
        self.assertIn("062-seed-customization-item", ids)

    def test_every_changeset_has_a_rollback(self):
        """Table dropped, seed deleted"""
        self.assertEqual(self.xml.count("<changeSet"), self.xml.count("<rollback>"))
        self.assertIn('<dropTable tableName="achievement_rule"/>', self.xml)

    def test_the_metric_and_the_target_are_checked(self):
        """The six metrics and a positive target"""
        for metric in (
            "tournaments_played",
            "tournaments_won",
            "podiums",
            "distinct_games_won",
            "regional_won",
            "game_wins",
        ):
            self.assertIn(f"'{metric}'", self.xml)

        self.assertIn("target &gt; 0", self.xml)

    def test_the_seed_is_the_table_of_the_contract(self):
        """Thirteen rules, each with its metric, target and game; the Dracônica border is sold,
        so no rule is left for regional_won, which stays in the CHECK"""
        rows = re.findall(r"\('([\w-]+)', '(\w+)', (\d+), (NULL|'\w+')\)", self.xml)

        self.assertEqual(len(rows), 13)
        self.assertNotIn("draconic-border-mythic", {slug for slug, *_ in rows})
        self.assertEqual(
            {
                slug: (metric, int(target), None if game == "NULL" else game.strip("'"))
                for slug, metric, target, game in rows
            },
            RULES,
        )
