"""
@module e2e.test_card_trigram_e2e

End-to-end of BP-74, Emenda 1, against the real database: the trigram indexes of the card
search (changeSet 068) are used by the very query of the search, and the search answers the
same with them and without them.

A table of a few rows never makes the planner choose an index, so the test writes 20,000
cards of its own (every name starts with `bp74zz`, deleted by that literal prefix, listed
before it goes) and takes the plan from there. Skips when the database has no `pg_trgm`
indexes, which is what a deploy whose user could not create the extension leaves.
"""

import unittest
from unittest import TestCase

from application.domain.enums.card_game import CardGame
from infrastructure.db.queries.card_queries import LIST_CARDS_BY_NAME
from infrastructure.repositories.cards_repository import CardsRepository
from utils.sql_db_utils import DbUtils

from tests.e2e.e2e_support import table_exists

INDEXES = ("idx_card_name_trgm", "idx_card_name_en_trgm")
GAME = CardGame.MAGIC
ROWS = 20_000


def _has_indexes() -> bool:
    """Whether both trigram indexes are in the database this suite is pointed at."""
    if not table_exists("card"):
        return False

    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute("SELECT count(*) AS total FROM pg_indexes WHERE indexname = ANY(%(n)s)",
                        {"n": list(INDEXES)})

            return cur.fetchone()["total"] == len(INDEXES)
    finally:
        connection.close()


HAS_INDEXES = _has_indexes()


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


def _purge() -> None:
    """Delete what the test wrote, by the literal prefix of the name, listing it first."""
    rows = _run(
        "SELECT game, lang, count(*) AS total FROM card WHERE left(name, 6) = 'bp74zz' "
        "GROUP BY 1, 2 ORDER BY 1, 2",
        fetch=True,
    )
    print("bp74 trigram cleanup, card:", [tuple(row.values()) for row in rows])
    _run("DELETE FROM card WHERE left(name, 6) = 'bp74zz'")


@unittest.skipUnless(HAS_INDEXES, "needs a database with the pg_trgm indexes (changeSet 068)")
class TestCardTrigramIndexE2E(TestCase):
    """LIST_CARDS_BY_NAME on a card table big enough to want an index"""

    @classmethod
    def setUpClass(cls):
        _purge()
        # Names with accents, capitals, wildcards and a backslash, among 20,000 of hex.
        _run(
            "INSERT INTO card (game, api_id, name, image_url, type, set_name, lang, name_en, "
            "fetched_at) SELECT %(game)s, 'bp74-' || i, 'bp74zz Card ' || md5(i::text), '', "
            "'T', 'S', 'en', CASE WHEN i %% 5 = 0 THEN 'bp74zz English ' || md5((-i)::text) END, "
            "now() FROM generate_series(1, %(rows)s) AS i",
            {"game": GAME.value, "rows": ROWS},
        )
        for api_id, name in (
            ("bp74-a1", "bp74zz Relâmpago Azul"),
            ("bp74-a2", "bp74zz RELAMPAGO verde"),
            ("bp74-a3", "bp74zz 100% Power_Up"),
            ("bp74-a4", "bp74zz Back\\slash"),
            ("bp74-a5", "bp74zz Ração de Dragão"),
        ):
            _run(
                "INSERT INTO card (game, api_id, name, image_url, type, set_name, lang, "
                "fetched_at) VALUES (%(game)s, %(id)s, %(name)s, '', 'T', 'S', 'en', now())",
                {"game": GAME.value, "id": api_id, "name": name},
            )
        # The statistics the planner reads: the autovacuum would take its time.
        _run("ANALYZE card")

    @classmethod
    def tearDownClass(cls):
        _purge()

    def _plan(self, term: str, column_lang: str = "en") -> str:
        """EXPLAIN of the very query of the search, as the repository sends it."""
        connection = DbUtils.connect()

        try:
            with connection.cursor() as cur:
                cur.execute(
                    "EXPLAIN " + LIST_CARDS_BY_NAME,
                    {"game": GAME.value, "term": term, "lang": column_lang, "limit": 60},
                )

                return "\n".join(list(row.values())[0] for row in cur.fetchall())
        finally:
            connection.close()

    def _search(self, term: str, *, indexes: bool) -> list:
        """The ids list_by_name answers, with the indexes or with the planner forbidden to
        use them (a sequential scan, the search as it was)."""
        repo = CardsRepository(DbUtils.connect())
        self.addCleanup(repo._conn.close)  # pylint: disable=protected-access

        with repo._conn.cursor() as cur:  # pylint: disable=protected-access
            if not indexes:
                cur.execute("SET enable_bitmapscan = off")
                cur.execute("SET enable_indexscan = off")

        return [(card.api_id, card.name, card.name_en) for card in
                repo.list_by_name(GAME, term, "en", limit=None)]

    def test_the_search_uses_both_indexes_and_no_sequential_scan(self):
        """A term of three letters or more that few cards hold: the plan has the two
        trigram indexes and reads no card sequentially"""
        for term in ("bp74zz card c4ca4238", "bp74zz english 47c1b0", "c4ca4238a0"):
            with self.subTest(term=term):
                plan = self._plan(term)

                self.assertNotIn("Seq Scan on card", plan, plan)
                self.assertIn("idx_card_name_trgm", plan)
                self.assertIn("idx_card_name_en_trgm", plan)

    def test_the_answer_is_the_same_with_the_indexes_and_without_them(self):
        """Match, order and fields, for terms with accents, capitals, wildcards, a backslash,
        one and two letters, and long ones"""
        terms = [
            "relampago", "RELÂMPAGO", "Relâmpago azul", "100%", "_up", "power_up", "\\", "back\\s",
            "racao", "dragao", "bp74zz english 47c1b0", "bp74zz card c4ca", "c4ca4238a0",
            "zz", "z", "bp",
            "bp74zz", "nothing at all like it",
        ]

        for term in terms:
            with self.subTest(term=term):
                with_index = self._search(term.strip().lower(), indexes=True)
                without = self._search(term.strip().lower(), indexes=False)

                self.assertEqual(with_index, without)

        self.assertEqual(
            [row[0] for row in self._search("relampago", indexes=True)], ["bp74-a1", "bp74-a2"]
        )
        self.assertEqual([row[0] for row in self._search("100%", indexes=True)], ["bp74-a3"])

    def test_a_term_of_one_or_two_letters_is_answered_too(self):
        """A trigram needs three letters: the planner falls back to reading the rows, and
        the answer is complete all the same (the cut is the caller's)"""
        plan = self._plan("zz")

        self.assertIn("Seq Scan on card", plan, plan)
        self.assertGreaterEqual(len(self._search("zz", indexes=True)), ROWS + 5)
