"""
@module: test_cards_repository
"""

from datetime import date, datetime
from unittest.mock import patch

from application.domain.enums.card_game import CardGame
from application.domain.models.card import ACCENTED, PLAIN, Card
from infrastructure.db.queries.card_queries import (
    DELETE_STALE_CARDS,
    EXISTS_COMPLETE_SEARCH_CONTAINED,
    GET_CARD,
    GET_CARD_CATALOG,
    GET_CARD_CATALOG_SIZES,
    GET_CARD_SEARCH,
    GET_CARDS_BY_API_IDS,
    GET_LAST_CARD_ID,
    LIST_CARDS_BY_NAME,
    LIST_CARDS_BY_NAME_ONE_PER_NAME,
    LIST_CARDS_NAMED,
    RELEASE_CATALOG_LOCK,
    SET_SESSION_STATEMENT_TIMEOUT,
    SET_STATEMENT_TIMEOUT,
    TRY_CATALOG_LOCK,
    UPSERT_CARD,
    UPSERT_CARD_CATALOG,
    UPSERT_CARD_SEARCH,
)
from infrastructure.repositories.cards_repository import (
    CATALOG_LOCK_KEYS,
    UPSERT_PAGE_SIZE,
    CardsRepository,
)
from utils.exceptions.common_exceptions import RepositoryException

from tests.unit.unit_support import RepositoryTestCase

SEARCHED_AT = datetime(2026, 10, 23, 12, 0)

ROW = {
    "id": 7,
    "game": "magic",
    "api_id": "s1",
    "name": "Shock",
    "image_url": "https://cards.scryfall.io/normal/s1.jpg",
    "type": "Instant",
    "set_name": "Alpha",
    "lang": "en",
    "name_en": None,
    "fetched_at": SEARCHED_AT,
}


def _card(api_id: str, lang: str = "en", name_en=None) -> Card:
    """A Magic card."""
    return Card(
        game=CardGame.MAGIC,
        lang=lang,
        name_en=name_en,
        api_id=api_id,
        name="Shock",
        image_url=f"https://cards.scryfall.io/normal/{api_id}.jpg",
        type="Instant",
        set_name="Alpha",
    )


class TestCardsRepository(RepositoryTestCase):
    """Test CardsRepository class"""

    repository = CardsRepository

    def setUp(self):
        super().setUp()
        # The pages of `execute_batch` are sent to the cursor row by row, so what each test
        # reads of `cursor.execute` is what the write sends; its own calls are in `self.batch`.
        patcher = patch(
            "infrastructure.repositories.cards_repository.execute_batch",
            side_effect=lambda cur, sql, rows, page_size=100: [
                cur.execute(sql, row) for row in rows
            ],
        )
        self.batch = patcher.start()
        self.addCleanup(patcher.stop)

    def test_get(self):
        """A stored card by game and id; None when it was never fetched"""
        self._cursor_mock.fetchone.side_effect = [ROW, None]

        self.assertEqual(self.sut.get(CardGame.MAGIC, "s1"), Card.model_validate(ROW))
        self.assertIsNone(self.sut.get(CardGame.MAGIC, "s2"))
        self.assertEqual(
            self._executed(GET_CARD),
            [{"game": "magic", "api_id": "s1"}, {"game": "magic", "api_id": "s2"}],
        )
        # The same id can be stored in both languages: the Portuguese one wins.
        self.assertIn("ORDER BY lang = 'pt' DESC", GET_CARD)
        self.assertIn("LIMIT 1", GET_CARD)

    def test_get_when_the_query_fails(self):
        """A database error becomes a RepositoryException"""
        self._cursor_mock.execute.side_effect = Exception("boom")

        with self.assertRaises(RepositoryException):
            self.sut.get(CardGame.MAGIC, "s1")

        # The shared connection is not left aborted for the cards that follow.
        self._conn_mock.rollback.assert_called_once()

    def test_release_ends_the_transaction_of_a_read(self):
        """So a slow download after it holds no lock on the card table"""
        self.sut.release()

        self._conn_mock.rollback.assert_called_once()

    def test_get_searched_at(self):
        """The moment of the last search of the term in that game"""
        self._cursor_mock.fetchone.return_value = {"searched_at": SEARCHED_AT}

        self.assertEqual(
            self.sut.get_searched_at(CardGame.MAGIC, "shock", "pt"), SEARCHED_AT
        )
        self.assertEqual(
            self._executed(GET_CARD_SEARCH), [{"game": "magic", "term": "shock", "lang": "pt"}]
        )
        self.assertIn("AND lang = %(lang)s", GET_CARD_SEARCH)

    def test_get_searched_at_of_a_new_term(self):
        """A term never searched answers None"""
        self._cursor_mock.fetchone.return_value = None

        self.assertIsNone(self.sut.get_searched_at(CardGame.MAGIC, "shock", "en"))

    def test_get_searched_at_when_the_query_fails(self):
        """A database error becomes a RepositoryException"""
        self._cursor_mock.execute.side_effect = Exception("boom")

        with self.assertRaises(RepositoryException):
            self.sut.get_searched_at(CardGame.MAGIC, "shock", "en")

    def test_list_by_name(self):
        """Cards of the game and language by name, with the LIKE wildcards of
        the term escaped, matched with no regard to case or accents"""
        self._cursor_mock.fetchall.return_value = [ROW]

        cards = self.sut.list_by_name(CardGame.MAGIC, r"100%_\x", "pt", limit=60)

        self.assertEqual(cards, [Card.model_validate(ROW)])
        self.assertEqual(
            self._executed(LIST_CARDS_BY_NAME),
            [{"game": "magic", "term": r"100\%\_\\x", "lang": "pt", "limit": 60}],
        )
        self.assertIn("AND lang = %(lang)s", LIST_CARDS_BY_NAME)
        self.assertIn("name_fold LIKE '%%' || lower(translate(%(term)s, 'ÁÀÂÃÄ", LIST_CARDS_BY_NAME)
        # The fold of the names is the generated column, not an expression to compute per row.
        self.assertNotIn("translate(name,", LIST_CARDS_BY_NAME)
        self.assertNotIn("translate(name_en,", LIST_CARDS_BY_NAME)

    def test_list_by_name_orders_as_card_rank(self):
        """Starts with the term first, then the English name, then the id,
        byte by byte like Python; no limit unless one is given"""
        order = LIST_CARDS_BY_NAME[LIST_CARDS_BY_NAME.index("ORDER BY"):]

        self.assertIn("LIKE lower(translate(%(term)s", order)
        self.assertIn("THEN 0", order)
        self.assertIn("ELSE 1", order)
        self.assertIn("COALESCE(name_en_fold, name_fold) COLLATE", order)
        self.assertLess(order.index("THEN 0"), order.index("COALESCE(name_en_fold, name_fold)"))
        self.assertLess(
            order.index("COALESCE(name_en_fold, name_fold)"), order.index("api_id COLLATE")
        )
        self.assertEqual(order.count('COLLATE "C"'), 2)

        self.sut.list_by_name(CardGame.MAGIC, "shock", "en")
        self.assertIsNone(self._executed(LIST_CARDS_BY_NAME)[0]["limit"])

    def test_list_by_name_ranks_the_prefix_by_either_name(self):
        """The CASE of the prefix is the whole rule of Card.rank: the name
        starting with the term, or the English name starting with it"""
        def folded(column):
            return f"lower(translate({column}, '{ACCENTED}', '{PLAIN}'))"

        term, name, name_en = folded("%(term)s"), "name_fold", "name_en_fold"
        case = (
            "        CASE\n"
            f"            WHEN {name} LIKE {term} || '%%' ESCAPE '\\'\n"
            f"              OR {name_en} LIKE {term} || '%%' ESCAPE '\\'\n"
            "            THEN 0\n"
            "            ELSE 1\n"
            "        END,\n"
        )

        self.assertIn(case, LIST_CARDS_BY_NAME.replace("\r\n", "\n"))

    def test_list_by_name_matches_the_english_name_too(self):
        """A card stored in Portuguese is found by its English name as well:
        "lightning" finds "Relâmpago Farpado" (checked against Postgres on 23/10/2026)"""
        self.assertIn("OR name_en_fold LIKE '%%' || lower(translate(%(term)s", LIST_CARDS_BY_NAME)
        self.assertEqual(LIST_CARDS_BY_NAME.count("LIKE '%%' || lower(translate(%(term)s"), 2)
        self.assertIn("ON CONFLICT (game, api_id, lang) DO UPDATE SET", UPSERT_CARD)
        self.assertIn("name_en = EXCLUDED.name_en", UPSERT_CARD)
        self.assertIn("name_en", GET_CARD)

    def test_list_by_name_without_the_option_is_the_plain_query(self):
        """The query of the cached prints, the importer and the printings service needs every
        print of a name: no DISTINCT unless the caller asks for one"""
        self.sut.list_by_name(CardGame.MAGIC, "shock", "en", limit=60)
        self.sut.list_by_name(CardGame.MAGIC, "shock", "en", limit=60, one_per_name=False)

        self.assertEqual(self._queries(), [LIST_CARDS_BY_NAME, LIST_CARDS_BY_NAME])
        self.assertNotIn("DISTINCT", LIST_CARDS_BY_NAME)

    def test_list_by_name_one_per_name_cuts_after_the_one_per_name(self):
        """With the option the query keeps one card for each name before the LIMIT, by the key of
        `same_card` (the English name, else the name), the card with a picture first and
        then the lowest id; the order of the answer is the same as the plain query's"""
        self._cursor_mock.fetchall.return_value = [ROW]

        cards = self.sut.list_by_name(CardGame.MAGIC, "shock", "en", limit=60, one_per_name=True)

        self.assertEqual(cards, [Card.model_validate(ROW)])
        self.assertEqual(self._queries(), [LIST_CARDS_BY_NAME_ONE_PER_NAME])
        sql = LIST_CARDS_BY_NAME_ONE_PER_NAME
        self.assertIn("DISTINCT ON (lower(COALESCE(NULLIF(name_en, ''), name)))", sql)
        inner = sql[sql.index("DISTINCT ON"):sql.index(") one_per_name")]
        self.assertIn("(image_url = '')", inner)
        self.assertLess(
            inner.index("lower(COALESCE(NULLIF(name_en, ''), name)),"),
            inner.index("(image_url = '')"),
        )
        self.assertLess(inner.index("(image_url = '')"), inner.index('api_id COLLATE "C"'))
        outer = sql[sql.index(") one_per_name"):]
        self.assertEqual(outer.count("LIMIT %(limit)s"), 1)
        self.assertNotIn("LIMIT", inner)
        # The same rule of order as the plain query, applied after the DISTINCT.
        self.assertIn(
            LIST_CARDS_BY_NAME[
                LIST_CARDS_BY_NAME.index("ORDER BY") : LIST_CARDS_BY_NAME.index("LIMIT")
            ],
            outer,
        )
        self.assertEqual(sql.count("LIKE '%%' || lower(translate(%(term)s"), 2)

    def test_list_named_asks_for_the_exact_name_and_keeps_the_like_for_the_index(self):
        """Every print of a name: the LIKE stays so the trigram index finds the rows, the
        equality keeps only the name asked for, and the LIKE wildcards of the name are
        escaped but not those of the exact name"""
        self._cursor_mock.fetchall.return_value = [ROW]

        cards = self.sut.list_named(CardGame.MAGIC, "100%_Shock", "pt")

        self.assertEqual(cards, [Card.model_validate(ROW)])
        self.assertEqual(
            self._executed(LIST_CARDS_NAMED),
            [{"game": "magic", "term": r"100\%\_Shock", "exact": "100%_Shock", "lang": "pt"}],
        )
        self.assertIn("name_fold LIKE '%%' || lower(translate(%(term)s", LIST_CARDS_NAMED)
        self.assertIn("name_en_fold LIKE '%%' || lower(translate(%(term)s", LIST_CARDS_NAMED)
        self.assertIn("name_fold = lower(translate(%(exact)s", LIST_CARDS_NAMED)
        self.assertIn("name_en_fold = lower(translate(%(exact)s", LIST_CARDS_NAMED)
        self.assertNotIn("LIMIT", LIST_CARDS_NAMED)
        self.assertIn("AND lang = %(lang)s", LIST_CARDS_NAMED)

    def test_list_named_puts_the_print_with_a_picture_first_then_the_lowest_id(self):
        """The prints of a name share the search key, so the order is the import's: the first of
        an id wins in `_all_named`, and that must be a print with a picture"""
        order = LIST_CARDS_NAMED[LIST_CARDS_NAMED.index("ORDER BY"):]

        self.assertEqual(
            order.split(), ["ORDER", "BY", "(image_url", "=", "''),", "api_id", "COLLATE", '"C"']
        )
        self.assertNotIn("CASE", order)

    def test_list_named_when_the_query_fails(self):
        """A database error becomes a RepositoryException"""
        self._cursor_mock.execute.side_effect = Exception("boom")

        with self.assertRaises(RepositoryException):
            self.sut.list_named(CardGame.MAGIC, "shock", "en")

    def test_delete_stale_cards_deletes_one_game_and_language_before_a_moment(self):
        """The delete is of the game and language that just loaded, older than the moment, and
        not in any decklist; it commits at once and says how many it deleted"""
        self._cursor_mock.rowcount = 500

        deleted = self.sut.delete_stale_cards(
            CardGame.MAGIC, "en", before=SEARCHED_AT, limit=3500
        )

        self.assertEqual(deleted, 500)
        self.assertEqual(
            self._executed(DELETE_STALE_CARDS),
            [
                {
                    "game": "magic",
                    "lang": "en",
                    "before": SEARCHED_AT,
                    "limit": 3500,
                    "after_id": 0,
                    "since": datetime.min,
                }
            ],
        )
        self._conn_mock.commit.assert_called_once()
        sql = DELETE_STALE_CARDS
        self.assertIn("WHERE game = %(game)s", sql)
        self.assertIn("AND lang = %(lang)s", sql)
        self.assertIn("AND fetched_at >= %(since)s", sql)
        self.assertIn("AND fetched_at < %(before)s", sql)
        self.assertIn("AND id > %(after_id)s", sql)
        # Both kinds of decklist, read once in a CTE and compared by the apiId of the JSON.
        self.assertIn("FROM decklist d, jsonb_array_elements(d.cards) c", sql)
        self.assertIn("FROM saved_decklist s, jsonb_array_elements(s.cards) c", sql)
        self.assertIn("c->>'apiId'", sql)

    def test_the_delete_probes_the_decklists_with_not_exists_over_a_materialized_cte(self):
        """`NOT IN` over 400,000 ids took minutes; the anti-join reads the CTE once"""
        sql = DELETE_STALE_CARDS

        self.assertIn("WITH in_decklists AS MATERIALIZED (", sql)
        self.assertIn(
            "AND NOT EXISTS (SELECT 1 FROM in_decklists u WHERE u.api_id = card.api_id)", sql
        )
        self.assertNotIn("NOT IN", sql)

    def test_the_delete_takes_the_oldest_first_and_no_more_than_the_limit(self):
        """The candidates are chosen in a CTE, the oldest first, and only those are deleted"""
        sql = DELETE_STALE_CARDS

        self.assertIn("ORDER BY fetched_at, id\n        LIMIT %(limit)s", sql)
        self.assertIn("DELETE FROM card\n    USING stale\n    WHERE card.id = stale.id", sql)
        self.assertLess(sql.index("LIMIT %(limit)s"), sql.index("DELETE FROM card"))

    def test_the_delete_sets_its_own_timeout_first_and_local_to_the_transaction(self):
        """`set_config(..., true)` ends with the transaction; it runs on the same cursor before
        the DELETE, with the 120 s of the repository in milliseconds, and with no nested loop:
        the anti-join of the decklists on a table with stale statistics took 57 s with one"""
        self.sut.delete_stale_cards(CardGame.MAGIC, "en", before=SEARCHED_AT, limit=1)

        queries = [call.args[0] for call in self._cursor_mock.execute.call_args_list]

        self.assertEqual(queries, [SET_STATEMENT_TIMEOUT, DELETE_STALE_CARDS])
        self.assertEqual(self._executed(SET_STATEMENT_TIMEOUT), [{"ms": "120000"}])
        self.assertIn("set_config('statement_timeout', %(ms)s, true)", SET_STATEMENT_TIMEOUT)
        self.assertIn("set_config('enable_nestloop', 'off', true)", SET_STATEMENT_TIMEOUT)

    def test_the_delete_of_the_cards_a_load_created_asks_for_the_ids_above_the_first(self):
        """`after_id` goes to the query as it came, 0 meaning every card"""
        self.sut.delete_stale_cards(
            CardGame.MAGIC, "en", before=SEARCHED_AT, limit=7, after_id=4321
        )

        self.assertEqual(self._executed(DELETE_STALE_CARDS)[0]["after_id"], 4321)
        self.assertEqual(self._executed(DELETE_STALE_CARDS)[0]["limit"], 7)

    def test_the_delete_of_a_refused_load_takes_its_own_moment_as_the_floor(self):
        """`since` goes to the query as it came: a card stamped before the load is not its own"""
        self.sut.delete_stale_cards(
            CardGame.MAGIC, "en", before=SEARCHED_AT, limit=7, after_id=1, since=SEARCHED_AT
        )

        self.assertEqual(self._executed(DELETE_STALE_CARDS)[0]["since"], SEARCHED_AT)

    def test_the_last_card_id_is_the_highest_and_ends_the_transaction(self):
        """0 for an empty table, so every id of a load is above it"""
        self._cursor_mock.fetchone.return_value = {"id": 99}

        self.assertEqual(self.sut.last_card_id(), 99)
        self.assertEqual(GET_LAST_CARD_ID, "SELECT COALESCE(MAX(id), 0) AS id FROM card")
        self._cursor_mock.execute.assert_called_once_with(GET_LAST_CARD_ID)
        self._conn_mock.commit.assert_called_once()

    def test_the_last_card_id_when_the_query_fails(self):
        """A database error becomes a RepositoryException, after a rollback"""
        self._cursor_mock.execute.side_effect = Exception("boom")

        with self.assertRaises(RepositoryException):
            self.sut.last_card_id()

        self._conn_mock.rollback.assert_called_once()

    def test_the_session_timeout_is_of_the_connection_and_not_of_a_transaction(self):
        """`set_config(..., false)` outlives the commit, so it holds for every call of the job"""
        self.sut.set_session_timeout()

        self.assertEqual(self._executed(SET_SESSION_STATEMENT_TIMEOUT), [{"ms": "120000"}])
        self.assertIn(
            "set_config('statement_timeout', %(ms)s, false)", SET_SESSION_STATEMENT_TIMEOUT
        )
        self.assertNotIn("nestloop", SET_SESSION_STATEMENT_TIMEOUT)
        self._conn_mock.commit.assert_called_once()

    def test_the_session_timeout_when_the_query_fails(self):
        """A database error becomes a RepositoryException, after a rollback"""
        self._cursor_mock.execute.side_effect = Exception("boom")

        with self.assertRaises(RepositoryException):
            self.sut.set_session_timeout()

        self._conn_mock.rollback.assert_called_once()

    def test_the_delete_of_one_language_is_never_the_delete_of_another(self):
        """The Portuguese delete carries `pt` and the English one `en`: a fixed language would
        wipe the other one's old rows"""
        for lang in ("en", "pt"):
            with self.subTest(lang=lang):
                self._cursor_mock.execute.reset_mock()

                self.sut.delete_stale_cards(CardGame.YUGIOH, lang, before=SEARCHED_AT, limit=1)

                self.assertEqual(self._executed(DELETE_STALE_CARDS)[0]["lang"], lang)
                self.assertEqual(self._executed(DELETE_STALE_CARDS)[0]["game"], "yugioh")

    def test_delete_stale_cards_when_the_delete_fails(self):
        """Rolls back and raises, so the language is not recorded"""
        self._cursor_mock.execute.side_effect = Exception("boom")

        with self.assertRaises(RepositoryException):
            self.sut.delete_stale_cards(CardGame.MAGIC, "en", before=SEARCHED_AT, limit=1)

        self._conn_mock.rollback.assert_called_once()
        self._conn_mock.commit.assert_not_called()

    def test_the_cards_are_written_a_page_to_a_round_trip(self):
        """`execute_batch` with pages of 1000, one call for all the cards of a lot, and
        not `execute_values`, which refuses an api_id twice in a page"""
        self.sut.save_cards(CardGame.MAGIC, [_card("s1"), _card("s1")], fetched_at=SEARCHED_AT)

        self.batch.assert_called_once()
        self.assertEqual(self.batch.call_args.args[1], UPSERT_CARD)
        self.assertEqual([row["api_id"] for row in self.batch.call_args.args[2]], ["s1", "s1"])
        self.assertEqual(self.batch.call_args.kwargs, {"page_size": UPSERT_PAGE_SIZE})
        self.assertEqual(UPSERT_PAGE_SIZE, 1000)

    def test_list_by_name_when_the_query_fails(self):
        """A database error becomes a RepositoryException"""
        self._cursor_mock.execute.side_effect = Exception("boom")

        with self.assertRaises(RepositoryException):
            self.sut.list_by_name(CardGame.MAGIC, "shock", "en", limit=60)

    def test_save_search(self):
        """Each card is upserted, then the term, in one commit"""
        self.sut.save_search(
            CardGame.MAGIC,
            "shock",
            "pt",
            [_card("s1", lang="pt", name_en="Shock EN"), _card("s2", lang="pt")],
            searched_at=SEARCHED_AT,
            complete=True,
        )

        self.assertEqual(self._queries(), [UPSERT_CARD, UPSERT_CARD, UPSERT_CARD_SEARCH])
        self.assertEqual(
            self._executed(UPSERT_CARD)[0],
            {
                "game": "magic",
                "api_id": "s1",
                "name": "Shock",
                "image_url": "https://cards.scryfall.io/normal/s1.jpg",
                "type": "Instant",
                "set_name": "Alpha",
                "lang": "pt",
                "name_en": "Shock EN",
                "fetched_at": SEARCHED_AT,
                "released_on": None,
                "regulation_mark": None,
            },
        )
        self.assertEqual(
            self._executed(UPSERT_CARD_SEARCH),
            [
                {
                    "game": "magic",
                    "term": "shock",
                    "lang": "pt",
                    "searched_at": SEARCHED_AT,
                    "complete": True,
                }
            ],
        )
        self._conn_mock.commit.assert_called_once()
        self._conn_mock.rollback.assert_not_called()

    def test_save_search_is_not_complete_unless_told(self):
        """Whether the API answered everything is never assumed"""
        self.sut.save_search(CardGame.MAGIC, "shock", "en", [], searched_at=SEARCHED_AT)

        self.assertFalse(self._executed(UPSERT_CARD_SEARCH)[0]["complete"])
        self.assertIn("complete = EXCLUDED.complete", UPSERT_CARD_SEARCH)

    def test_has_complete_search_contained(self):
        """A complete, fresh search of a term inside this one, in the language"""
        since = datetime(2026, 9, 23, 12, 0)
        self._cursor_mock.fetchone.side_effect = [{"found": 1}, None]

        self.assertTrue(self.sut.has_complete_search_contained(
            CardGame.MAGIC, "dragap", "pt", since=since
        ))
        self.assertFalse(self.sut.has_complete_search_contained(
            CardGame.MAGIC, "dragap", "pt", since=since
        ))
        self.assertEqual(
            self._executed(EXISTS_COMPLETE_SEARCH_CONTAINED)[0],
            {"game": "magic", "term": "dragap", "lang": "pt", "since": since},
        )
        # The term inside is a plain substring (no LIKE wildcards to escape),
        # complete, fresh, never the term itself.
        for clause in (
            "AND complete",
            "searched_at > %(since)s",
            "term <> %(term)s",
            "strpos(%(term)s, term) > 0",
        ):
            self.assertIn(clause, EXISTS_COMPLETE_SEARCH_CONTAINED)

    def test_has_complete_search_contained_when_the_query_fails(self):
        """A database error becomes a RepositoryException"""
        self._cursor_mock.execute.side_effect = Exception("boom")

        with self.assertRaises(RepositoryException):
            self.sut.has_complete_search_contained(
                CardGame.MAGIC, "dragap", "pt", since=SEARCHED_AT
            )

    def test_get_catalog_by_language_and_ends_the_transaction(self):
        """The moment of each language; the read commits, so no transaction is
        left open while the job calls an API"""
        self._cursor_mock.fetchall.return_value = [
            {"lang": "en", "synced_at": SEARCHED_AT},
            {"lang": "pt", "synced_at": SEARCHED_AT},
        ]

        self.assertEqual(
            self.sut.get_catalog(CardGame.POKEMON), {"en": SEARCHED_AT, "pt": SEARCHED_AT}
        )
        self.assertEqual(self._executed(GET_CARD_CATALOG), [{"game": "pokemon"}])
        self._conn_mock.commit.assert_called_once()

    def test_get_catalog_sizes_by_language_and_ends_the_transaction(self):
        """The cards each language held at the last complete synchronization"""
        self._cursor_mock.fetchall.return_value = [
            {"lang": "en", "cards": 19666},
            {"lang": "pt", "cards": 13255},
        ]

        self.assertEqual(
            self.sut.get_catalog_sizes(CardGame.POKEMON), {"en": 19666, "pt": 13255}
        )
        self.assertEqual(self._executed(GET_CARD_CATALOG_SIZES), [{"game": "pokemon"}])
        self._conn_mock.commit.assert_called_once()

    def test_the_sizes_are_of_the_game_and_of_every_language(self):
        """One game, whatever the language: the job compares each language with its own"""
        self.assertIn("WHERE game = %(game)s", GET_CARD_CATALOG_SIZES)
        self.assertNotIn("lang <>", GET_CARD_CATALOG_SIZES)
        self.assertNotIn("lang =", GET_CARD_CATALOG_SIZES)

    def test_get_catalog_sizes_when_the_query_fails(self):
        """The error is wrapped, and the failed transaction is rolled back"""
        self._cursor_mock.execute.side_effect = Exception("boom")

        with self.assertRaises(RepositoryException):
            self.sut.get_catalog_sizes(CardGame.POKEMON)

        self._conn_mock.rollback.assert_called_once()

    def test_get_catalog_when_the_query_fails(self):
        """The error is wrapped, and the failed transaction is rolled back"""
        self._cursor_mock.execute.side_effect = Exception("boom")

        with self.assertRaises(RepositoryException):
            self.sut.get_catalog(CardGame.POKEMON)

        self._conn_mock.rollback.assert_called_once()

    def test_mark_catalog_synced_upserts_one_row_per_game_and_language(self):
        """One row per (game, lang), overwritten by the next synchronization"""
        self.sut.mark_catalog_synced(CardGame.POKEMON, "pt", 13500, synced_at=SEARCHED_AT)

        self.assertEqual(
            self._executed(UPSERT_CARD_CATALOG),
            [{"game": "pokemon", "lang": "pt", "synced_at": SEARCHED_AT, "cards": 13500}],
        )
        self.assertIn("ON CONFLICT (game, lang) DO UPDATE", UPSERT_CARD_CATALOG)
        self._conn_mock.commit.assert_called_once()

    def test_mark_catalog_synced_when_the_write_fails(self):
        """A failed write rolls back and raises"""
        self._cursor_mock.execute.side_effect = Exception("boom")

        with self.assertRaises(RepositoryException):
            self.sut.mark_catalog_synced(CardGame.POKEMON, "pt", 1, synced_at=SEARCHED_AT)

        self._conn_mock.rollback.assert_called_once()

    def test_the_catalog_lock_is_taken_and_released_and_each_commits(self):
        """pg_try_advisory_lock answers whether it was taken; neither call leaves
        a transaction open"""
        self._cursor_mock.fetchone.side_effect = [{"locked": True}, {"locked": False}]

        self.assertTrue(self.sut.try_lock_catalog(CardGame.POKEMON))
        self.assertFalse(self.sut.try_lock_catalog(CardGame.POKEMON))
        self.sut.unlock_catalog(CardGame.POKEMON)

        self.assertEqual(self._executed(TRY_CATALOG_LOCK), [{"key": 610001}] * 2)
        self.assertEqual(self._executed(RELEASE_CATALOG_LOCK), [{"key": 610001}])
        self.assertEqual(self._conn_mock.commit.call_count, 3)

    def test_every_game_has_a_lock_key_of_its_own(self):
        """Two games may load together; one game may not load twice. Pokémon keeps the
        key it had when it was the only game"""
        keys = {game: CATALOG_LOCK_KEYS[game] for game in CardGame}

        self.assertEqual(len(set(keys.values())), len(CardGame))
        self.assertEqual(
            keys,
            {
                CardGame.POKEMON: 610001,
                CardGame.MAGIC: 610002,
                CardGame.YUGIOH: 610003,
                CardGame.LORCANA: 610004,
                CardGame.ONE_PIECE: 610005,
                CardGame.RIFTBOUND: 610006,
                CardGame.DIGIMON: 610007,
            },
        )
        # The waitlist job's lock is 640001: no game may take it.
        self.assertNotIn(640001, keys.values())
        self.assertEqual(set(CATALOG_LOCK_KEYS), set(CardGame))

    def test_the_lock_asked_is_the_one_of_the_game(self):
        """Magic's lock is not Pokémon's, on the way in and on the way out"""
        self._cursor_mock.fetchone.return_value = {"locked": True}

        self.sut.try_lock_catalog(CardGame.MAGIC)
        self.sut.unlock_catalog(CardGame.MAGIC)

        self.assertEqual(
            self._executed(TRY_CATALOG_LOCK), [{"key": CATALOG_LOCK_KEYS[CardGame.MAGIC]}]
        )
        self.assertEqual(
            self._executed(RELEASE_CATALOG_LOCK), [{"key": CATALOG_LOCK_KEYS[CardGame.MAGIC]}]
        )

    def test_the_catalog_lock_when_the_query_fails(self):
        """Both calls wrap the error and roll back"""
        self._cursor_mock.execute.side_effect = Exception("boom")

        for call in (self.sut.try_lock_catalog, self.sut.unlock_catalog):
            with self.subTest(call=call.__name__), self.assertRaises(RepositoryException):
                call(CardGame.POKEMON)

        self.assertEqual(self._conn_mock.rollback.call_count, 2)

    def test_a_card_is_saved_with_the_day_of_its_edition(self):
        """released_on goes to the row as the card has it"""
        card = _card("s1").model_copy(update={"released_on": date(2024, 11, 8)})

        self.sut.save_cards(CardGame.POKEMON, [card], fetched_at=SEARCHED_AT)

        self.assertEqual(self._executed(UPSERT_CARD)[0]["released_on"], date(2024, 11, 8))

    def test_the_regulation_mark_goes_to_the_row_and_never_wipes_a_good_one(self):
        """Saved as the card has it; a null in the new load keeps the stored letter"""
        card = _card("s1").model_copy(update={"regulation_mark": "H"})

        self.sut.save_cards(CardGame.POKEMON, [card], fetched_at=SEARCHED_AT)

        self.assertEqual(self._executed(UPSERT_CARD)[0]["regulation_mark"], "H")
        self.assertIn(
            "regulation_mark = COALESCE(EXCLUDED.regulation_mark, card.regulation_mark)",
            UPSERT_CARD,
        )
        self.assertIn("regulation_mark\n    FROM card", LIST_CARDS_BY_NAME)

    def test_a_load_with_no_picture_or_no_day_never_wipes_a_good_one(self):
        """The upsert keeps the stored picture and the stored day when the new row has
        an empty address or a null; anything else replaces them"""
        self.assertIn(
            "image_url = COALESCE(NULLIF(EXCLUDED.image_url, ''), card.image_url)", UPSERT_CARD
        )
        self.assertIn(
            "released_on = COALESCE(EXCLUDED.released_on, card.released_on)", UPSERT_CARD
        )
        # The name, the type and the set are the new load's, as ever.
        self.assertIn("name = EXCLUDED.name,", UPSERT_CARD)
        self.assertIn("set_name = EXCLUDED.set_name,", UPSERT_CARD)

    def test_upsert_does_not_duplicate(self):
        """The writes update on the unique keys instead of inserting a second row"""
        self.assertIn("ON CONFLICT (game, api_id, lang) DO UPDATE", UPSERT_CARD)
        self.assertIn("ON CONFLICT (game, term, lang) DO UPDATE", UPSERT_CARD_SEARCH)

    def test_save_search_when_a_write_fails(self):
        """A failed write rolls back, so the term is never remembered without its cards"""
        self._cursor_mock.execute.side_effect = [None, Exception("boom")]

        with self.assertRaises(RepositoryException):
            self.sut.save_search(
                CardGame.MAGIC,
                "shock",
                "en",
                [_card("s1"), _card("s2")],
                searched_at=SEARCHED_AT,
            )

        self._conn_mock.rollback.assert_called_once()
        self._conn_mock.commit.assert_not_called()

    def test_save_cards_upserts_with_no_term(self):
        """Cards fetched one by one are upserted and committed, with no search"""
        self.sut.save_cards(CardGame.POKEMON, [_card("s1")], fetched_at=SEARCHED_AT)

        self.assertEqual(self._queries(), [UPSERT_CARD])
        self.assertEqual(self._executed(UPSERT_CARD)[0]["fetched_at"], SEARCHED_AT)
        self.assertEqual(self._executed(UPSERT_CARD)[0]["api_id"], "s1")
        self._conn_mock.commit.assert_called_once()

    def test_save_cards_when_the_write_fails(self):
        """A failed write rolls back and raises"""
        self._cursor_mock.execute.side_effect = Exception("boom")

        with self.assertRaises(RepositoryException):
            self.sut.save_cards(CardGame.POKEMON, [_card("s1")], fetched_at=SEARCHED_AT)

        self._conn_mock.rollback.assert_called_once()


class TestCardsRepositoryGetMany(RepositoryTestCase):
    """CardsRepository.get_many: the cards of a list in one read"""

    repository = CardsRepository

    @staticmethod
    def _row(api_id: str, name: str, lang: str) -> dict:
        """A row of the card table."""
        return {
            "id": 1,
            "game": "magic",
            "api_id": api_id,
            "name": name,
            "image_url": "https://x.test/a.jpg",
            "type": "Land",
            "set_name": "Set",
            "lang": lang,
            "name_en": None,
            "fetched_at": None,
        }

    def test_the_cards_come_by_id_and_the_portuguese_row_wins(self):
        """The query orders Portuguese first, so the first row of an id is kept"""
        self._cursor_mock.fetchall.return_value = [
            self._row("a", "Floresta", "pt"),
            self._row("a", "Forest", "en"),
            self._row("b", "Island", "en"),
        ]

        found = self.sut.get_many(CardGame.MAGIC, ["a", "b", "c"])

        self.assertEqual(
            {key: card.name for key, card in found.items()}, {"a": "Floresta", "b": "Island"}
        )
        params = self._cursor_mock.execute.call_args.args[1]
        self.assertEqual(params, {"game": "magic", "api_ids": ["a", "b", "c"]})

    def test_the_query_asks_for_the_ids_of_the_game_with_portuguese_first(self):
        """ANY(ids) in one game, ordered by id and then Portuguese first"""
        self._cursor_mock.fetchall.return_value = []

        self.sut.get_many(CardGame.MAGIC, ["a"])

        query = self._cursor_mock.execute.call_args.args[0]
        self.assertIs(query, GET_CARDS_BY_API_IDS)
        self.assertIn("game = %(game)s", query)
        self.assertIn("api_id = ANY(%(api_ids)s)", query)
        self.assertIn("ORDER BY api_id, lang = 'pt' DESC", query)

    def test_a_failed_read_is_a_repository_exception(self):
        """The error is wrapped"""
        self._cursor_mock.execute.side_effect = Exception("boom")

        with self.assertRaises(RepositoryException):
            self.sut.get_many(CardGame.MAGIC, ["a"])
