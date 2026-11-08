"""
@module e2e.test_card_trigram_e2e

End-to-end of BP-74, Emendas 1 and 2, against the real database: the generated columns of the fold
(changeSet 069) and the trigram indexes on them (070) are used by the very query of the search and
of the import, and the search answers the same as the query with the expression, that the indexes
of 068 served, for Magic, Pokémon and Yu-Gi-Oh!, in English and in Portuguese.

A table of a few rows never makes the planner choose an index, so the test writes cards of its own
(every name starts with `bp74zz`, deleted by that literal prefix, listed before it goes) and takes
the plan from there.

The test skips, with its reason, where there is no `pg_trgm` the user can use: what a deploy whose
user could not create the extension leaves. Where the extension is there and an index or a column
is not, it fails: it is the migration that did not run.
"""

import time
import unittest
from unittest import TestCase

from application.domain.enums.card_game import CardGame
from infrastructure.db.queries.card_queries import (
    LIST_CARDS_BY_NAME,
    LIST_CARDS_NAMED,
    _folded,
)
from infrastructure.repositories.cards_repository import CardsRepository
from utils.sql_db_utils import DbUtils

from tests.e2e.e2e_support import table_exists

INDEXES = ("idx_card_name_fold_trgm", "idx_card_name_en_fold_trgm")
ROWS = 20_000
# (game, lang) of the rows the test writes, each with a family of names of its own.
FAMILIES = (
    (CardGame.MAGIC, "en"),
    (CardGame.POKEMON, "en"),
    (CardGame.POKEMON, "pt"),
    (CardGame.YUGIOH, "en"),
    (CardGame.YUGIOH, "pt"),
)

# The query of the search as it was before the columns (changeSets 066 to 068): the fold computed
# from the names, for every row the search reads.
OLD_QUERY = f"""
    SELECT id, game, api_id, name, image_url, type, set_name, lang, name_en, fetched_at,
        released_on, regulation_mark
    FROM card
    WHERE game = %(game)s
      AND lang = %(lang)s
      AND (
          {_folded("name")} LIKE '%%' || {_folded("%(term)s")} || '%%' ESCAPE '\\'
          OR {_folded("name_en")} LIKE '%%' || {_folded("%(term)s")} || '%%' ESCAPE '\\'
      )
    ORDER BY
        CASE
            WHEN {_folded("name")} LIKE {_folded("%(term)s")} || '%%' ESCAPE '\\'
              OR {_folded("name_en")} LIKE {_folded("%(term)s")} || '%%' ESCAPE '\\'
            THEN 0
            ELSE 1
        END,
        {_folded("COALESCE(name_en, name)")} COLLATE "C",
        api_id COLLATE "C"
    LIMIT %(limit)s
"""


def _run(sql: str, params: dict = None, *, fetch: bool = False):
    """One statement on a connection of its own, committed."""
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(sql, params or {})
            rows = cur.fetchall() if fetch else None
        connection.commit()

        return rows
    finally:
        connection.close()


def _extension_usable() -> bool:
    """Whether pg_trgm is installed and its operator class is visible to this user."""
    if not table_exists("card"):
        return False

    rows = _run(
        "SELECT (SELECT count(*) FROM pg_extension WHERE extname = 'pg_trgm') AS extension, "
        "(SELECT count(*) FROM pg_opclass WHERE opcname = 'gin_trgm_ops' "
        "AND pg_opclass_is_visible(oid)) AS visible",
        fetch=True,
    )

    return rows[0]["extension"] == 1 and rows[0]["visible"] == 1


EXTENSION = _extension_usable()


def _purge() -> None:
    """Delete what the test wrote, by the literal prefix of the name, listing it first."""
    rows = _run(
        "SELECT game, lang, count(*) AS total FROM card WHERE left(name, 6) = 'bp74zz' "
        "GROUP BY 1, 2 ORDER BY 1, 2",
        fetch=True,
    )
    print("bp74 trigram cleanup, card:", [tuple(row.values()) for row in rows])
    _run("DELETE FROM card WHERE left(name, 6) = 'bp74zz'")


@unittest.skipUnless(
    EXTENSION,
    "no pg_trgm usable by this user (the deploy skips the indexes; the search still works)",
)
class TestCardTrigramIndexE2E(TestCase):
    """LIST_CARDS_BY_NAME and LIST_CARDS_NAMED on a card table big enough to want an index"""

    @classmethod
    def setUpClass(cls):
        # With the extension there, the migration must have run: this is a failure, not a skip.
        found = {
            row["indexname"]
            for row in _run(
                "SELECT indexname FROM pg_indexes WHERE indexname = ANY(%(n)s)",
                {"n": list(INDEXES)},
                fetch=True,
            )
        }
        columns = {
            row["column_name"]
            for row in _run(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'card' "
                "AND column_name IN ('name_fold', 'name_en_fold')",
                fetch=True,
            )
        }
        if found != set(INDEXES) or columns != {"name_fold", "name_en_fold"}:
            raise AssertionError(
                f"pg_trgm is installed but the migration did not run: indexes {sorted(found)}, "
                f"columns {sorted(columns)}"
            )

        _purge()

        for game, lang in FAMILIES:
            _run(
                "INSERT INTO card (game, api_id, name, image_url, type, set_name, lang, name_en, "
                "fetched_at) SELECT %(game)s, 'bp74-' || %(lang)s || i, 'bp74zz ' || "
                "CASE WHEN i %% 50 = 0 THEN 'Dragão ' ELSE 'Card ' END || "
                "md5(i::text || %(lang)s), '', 'T', 'S', %(lang)s, CASE WHEN i %% 50 = 0 "
                "THEN 'bp74zz Dragon ' || md5((-i)::text) END, now() "
                "FROM generate_series(1, %(rows)s) AS i",
                {"game": game.value, "lang": lang, "rows": ROWS},
            )
        for api_id, name in (
            ("bp74-a1", "bp74zz Relâmpago Azul"),
            ("bp74-a2", "bp74zz RELAMPAGO verde"),
            ("bp74-a3", "bp74zz 100% Power_Up"),
            ("bp74-a4", "bp74zz Back\\slash"),
            ("bp74-a5", "bp74zz Ração de Dragão"),
            ("bp74-a6", "bp74zz The"),
        ):
            for game, lang in FAMILIES:
                _run(
                    "INSERT INTO card (game, api_id, name, image_url, type, set_name, lang, "
                    "fetched_at) VALUES (%(game)s, %(id)s || %(lang)s, %(name)s, '', 'T', 'S', "
                    "%(lang)s, now())",
                    {"game": game.value, "id": api_id, "name": name, "lang": lang},
                )
        # What the planner reads, with the autovacuum not there to do it: the statistics, and the
        # pending list of the GIN indexes (their cost counts it, and the rows other tests wrote and
        # deleted just before can fill it up and turn the plan to the other index).
        for index in INDEXES:
            _run("SELECT gin_clean_pending_list(%(index)s::regclass)", {"index": index})

        _run("ANALYZE card")

    @classmethod
    def tearDownClass(cls):
        _purge()

    @staticmethod
    def _plan(query: str, params: dict, *, indexes_only: bool = False) -> str:
        """EXPLAIN of a query, as the repository sends it.

        With `indexes_only` the planner is forbidden the sequential scan: the test is then whether
        the query CAN use the indexes (its expression is the one they hold), which does not depend
        on how big the table of the moment is. What the planner picks by itself on a real catalog
        is in the measurements of the PR.
        """
        connection = DbUtils.connect()

        try:
            with connection.cursor() as cur:
                if indexes_only:
                    cur.execute("SET enable_seqscan = off")

                cur.execute("EXPLAIN " + query, params)

                return "\n".join(list(row.values())[0] for row in cur.fetchall())
        finally:
            connection.close()

    @staticmethod
    def _old(game: CardGame, lang: str, term: str) -> list:
        """The ids the search answered before the columns (the expression, with the planner
        forbidden to use an index: the search as it was, read row by row)."""
        connection = DbUtils.connect()

        try:
            with connection.cursor() as cur:
                cur.execute("SET enable_bitmapscan = off")
                cur.execute("SET enable_indexscan = off")
                cur.execute(
                    OLD_QUERY, {"game": game.value, "lang": lang, "term": term, "limit": 100000}
                )

                return [row["api_id"] for row in cur.fetchall()]
        finally:
            connection.close()

    def _new(self, game: CardGame, lang: str, term: str) -> list:
        """The ids list_by_name answers now, with the indexes."""
        connection = DbUtils.connect()

        try:
            cards = CardsRepository(connection).list_by_name(game, term, lang, limit=100000)

            return [card.api_id for card in cards]
        finally:
            connection.close()

    def test_the_search_uses_both_indexes_and_no_sequential_scan(self):
        """A term of three letters or more, for every game and language: the plan has the
        trigram indexes on the columns and reads no card sequentially, "dra" included"""
        for game, lang in FAMILIES:
            for term in ("dra", "dragao", "relampago", "ração"):
                with self.subTest(game=game, lang=lang, term=term):
                    params = {"game": game.value, "lang": lang, "term": term, "limit": 60}
                    plan = self._plan(LIST_CARDS_BY_NAME, params, indexes_only=True)

                    self.assertNotIn("Seq Scan on card", plan, plan)
                    # A match in either name is found by the two indexes joined (BitmapOr); the
                    # planner may drop one that it judges useless for a term, never both.
                    self.assertRegex(plan, "idx_card_name(_en)?_fold_trgm")

    def test_the_answer_is_the_same_as_the_query_with_the_expression(self):
        """Match, order and rows, against the old query written in this file, for Magic,
        Pokémon and Yu-Gi-Oh!, in English and in Portuguese: three letters, accents, capitals,
        wildcards, a backslash, short terms and a term nothing has"""
        terms = [
            "dra", "dragão", "dragao", "DRAGÃO", "relâmpago", "relampago", "RELÂMPAGO",
            "100%", "_up", "power_up", "\\", "back\\s", "ração", "racao", "bp74zz dragon",
            "bp74zz dragão 1", "zz", "z", "bp", "the", "nothing at all like it",
        ]

        for game, lang in FAMILIES:
            for term in terms:
                with self.subTest(game=game, lang=lang, term=term):
                    # The repository escapes the wildcards of the term; the old query is given
                    # the same escaped term.
                    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                    self.assertEqual(
                        self._new(game, lang, term.strip().lower()),
                        self._old(game, lang, escaped.strip().lower()),
                    )

        self.assertEqual(
            [i for i in self._new(CardGame.MAGIC, "en", "relampago") if i.startswith("bp74-a")],
            ["bp74-a1en", "bp74-a2en"],
        )

    def test_the_import_reads_the_prints_of_a_name_by_the_index_in_a_few_milliseconds(self):
        """list_named for "the" in Yu-Gi-Oh!: the LIKE finds the rows by the index, the equality
        keeps the name, and nothing but the one card named "The" comes back (it used to read the
        thousands of rows that contain "the")"""
        for lang in ("en", "pt"):
            with self.subTest(lang=lang):
                params = {
                    "game": "yugioh", "lang": lang, "term": "bp74zz The", "exact": "bp74zz The",
                }
                plan = self._plan(LIST_CARDS_NAMED, params, indexes_only=True)
                started = time.monotonic()
                connection = DbUtils.connect()

                try:
                    with connection.cursor() as cur:
                        cur.execute(LIST_CARDS_NAMED, params)
                        rows = cur.fetchall()
                finally:
                    connection.close()

                self.assertEqual([row["api_id"] for row in rows], [f"bp74-a6{lang}"])
                self.assertNotIn("Seq Scan on card", plan, plan)
                self.assertIn("idx_card_name_fold_trgm", plan)
                self.assertLess(time.monotonic() - started, 0.25)

    def test_a_term_of_one_or_two_letters_is_answered_too(self):
        """A trigram needs three letters: the planner does not use the trigram indexes, it reads
        the rows of the game, and the answer is complete all the same (the cut is the caller's)"""
        params = {"game": "magic", "lang": "en", "term": "zz", "limit": 60}
        plan = self._plan(LIST_CARDS_BY_NAME, params)

        self.assertNotIn("trgm", plan, plan)
        self.assertGreaterEqual(len(self._new(CardGame.MAGIC, "en", "zz")), ROWS + 6)

    def test_the_generated_columns_are_the_fold_of_the_names(self):
        """The columns hold the fold the Python rule gives, for every written row"""
        # pylint: disable=import-outside-toplevel
        from application.domain.models.card import fold

        rows = _run(
            "SELECT name, name_en, name_fold, name_en_fold FROM card "
            "WHERE left(name, 6) = 'bp74zz' LIMIT 3000",
            fetch=True,
        )

        self.assertGreater(len(rows), 1000)
        for row in rows:
            self.assertEqual(row["name_fold"], fold(row["name"]))
            self.assertEqual(
                row["name_en_fold"], None if row["name_en"] is None else fold(row["name_en"])
            )
