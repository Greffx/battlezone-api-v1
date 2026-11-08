"""
@module: test_card_trigram_changelog

The changelog of the trigram index of the card search (BP-74, Emenda 1: changeSets 067 and
068): registered last in the master, sequential after 066, with a rollback in each, an index
on the very expression of the search, and a deploy that survives a database user that cannot
create the extension.
"""

import re
from pathlib import Path
from unittest import TestCase

from infrastructure.db.queries.card_queries import LIST_CARDS_BY_NAME, _folded

MIGRATIONS = Path(__file__).resolve().parents[3] / "src/infrastructure/db/migrations"
CHANGELOG = MIGRATIONS / "changelogs/037-card-trigram-search.xml"


def _squeeze(text: str) -> str:
    """The text with every run of white space made one space."""
    return re.sub(r"\s+", " ", text).strip()


class TestCardTrigramChangelog(TestCase):
    """037-card-trigram-search.xml"""

    def setUp(self):
        self.xml = CHANGELOG.read_text(encoding="utf-8")

    def test_the_master_includes_it_last(self):
        """After the checkout of the subscription (036)"""
        master = (MIGRATIONS / "db.changelog-master.xml").read_text(encoding="utf-8")

        files = re.findall(r'file="changelogs/([^"]+)"', master)

        self.assertEqual(
            files[-2:], ["036-subscription-checkout.xml", "037-card-trigram-search.xml"]
        )
        self.assertEqual(files.count("037-card-trigram-search.xml"), 1)

    def test_the_change_sets_follow_the_last_id_without_gaps_or_repeats(self):
        """067 and 068, after the 066 that was the last, and no id appears twice"""
        ids = []
        for path in sorted((MIGRATIONS / "changelogs").glob("*.xml")):
            ids += re.findall(r'changeSet id="([^"]+)"', path.read_text(encoding="utf-8"))
        numbers = sorted(int(change.split("-")[0]) for change in ids)

        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(
            re.findall(r'<changeSet id="([^"]+)"', self.xml),
            ["067-card-trigram-extension", "068-card-name-trigram-index"],
        )
        self.assertEqual(numbers[-3:], [66, 67, 68])

    def test_each_change_set_has_a_rollback(self):
        """The indexes go, then the extension (the order of a rollback is the reverse)"""
        self.assertEqual(self.xml.count("<rollback>"), 2)
        self.assertIn("DROP INDEX IF EXISTS idx_card_name_trgm", self.xml)
        self.assertIn("DROP INDEX IF EXISTS idx_card_name_en_trgm", self.xml)
        self.assertIn("DROP EXTENSION IF EXISTS pg_trgm", self.xml)

    def test_a_user_who_cannot_create_the_extension_does_not_stop_the_deploy(self):
        """The creation catches its own error, and the indexes are skipped, without being
        marked as run, where the extension does not exist"""
        extension = self.xml.split('id="067')[1].split("</changeSet>")[0]
        indexes = self.xml.split('id="068')[1].split("</changeSet>")[0]

        self.assertIn("CREATE EXTENSION IF NOT EXISTS pg_trgm", extension)
        self.assertIn("EXCEPTION WHEN OTHERS THEN", extension)
        self.assertIn('splitStatements="false"', extension)
        self.assertIn('onFail="CONTINUE"', indexes)
        self.assertIn('onError="CONTINUE"', indexes)
        self.assertIn("pg_extension WHERE extname = 'pg_trgm'", indexes)
        self.assertNotIn("MARK_RAN", self.xml)

    def test_the_indexes_are_on_the_very_expression_of_the_search(self):
        """The planner uses an expression index only for the same expression: the query is
        not changed, so what the index holds is what LIST_CARDS_BY_NAME compares"""
        indexes = _squeeze(self.xml.split('id="068')[1])

        for column, name in (("name", "idx_card_name_trgm"), ("name_en", "idx_card_name_en_trgm")):
            with self.subTest(column=column):
                expected = _squeeze(
                    f"CREATE INDEX IF NOT EXISTS {name} ON card USING gin "
                    f"(({_folded(column)}) gin_trgm_ops);"
                )
                self.assertIn(expected, indexes)
                self.assertIn(_squeeze(_folded(column)), _squeeze(LIST_CARDS_BY_NAME))
