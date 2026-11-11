"""
@module: test_card_trigram_changelog

The changelog of the card search (BP-74, Emenda 1 and 2: changeSets 067 to 070): the
extension, the trigram indexes, the generated columns of the fold and the indexes on them.
Registered in the master, ids that follow each other without a repeat, a rollback in each,
indexes on the very expression the columns hold, and a deploy that survives a database user
that cannot create the extension or an extension the user cannot see.
"""

import re
from pathlib import Path
from unittest import TestCase

from application.domain.models.card import fold
from infrastructure.db.queries.card_queries import LIST_CARDS_BY_NAME, _folded

MIGRATIONS = Path(__file__).resolve().parents[3] / "src/infrastructure/db/migrations"
FILE = "037-card-trigram-search.xml"
CHANGELOG = MIGRATIONS / "changelogs" / FILE
IDS = [
    "067-card-trigram-extension",
    "068-card-name-trigram-index",
    "069-card-fold-columns",
    "070-card-fold-trigram-index",
]
EXTENSION_CHECK = (
    '<sqlCheck expectedResult="1">SELECT count(*) FROM pg_extension '
    "WHERE extname = 'pg_trgm'</sqlCheck>"
)
VISIBLE_CHECK = (
    '<sqlCheck expectedResult="1">SELECT count(*) FROM pg_opclass '
    "WHERE opcname = 'gin_trgm_ops' AND pg_opclass_is_visible(oid)</sqlCheck>"
)


def _squeeze(text: str) -> str:
    """The text with every run of white space made one space."""
    return re.sub(r"\s+", " ", text).strip()


class TestCardTrigramChangelog(TestCase):
    """037-card-trigram-search.xml"""

    def setUp(self):
        self.xml = CHANGELOG.read_text(encoding="utf-8")

    def _change_set(self, change_set_id: str) -> str:
        """The XML of one changeSet of the file."""
        return self.xml.split(f'id="{change_set_id}"')[1].split("</changeSet>")[0]

    def test_the_master_includes_the_file_once(self):
        """Wherever it is: the position of the file in the master is not this test's business"""
        master = (MIGRATIONS / "db.changelog-master.xml").read_text(encoding="utf-8")

        files = re.findall(r'file="changelogs/([^"]+)"', master)

        self.assertEqual(files.count(FILE), 1)
        self.assertEqual(len(files), len(set(files)))

    def test_the_change_set_ids_of_the_whole_master_are_unique_and_the_four_are_in_the_file(self):
        """No id twice in any file, and 067 to 070 are the changeSets of this one, in order"""
        ids = []
        for path in sorted((MIGRATIONS / "changelogs").glob("*.xml")):
            ids += re.findall(r'changeSet id="([^"]+)"', path.read_text(encoding="utf-8"))

        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(re.findall(r'<changeSet id="([^"]+)"', self.xml), IDS)
        self.assertTrue(set(IDS) <= set(ids))

    def test_each_change_set_has_a_rollback_that_undoes_it(self):
        """The columns, the indexes, the extension: each one's own"""
        self.assertEqual(self.xml.count("<rollback>"), 4)
        self.assertIn("DROP EXTENSION IF EXISTS pg_trgm", self._change_set(IDS[0]))
        self.assertNotIn("CASCADE", self.xml)
        rollback = self._change_set(IDS[1]).split("<rollback>")[1]
        self.assertIn("DROP INDEX IF EXISTS idx_card_name_trgm", rollback)
        self.assertIn("DROP INDEX IF EXISTS idx_card_name_en_trgm", rollback)
        rollback = self._change_set(IDS[2]).split("<rollback>")[1]
        self.assertIn("DROP COLUMN IF EXISTS name_fold", rollback)
        self.assertIn("DROP COLUMN IF EXISTS name_en_fold", rollback)
        self.assertIn("RESET (fillfactor)", rollback)
        rollback = _squeeze(self._change_set(IDS[3]).split("<rollback>")[1])
        self.assertIn("CREATE INDEX IF NOT EXISTS idx_card_name_trgm", rollback)
        self.assertIn("CREATE INDEX IF NOT EXISTS idx_card_name_en_trgm", rollback)
        self.assertIn("DROP INDEX IF EXISTS idx_card_name_fold_trgm", rollback)
        self.assertIn("DROP INDEX IF EXISTS idx_card_name_en_fold_trgm", rollback)

    def test_a_user_who_cannot_create_the_extension_does_not_stop_the_deploy(self):
        """The creation catches its own error and says so in the log"""
        extension = self._change_set(IDS[0])

        self.assertIn("CREATE EXTENSION IF NOT EXISTS pg_trgm", extension)
        self.assertIn("EXCEPTION WHEN OTHERS THEN", extension)
        self.assertIn('splitStatements="false"', extension)
        self.assertNotIn("preConditions", extension)

    def test_the_precondition_of_the_indexes_is_fixed_and_the_same_in_both_change_sets(self):
        """`onFail` and `onError` CONTINUE (skipped, not marked as run: the next deploy tries
        again), the extension exists AND its operator class is visible to the user (an extension
        in a schema outside the search_path passes the first and breaks the CREATE INDEX), and
        each check expects exactly 1 (an expected 0 would run the indexes only where there is no
        extension)"""
        for change_set_id in (IDS[1], IDS[3]):
            with self.subTest(change_set=change_set_id):
                block = self._change_set(change_set_id)
                conditions = block.split("</preConditions>")[0]

                self.assertIn('<preConditions onFail="CONTINUE" onError="CONTINUE">', conditions)
                self.assertEqual(
                    [
                        _squeeze(check)
                        for check in re.findall(r"<sqlCheck.*?</sqlCheck>", conditions, re.S)
                    ],
                    [EXTENSION_CHECK, VISIBLE_CHECK],
                )
                self.assertEqual(conditions.count('expectedResult="1"'), 2)
                self.assertNotIn('expectedResult="0"', block)

        self.assertNotIn("MARK_RAN", self.xml)
        self.assertNotIn("HALT", self.xml)

    def test_the_old_indexes_on_the_expression_are_the_expression_of_the_names(self):
        """068: the planner uses an expression index only for the same expression"""
        indexes = _squeeze(self._change_set(IDS[1]).split("</preConditions>")[1])

        for column, name in (("name", "idx_card_name_trgm"), ("name_en", "idx_card_name_en_trgm")):
            with self.subTest(column=column):
                self.assertIn(
                    _squeeze(
                        f"CREATE INDEX IF NOT EXISTS {name} ON card USING gin "
                        f"(({_folded(column)}) gin_trgm_ops);"
                    ),
                    indexes,
                )

    def test_the_generated_columns_are_the_fold_of_the_names_and_the_table_is_given_room_first(
        self
    ):
        """069: `fillfactor` before the columns (the rewrite of ADD COLUMN already leaves room), the
        columns stored and generated by the very expression of `fold`, and no precondition: the
        search reads them whether or not there is an extension"""
        block = _squeeze(self._change_set(IDS[2]).split("<rollback>")[0])

        self.assertNotIn("preConditions", block)
        self.assertLess(block.index("SET (fillfactor = 70)"), block.index("ADD COLUMN name_fold"))
        for column, source in (("name_fold", "name"), ("name_en_fold", "name_en")):
            with self.subTest(column=column):
                self.assertIn(
                    f"ADD COLUMN {column} text GENERATED ALWAYS AS ({_folded(source)}) STORED",
                    block,
                )

    def test_the_new_indexes_are_on_the_columns_and_come_before_the_old_ones_go(self):
        """070: the search is never without an index"""
        block = _squeeze(self._change_set(IDS[3]).split("<rollback>")[0])

        created = [
            block.index("CREATE INDEX IF NOT EXISTS idx_card_name_fold_trgm"),
            block.index("CREATE INDEX IF NOT EXISTS idx_card_name_en_fold_trgm"),
        ]
        dropped = [
            block.index("DROP INDEX IF EXISTS idx_card_name_trgm"),
            block.index("DROP INDEX IF EXISTS idx_card_name_en_trgm"),
        ]
        self.assertLess(max(created), min(dropped))
        self.assertIn("ON card USING gin (name_fold gin_trgm_ops)", block)
        self.assertIn("ON card USING gin (name_en_fold gin_trgm_ops)", block)

    def test_the_search_reads_the_columns_the_changelog_creates(self):
        """The query and the changelog name the same columns"""
        self.assertIn("name_fold LIKE", LIST_CARDS_BY_NAME)
        self.assertIn("name_en_fold LIKE", LIST_CARDS_BY_NAME)
        # The SQL fold of the term and the Python fold are one rule (see Card.rank).
        self.assertEqual(fold("Relâmpago"), "relampago")
