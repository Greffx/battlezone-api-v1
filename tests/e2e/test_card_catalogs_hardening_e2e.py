"""
@module e2e.test_card_catalogs_hardening_e2e

End-to-end of BP-74, Emendas 2 and 3, against the real database: one line a name in Magic and
Lorcana (and one print a name in the Lorcana load), the cards the source no longer has and how many
a load may delete, the promo with no picture, the card the database cannot hold, the cards counted
by id, the ceiling, the languages that are due, and the rows put aside by the other tests of the
catalog.

Same fakes as `test_card_catalogs_all_games_e2e.py`: no test reaches a card API. Every card it
writes has a name that starts with `bp74zz` and is deleted by that literal prefix.
"""

import json
import signal
import threading
import time
import unittest
from datetime import datetime, timedelta
from unittest import mock

from application.domain.enums.card_game import CardGame
from application.domain.enums.catalog_sync_outcome import CatalogSyncOutcome
from application.domain.models.card import Card
from application.services import card_catalog_service
from application.services.card_catalog_service import CATALOG_LANGUAGES, CATALOG_MIN_SIZE
from infrastructure.db.queries.card_queries import DELETE_STALE_CARDS
from infrastructure.repositories import cards_repository
from infrastructure.repositories.cards_repository import CardsRepository
from jobs import sync_card_catalogs
from utils import datetime_utils
from utils.exceptions.common_exceptions import RepositoryException
from utils.sql_db_utils import DbUtils

from tests.e2e.catalog_support import put_aside, restore
from tests.e2e.test_card_catalogs_all_games_e2e import (
    BACKUP,
    HAS_CATALOG,
    NAME,
    _Case,
    _digimon_item,
    _lorcast_item,
    _magic_item,
    _optcg_item,
    _run,
    _ygo_item,
)

DAY = timedelta(days=1)


def _insert_card(game, api_id, name, *, lang="en", name_en=None, image="https://x.example/c.jpg",
                 age_days=0, set_name="S"):
    """One row of `card`, stamped `age_days` ago."""
    _run(
        "INSERT INTO card (game, api_id, name, image_url, type, set_name, lang, name_en, "
        "fetched_at) VALUES (%(game)s, %(id)s, %(name)s, %(image)s, 'T', %(set)s, %(lang)s, "
        "%(name_en)s, %(at)s)",
        {
            "game": game.value, "id": api_id, "name": name, "image": image, "set": set_name,
            "lang": lang, "name_en": name_en, "at": datetime_utils.now() - age_days * DAY,
        },
    )


def _complete_catalog(game, langs=("en",)):
    """The card_catalog rows that say the catalog of the game is whole."""
    for lang in langs:
        _run(
            "INSERT INTO card_catalog (game, lang, synced_at, cards) "
            "VALUES (%(game)s, %(lang)s, %(at)s, 1)",
            {"game": game.value, "lang": lang, "at": datetime_utils.now()},
        )


def _searched_lately(game, term, lang):
    """A search of the term in the language, a minute ago: the API is not asked for it."""
    _run(
        "INSERT INTO card_search (game, term, lang, searched_at, complete) "
        "VALUES (%(game)s, %(term)s, %(lang)s, %(at)s, true)",
        {"game": game.value, "term": term, "lang": lang, "at": datetime_utils.now()},
    )


def _require_no_old_rows(test, game, *langs) -> None:
    """Skip the test, with the reason, when the database has rows of the game and these languages
    older than 30 days that are not ours (`bp74zz`): the delete of a load would take them."""
    old = _run(
        "SELECT count(*) AS total FROM card WHERE game = %(game)s AND lang = ANY(%(langs)s) "
        "AND fetched_at < %(before)s AND left(name, 6) <> 'bp74zz'",
        {"game": game.value, "langs": list(langs), "before": datetime_utils.now() - 30 * DAY},
        fetch=True,
    )[0]["total"]

    if old:
        test.skipTest(f"the database has {old} real {game.value} rows older than 30 days")


@unittest.skipUnless(HAS_CATALOG, "needs a live database with the card tables")
class TestOneLineANameE2E(_Case):
    """Items 1 and 2: the page of 60 is 60 names"""

    def test_magic_with_two_english_rows_a_name_pages_60_40_0(self):
        """100 names with two `en` rows each (an old print and the oracle card), the catalog
        whole: page 0 is 60, offset 60 is 40, offset 100 is 0, no name twice, in the order of the
        search; a Portuguese row hides the English one of its name"""
        for i in range(100):
            _insert_card(CardGame.MAGIC, f"bp74-o{i:03}", f"{NAME} Spell {i:03}")
            _insert_card(CardGame.MAGIC, f"bp74-p{i:03}", f"{NAME} Spell {i:03}", age_days=3)
        _insert_card(
            CardGame.MAGIC, "bp74-pt000", f"{NAME} Magia 000", lang="pt",
            name_en=f"{NAME} Spell 000",
        )
        _complete_catalog(CardGame.MAGIC)
        _searched_lately(CardGame.MAGIC, f"{NAME} spell", "pt")
        term = f"{NAME} spell"

        pages = [self._search(CardGame.MAGIC, term, offset) for offset in (0, 60, 100)]

        self.assertEqual([len(page) for page in pages], [60, 40, 0])
        names = [card["name"] for page in pages for card in page]
        self.assertEqual(len(names), 100)
        self.assertEqual(len(set(names)), 100)
        self.assertEqual(pages[0][0]["apiId"], "bp74-pt000")
        self.assertEqual(pages[0][0]["name"], f"{NAME} Magia 000")
        # The kept row is the lowest id (both have a picture): the oracle card.
        self.assertTrue(all(card["apiId"].startswith("bp74-o") for card in pages[0][1:]))
        self.assertEqual(
            [card["name"] for card in pages[0][1:]], [f"{NAME} Spell {i:03}" for i in range(1, 60)]
        )

    def test_the_card_kept_is_the_one_with_a_picture_and_then_the_lowest_id(self):
        """Three rows of a name: no picture, a picture, a picture with a higher id"""
        _insert_card(CardGame.MAGIC, "bp74-a", f"{NAME} Counterspell", image="")
        _insert_card(CardGame.MAGIC, "bp74-c", f"{NAME} Counterspell")
        _insert_card(CardGame.MAGIC, "bp74-b", f"{NAME} Counterspell")
        _complete_catalog(CardGame.MAGIC)
        _searched_lately(CardGame.MAGIC, f"{NAME} counter", "pt")

        found = self._search(CardGame.MAGIC, f"{NAME} counter")

        self.assertEqual([card["apiId"] for card in found], ["bp74-b"])

    def test_the_import_of_a_name_with_two_english_rows_finds_the_card_once(self):
        """"Lightning Bolt" printed twice: one line in the deck"""
        _insert_card(CardGame.MAGIC, "bp74-b1", f"{NAME} Lightning Bolt", age_days=9)
        _insert_card(CardGame.MAGIC, "bp74-b2", f"{NAME} Lightning Bolt")
        _complete_catalog(CardGame.MAGIC)
        _searched_lately(CardGame.MAGIC, f"{NAME} lightning bolt", "pt")

        response = self.client.post(
            "/cards/import",
            json={"game": "magic", "text": f"3 {NAME} Lightning Bolt"},
            headers=self.player,
        )

        self.assertEqual(response.status_code, 200, response.text)
        cards = response.json()["cards"]
        self.assertEqual(len(cards), 1)
        self.assertEqual((cards[0]["apiId"], cards[0]["qty"]), ("bp74-b1", 3))

    def test_the_import_of_magic_takes_the_print_with_a_picture(self):
        """Two English rows of "Lightning Bolt", the one with the lower id without a picture:
        the import takes the one with a picture (it used to take the one without)"""
        _insert_card(CardGame.MAGIC, "bp74-b1", f"{NAME} Lightning Bolt", image="")
        _insert_card(CardGame.MAGIC, "bp74-b2", f"{NAME} Lightning Bolt")
        _complete_catalog(CardGame.MAGIC)
        _searched_lately(CardGame.MAGIC, f"{NAME} lightning bolt", "pt")

        response = self.client.post(
            "/cards/import",
            json={"game": "magic", "text": f"1 {NAME} Lightning Bolt"},
            headers=self.player,
        )

        self.assertEqual([c["apiId"] for c in response.json()["cards"]], ["bp74-b2"])

    def test_the_first_search_of_a_new_magic_term_answers_what_the_second_one_does(self):
        """61 English cards in the catalog, a Portuguese row of the term stored by another
        search, the term never searched: the cold answer, the warm one and the page 60 are
        one list, in one order, with no card on two pages"""
        fake = self._fakes(CardGame.MAGIC)[CardGame.MAGIC]
        fake.WORLD = [_magic_item(f"{i:03}", f"Spell {i:03}") for i in range(61)]
        fake.PORTUGUESE = [
            _magic_item(
                "p000", "Spell 000", lang="pt", printed_name=f"{NAME} Magia 000", id="bp74-pt000"
            )
        ]
        self._sync(CardGame.MAGIC)
        _insert_card(
            CardGame.MAGIC, "bp74-pt005", f"{NAME} Magia 005", lang="pt",
            name_en=f"{NAME} Spell 005",
        )
        term = f"{NAME} spell"

        cold = self._search(CardGame.MAGIC, term)
        warm = self._search(CardGame.MAGIC, term)
        second_page = self._search(CardGame.MAGIC, term, 60)

        self.assertEqual(len(fake.searches()), 1)
        self.assertEqual(len(cold), 60)
        self.assertEqual([c["apiId"] for c in cold], [c["apiId"] for c in warm])
        self.assertIn("bp74-pt005", [c["apiId"] for c in cold])
        self.assertEqual(len(second_page), 1)
        self.assertEqual(
            {c["apiId"] for c in cold} & {c["apiId"] for c in second_page}, set()
        )

    def test_lorcana_is_loaded_one_print_a_name_and_the_import_takes_that_print(self):
        """The load keeps, of "Mickey Mouse - Brave Little Tailor", the print of the numbered
        set that came out first (not the promo of the same day, not the later set, not the
        number 1 of a later set), and the Format Coconut print, whose name has quotes, is that
        same card (the key of the name has no quotes) and does not enter; "Elsa - Snow Queen"
        has a print without a picture in the first set, and the one with a picture of the second
        is kept"""
        fake = self._fakes(CardGame.LORCANA)[CardGame.LORCANA]
        mickey = {"name": "Mickey Mouse", "version": "Brave Little Tailor"}
        fake.RELEASED = {"1": "2023-08-18", "P1": "2023-08-18", "9": "2025-08-29",
                         "Coconut": "2026-07-28", "2": "2023-11-17"}
        fake.SETS = {
            "P1": [_lorcast_item("mp", collector_number="1", **mickey)],
            "9": [_lorcast_item("m9", collector_number="1", **mickey)],
            "Coconut": [
                _lorcast_item("mc", name="Mickey Mouse", version='"Brave Little Tailor"')
            ],
            "1": [
                _lorcast_item("m2", collector_number="210", **mickey),
                _lorcast_item("m1", collector_number="115", **mickey),
                _lorcast_item("e88", "Elsa", version="Snow Queen", collector_number="88",
                              image_uris=None),
            ],
            "2": [_lorcast_item("e3", "Elsa", version="Snow Queen", collector_number="3")],
        }

        self._sync(CardGame.LORCANA)

        self.assertEqual(self._stored(CardGame.LORCANA, "en"), ["bp74-le3", "bp74-lm1"])
        self.assertEqual(self._catalog(CardGame.LORCANA)["en"], 2)
        found = self._search(CardGame.LORCANA, f"{NAME} mickey")
        imported = self.client.post(
            "/cards/import",
            json={"game": "lorcana", "text": f"2 {NAME} Mickey Mouse - Brave Little Tailor"},
            headers=self.player,
        )
        quoted = self.client.post(
            "/cards/import",
            json={"game": "lorcana", "text": f'1 {NAME} Mickey Mouse - "Brave Little Tailor"'},
            headers=self.player,
        )

        self.assertEqual(
            [(c["name"], c["apiId"]) for c in found],
            [(f"{NAME} Mickey Mouse - Brave Little Tailor", "bp74-lm1")],
        )
        self.assertEqual(
            [(c["apiId"], c["qty"]) for c in imported.json()["cards"]], [("bp74-lm1", 2)]
        )
        self.assertEqual(quoted.json()["cards"], [])
        self.assertEqual(
            [c["apiId"] for c in self._search(CardGame.LORCANA, f"{NAME} elsa")], ["bp74-le3"]
        )


@unittest.skipUnless(HAS_CATALOG, "needs a live database with the card tables")
class TestStaleCardsE2E(_Case):
    """Item 4: the six situations, in one database"""

    def setUp(self):
        super().setUp()
        self.addCleanup(self._clean_decklists)
        # The load deletes, in the whole database, the Lorcana English rows older than 30 days
        # that no decklist has: a database with real old ones is not ours to clean.
        _require_no_old_rows(self, CardGame.LORCANA, "en")
        self.fake = self._fakes(CardGame.LORCANA)[CardGame.LORCANA]
        self.fake.SETS = {"1": [_lorcast_item("1", "Elsa"), _lorcast_item("2", "Anna")]}

    @staticmethod
    def _clean_decklists():
        """Delete the decklists the test wrote, by their own literal names."""
        _run("DELETE FROM saved_decklist WHERE name IN ('bp74zz saved')")
        _run("DELETE FROM decklist WHERE registration_id = -74")

    def _decklists(self, saved_id: str, registration_id: str) -> None:
        """A saved decklist and a decklist of a registration holding these cards. The
        registration does not exist: the foreign key is let go for the insert."""
        player = _run("SELECT id FROM player ORDER BY id LIMIT 1", fetch=True)[0]["id"]

        def cards(api_id):
            return json.dumps(
                [{"apiId": api_id, "name": f"{NAME} d", "imageUrl": "", "section": "main",
                  "qty": 1}]
            )

        _run(
            "INSERT INTO saved_decklist (player_id, game, name, cards, created_at, updated_at) "
            "VALUES (%(p)s, 'lorcana', 'bp74zz saved', %(cards)s::jsonb, now(), now())",
            {"p": player, "cards": cards(saved_id)},
        )
        conn = DbUtils.connect()

        try:
            with conn.cursor() as cur:
                cur.execute("SET session_replication_role = replica")
                cur.execute(
                    "INSERT INTO decklist (registration_id, cards) VALUES (-74, %(cards)s::jsonb)",
                    {"cards": cards(registration_id)},
                )
            conn.commit()
        finally:
            conn.close()

    def test_the_six_situations(self):
        """31 days and not in the source: deleted. 29 days: stays. 31 days in a saved decklist
        and in a decklist of a registration: stay. 31 days in another language, in another game:
        stay. In the source with a 31 day stamp: stays and is stamped again"""
        _insert_card(CardGame.LORCANA, "bp74-old31", f"{NAME} Old 31", age_days=31)
        _insert_card(CardGame.LORCANA, "bp74-old29", f"{NAME} Old 29", age_days=29)
        _insert_card(CardGame.LORCANA, "bp74-saved", f"{NAME} In Saved", age_days=40)
        _insert_card(CardGame.LORCANA, "bp74-inlist", f"{NAME} In Decklist", age_days=40)
        _insert_card(CardGame.LORCANA, "bp74-pt31", f"{NAME} Pt 31", lang="pt", age_days=31)
        _insert_card(CardGame.MAGIC, "bp74-magic31", f"{NAME} Magic 31", age_days=31)
        _insert_card(CardGame.LORCANA, "bp74-l1", f"{NAME} Elsa", age_days=31)
        self._decklists("bp74-saved", "bp74-inlist")

        self.assertEqual(
            self._sync(CardGame.LORCANA), {CardGame.LORCANA: CatalogSyncOutcome.SYNCED}
        )

        kept = {
            row["api_id"]: row["lang"]
            for row in _run(
                "SELECT api_id, lang FROM card WHERE left(name, 6) = 'bp74zz'", fetch=True
            )
        }
        self.assertNotIn("bp74-old31", kept)
        self.assertEqual(
            sorted(kept),
            ["bp74-inlist", "bp74-l1", "bp74-l2", "bp74-magic31", "bp74-old29", "bp74-pt31",
             "bp74-saved"],
        )
        stamp = _run("SELECT fetched_at FROM card WHERE api_id = 'bp74-l1'", fetch=True)[0]
        self.assertLess(datetime_utils.now() - stamp["fetched_at"], timedelta(minutes=5))

    def test_the_delete_reads_the_decklists_once_and_not_for_each_card(self):
        """The plan reads each table of decklists once (one Seq Scan on each), and the delete of
        500 old rows takes well under 2 seconds"""
        _run(
            "INSERT INTO card (game, api_id, name, image_url, type, set_name, lang, fetched_at) "
            "SELECT 'lorcana', 'bp74-bulk' || i, 'bp74zz Bulk ' || i, '', 'T', 'S', 'en', "
            "now() - interval '40 days' FROM generate_series(1, 500) AS i"
        )
        connection = DbUtils.connect()

        try:
            with connection.cursor() as cur:
                params = {
                    "game": "lorcana", "lang": "en", "before": datetime_utils.now(), "limit": 1000,
                    "after_id": 0, "since": datetime.min,
                }
                cur.execute("EXPLAIN " + DELETE_STALE_CARDS, params)
                plan = "\n".join(list(row.values())[0] for row in cur.fetchall())
                started = time.monotonic()
                cur.execute(DELETE_STALE_CARDS, params)
                deleted = cur.rowcount
                elapsed = time.monotonic() - started
            connection.rollback()
        finally:
            connection.close()

        self.assertGreaterEqual(deleted, 500)
        self.assertLess(elapsed, 2)
        self.assertEqual(plan.count("Seq Scan on decklist"), 1)
        self.assertEqual(plan.count("Seq Scan on saved_decklist"), 1)


@unittest.skipUnless(HAS_CATALOG, "needs a live database with the card tables")
class TestWhatOneLoadMayDeleteE2E(_Case):
    """Items 5, 6 and 17: the decklists are read once, a load deletes a tenth at most, the
    delete has its own timeout, and a language never takes the rows of the other"""

    def setUp(self):
        super().setUp()
        self.addCleanup(self._clean)
        _require_no_old_rows(self, CardGame.YUGIOH, "en", "pt")
        _require_no_old_rows(self, CardGame.LORCANA, "en")

    @staticmethod
    def _clean():
        """Delete the decklists these tests wrote, by their literal name prefix."""
        _run("DELETE FROM saved_decklist WHERE left(name, 11) = 'bp74zz perf'")

    @staticmethod
    def _plant(game, lang, count, prefix, *, age_days=40, step=0.0):
        """`count` rows of the game and language that no load will bring, `prefix` + number as
        the id, stamped `age_days` ago and `step` days older with each number."""
        _run(
            "INSERT INTO card (game, api_id, name, image_url, type, set_name, lang, fetched_at) "
            "SELECT %(game)s, %(prefix)s || i, 'bp74zz ' || %(prefix)s || i, '', 'T', 'S', "
            "%(lang)s, %(now)s - (%(age)s + i * %(step)s) * interval '1 day' "
            "FROM generate_series(0, %(last)s) AS i",
            {"game": game.value, "lang": lang, "prefix": prefix, "age": age_days, "step": step,
             "last": count - 1, "now": datetime_utils.now()},
        )

    @staticmethod
    def _left(prefix):
        """The numbers of the planted rows still there."""
        return sorted(
            int(row["api_id"][len(prefix):])
            for row in _run(
                "SELECT api_id FROM card WHERE left(api_id, %(n)s) = %(prefix)s",
                {"n": len(prefix), "prefix": prefix}, fetch=True,
            )
        )

    def _ygo(self, english: int, portuguese: int = 1):
        """The fake of Yu-Gi-Oh! with this many cards in each language."""
        fake = self._fakes(CardGame.YUGIOH)[CardGame.YUGIOH]
        fake.ENGLISH = [_ygo_item(7000 + i, f"{NAME} Card {i:04}") for i in range(english)]
        fake.PORTUGUESE = [
            _ygo_item(7000 + i, f"{NAME} Carta {i:04}", name_en=f"{NAME} Card {i:04}")
            for i in range(portuguese)
        ]

        return fake

    def test_60000_ids_in_2000_decklists_and_20000_candidates_are_read_in_seconds(self):
        """The ids of the decklists are compared with an anti-join: 20,000 old rows, half of them
        in a decklist, are 10,000 deleted in under 5 seconds with a timeout of 20 s (a `NOT IN`
        over the same ids would run for minutes and be cut by it). It measures the time of the
        DELETE with 60,000 ids; the bad plan (a nested loop that took 57 s on a table that just
        grew) does not reproduce here, and the unit test fixes `enable_nestloop = off`"""
        self._plant(CardGame.LORCANA, "en", 20_000, "bp74-z")
        player = _run("SELECT id FROM player ORDER BY id LIMIT 1", fetch=True)[0]["id"]
        _run(
            "INSERT INTO saved_decklist (player_id, game, name, cards, created_at, updated_at) "
            "SELECT %(p)s, 'lorcana', 'bp74zz perf ' || d, ("
            "SELECT jsonb_agg(jsonb_build_object('apiId', CASE WHEN n <= 10000 "
            "THEN 'bp74-z' || (n - 1) ELSE 'bp74-fill' || n END, 'name', 'x', 'imageUrl', '', "
            "'section', 'main', 'qty', 1)) FROM (SELECT (d - 1) * 30 + k AS n "
            "FROM generate_series(1, 30) AS k) AS ids), now(), now() "
            "FROM generate_series(1, 2000) AS d",
            {"p": player},
        )
        repo = CardsRepository(DbUtils.connect())
        self.addCleanup(repo._conn.close)  # pylint: disable=protected-access

        with mock.patch.object(cards_repository, "CATALOG_STATEMENT_TIMEOUT_MS", 20_000):
            started = time.monotonic()
            deleted = repo.delete_stale_cards(
                CardGame.LORCANA, "en", before=datetime_utils.now() - 30 * DAY, limit=50_000
            )
            elapsed = time.monotonic() - started

        self.assertEqual(deleted, 10_000)
        self.assertLess(elapsed, 5)
        self.assertEqual(self._left("bp74-z"), list(range(10_000)))

    def test_a_delete_held_by_a_lock_gives_up_with_its_own_timeout_and_the_connection_goes_on(self):
        """Another connection holds `card` for 3 s; with a timeout of 300 ms the delete raises
        in under 2 s, and the next call on the same connection works"""
        self._plant(CardGame.LORCANA, "en", 10, "bp74-lock")
        holding, release = threading.Event(), threading.Event()

        def hold():
            connection = DbUtils.connect()

            try:
                with connection.cursor() as cur:
                    cur.execute("LOCK TABLE card IN SHARE ROW EXCLUSIVE MODE")
                    holding.set()
                    release.wait(3)
            finally:
                connection.rollback()
                connection.close()

        holder = threading.Thread(target=hold)
        holder.start()
        self.addCleanup(holder.join)
        self.addCleanup(release.set)
        self.assertTrue(holding.wait(5))
        repo = CardsRepository(DbUtils.connect())
        self.addCleanup(repo._conn.close)  # pylint: disable=protected-access
        started = time.monotonic()

        with mock.patch.object(cards_repository, "CATALOG_STATEMENT_TIMEOUT_MS", 300):
            with self.assertRaises(RepositoryException):
                repo.delete_stale_cards(
                    CardGame.LORCANA, "en", before=datetime_utils.now() - 30 * DAY, limit=100
                )

        self.assertLess(time.monotonic() - started, 2)
        release.set()
        holder.join()
        self.assertEqual(repo.get_catalog(CardGame.LORCANA), self._catalog_dates(CardGame.LORCANA))
        self.assertEqual(len(self._left("bp74-lock")), 10)

    @staticmethod
    def _catalog_dates(game) -> dict:
        """The synchronization moments of the game, as the repository reads them."""
        return {
            row["lang"]: row["synced_at"]
            for row in _run(
                "SELECT lang, synced_at FROM card_catalog WHERE game = %(g)s",
                {"g": game.value}, fetch=True,
            )
        }

    def test_one_load_deletes_a_tenth_of_the_language_and_the_oldest_first(self):
        """A source of 1,000 cards and 500 old rows it does not have: 100 are deleted, the
        oldest, and the log says it was the most; the next load deletes 100 more"""
        self._ygo(1000)
        self._plant(CardGame.YUGIOH, "en", 500, "bp74-old", age_days=31, step=0.01)

        with mock.patch.dict(CATALOG_MIN_SIZE[CardGame.YUGIOH], {"en": 100, "pt": 1}):
            with self.assertLogs("application.services.card_catalog_service", "WARNING") as logs:
                self._sync(CardGame.YUGIOH)

            self.assertEqual(self._left("bp74-old"), list(range(400)))
            self.assertIn("the most one load may", "\n".join(logs.output))
            self._sync(CardGame.YUGIOH)

        self.assertEqual(self._left("bp74-old"), list(range(300)))
        self.assertEqual(len(self._stored(CardGame.YUGIOH, "en")), 1000 + 300)

    def test_two_partial_answers_in_a_row_do_not_empty_the_catalog(self):
        """The case of the hacker, scaled: 1,000 cards, a load that brings 530 of them and, 16
        days later, one that brings 530 others. 470 are missing from both: a tenth of what the
        last one brought, 53, is deleted, not the 470 (47%)"""
        self._plant(CardGame.YUGIOH, "en", 1000, "bp74-old", age_days=20)
        fake = self._ygo(1000)
        every = fake.ENGLISH
        every_pt = fake.PORTUGUESE

        with mock.patch.dict(CATALOG_MIN_SIZE[CardGame.YUGIOH], {"en": 100, "pt": 1}):
            # The planted rows have their own ids: the source does not bring them at all, so the
            # two partial loads below bring cards of their own and miss all 1,000.
            fake.ENGLISH = every[:530]
            self._sync(CardGame.YUGIOH)
            _run("UPDATE card SET fetched_at = fetched_at - interval '16 days' "
                 "WHERE left(name, 6) = 'bp74zz'")
            fake.ENGLISH, fake.PORTUGUESE = every[470:], every_pt
            self._sync(CardGame.YUGIOH)

        # 20 days old on the first load (not 30: kept); 36 on the second: stale, ten percent.
        self.assertEqual(len(self._left("bp74-old")), 1000 - 53)

    def test_the_load_of_one_language_deletes_only_the_old_rows_of_that_language(self):
        """Old English and old Portuguese rows, outside the load: the Portuguese load takes the
        Portuguese ones, the English load takes the English ones, never the other"""
        self._ygo(60, 60)

        with mock.patch.dict(CATALOG_MIN_SIZE[CardGame.YUGIOH], {"en": 10, "pt": 10}):
            for loaded, other in (("pt", "en"), ("en", "pt")):
                with self.subTest(loaded=loaded):
                    self._plant(CardGame.YUGIOH, "en", 5, "bp74-en")
                    self._plant(CardGame.YUGIOH, "pt", 5, "bp74-pt")

                    with mock.patch.dict(CATALOG_LANGUAGES, {CardGame.YUGIOH: (loaded,)}):
                        self._sync(CardGame.YUGIOH)

                    self.assertEqual(self._left(f"bp74-{loaded}"), [])
                    self.assertEqual(self._left(f"bp74-{other}"), list(range(5)))
                    _run("DELETE FROM card WHERE left(api_id, 7) IN ('bp74-en', 'bp74-pt')")


@unittest.skipUnless(HAS_CATALOG, "needs a live database with the card tables")
class TestPromoWithNoPictureE2E(_Case):
    """Item 5"""

    def test_the_promo_with_no_picture_does_not_overwrite_the_card(self):
        """OP74-025 in the sets (with a picture) and in the promos (without): the card stays"""
        fake = self._fakes(CardGame.ONE_PIECE)[CardGame.ONE_PIECE]
        fake.LISTS = {
            "sets": [_optcg_item("OP74-025", "Roronoa Zoro (025)", set_name="Romance Dawn"),
                     _optcg_item("OP74-001", "Luffy")],
            "decks": [],
            "promos": [_optcg_item("OP74-025", "Zoro Promo", card_image=None, set_name="Promos")],
        }

        self._sync(CardGame.ONE_PIECE)

        row = _run(
            "SELECT name, set_name, image_url FROM card WHERE api_id = 'OP74-025'", fetch=True
        )[0]
        self.assertEqual(
            (row["name"], row["set_name"]), (f"{NAME} Roronoa Zoro (025)", "Romance Dawn")
        )
        self.assertTrue(row["image_url"].startswith("https://"))
        imported = self.client.post(
            "/cards/import",
            json={"game": "one_piece", "text": f"2 {NAME} Roronoa Zoro OP74-025"},
            headers=self.player,
        )
        self.assertEqual(
            [(c["apiId"], c["qty"]) for c in imported.json()["cards"]], [("OP74-025", 2)]
        )
        self.assertEqual(
            [c["apiId"] for c in self._search(CardGame.ONE_PIECE, f"{NAME} luffy")], ["OP74-001"]
        )


def _json_body(items: list) -> list:
    """The body of an answer of cardinfo.php in pieces."""
    data = json.dumps({"data": items}).encode()

    return [data[i : i + 700] for i in range(0, len(data), 700)]


@unittest.skipUnless(HAS_CATALOG, "needs a live database with the card tables")
class TestWhatTheDatabaseCannotHoldE2E(_Case):
    """Items 8, 9, 11 and 12 through the command line of the job"""

    def _main(self, *args) -> int:
        """The job once, as cron runs it, for these arguments."""
        with mock.patch("jobs.sync_card_catalogs.logging.basicConfig"):
            return sync_card_catalogs.main(list(args))

    def test_a_card_with_a_nul_a_surrogate_or_a_long_name_does_not_stop_the_game(self):
        """200 cards of Yu-Gi-Oh!, three of them bad: the game finishes with 197, the job exits 0,
        and the log says what was discarded (it used to fail with 0 rows, every day)"""
        fake = self._fakes(CardGame.YUGIOH)[CardGame.YUGIOH]
        english = [_ygo_item(7400 + i, f"{NAME} Card {i:03}") for i in range(200)]
        english[10] = _ygo_item(7410, f"{NAME} nul\x00")
        english[20] = _ygo_item(7420, f"{NAME} surrogate \ud800")
        english[30] = _ygo_item(7430, f"{NAME} " + "x" * 600)
        fake.ENGLISH = english
        fake.PORTUGUESE = [_ygo_item(7401, f"{NAME} Cartão", name_en=f"{NAME} Card 001")]

        with mock.patch.dict(CATALOG_MIN_SIZE[CardGame.YUGIOH], {"en": 100, "pt": 1}):
            with self.assertLogs("infrastructure.clients.card_results", "INFO") as logs:
                with self.assertLogs("jobs.sync_card_catalogs", "INFO"):
                    self.assertEqual(self._main("--force", "--game", "yugioh"), 0)

        self.assertEqual(len(self._stored(CardGame.YUGIOH, "en")), 197)
        self.assertEqual(len(self._stored(CardGame.YUGIOH, "pt")), 1)
        self.assertEqual(sum("Skipped 3 yugioh cards" in line for line in logs.output), 1)
        self.assertEqual(self._catalog(CardGame.YUGIOH), {"en": 197, "pt": 1})

    def test_the_magical_mallet_in_portuguese_is_skipped_and_the_english_one_enters(self):
        """Emenda 7, B1: the Portuguese name of id 85852291 has a line break and two braces. The
        deck request refuses it, so the card stays out of the `pt` catalog (counted as skipped),
        the same id enters in `en`, and the search in Portuguese for the word does not give it"""
        fake = self._fakes(CardGame.YUGIOH)[CardGame.YUGIOH]
        fake.ENGLISH = [_ygo_item(7490, f"{NAME} Magical Mallet"), _ygo_item(7491, f"{NAME} Mago")]
        fake.PORTUGUESE = [
            _ygo_item(7490, f"{NAME} Marreta Mágica\n}}}}", name_en=f"{NAME} Magical Mallet"),
            _ygo_item(7491, f"{NAME} Mago", name_en=f"{NAME} Mago"),
        ]

        with self.assertLogs("infrastructure.clients.card_results", "INFO") as logs:
            outcomes = self._sync(CardGame.YUGIOH)

        self.assertEqual(outcomes, {CardGame.YUGIOH: CatalogSyncOutcome.SYNCED})

        self.assertEqual(self._stored(CardGame.YUGIOH, "en"), ["7490", "7491"])
        self.assertEqual(self._stored(CardGame.YUGIOH, "pt"), ["7491"])
        self.assertEqual(sum("Skipped 1 yugioh cards" in line for line in logs.output), 1)
        self.assertEqual([c["apiId"] for c in self._search(CardGame.YUGIOH, f"{NAME} Marreta")], [])
        self.assertEqual(
            [(c["apiId"], c["name"]) for c in self._search(CardGame.YUGIOH, f"{NAME} Magical")],
            [("7490", f"{NAME} Magical Mallet")],
        )

    def test_a_source_that_repeats_one_card_is_no_catalog(self):
        """A floor of 10 and 30 copies of one card (under the ceiling of 40): the game fails
        because it came with one card, and nothing is recorded"""
        fake = self._fakes(CardGame.DIGIMON)[CardGame.DIGIMON]
        fake.WORLD = [_digimon_item("BT74-001", "Agumon")] * 30

        with mock.patch.dict(CATALOG_MIN_SIZE[CardGame.DIGIMON], {"en": 10}):
            with self.assertLogs("application.services.card_catalog_service", "ERROR") as logs:
                self.assertEqual(self._main("--force", "--game", "digimon"), 1)

        self.assertIn("came with 1 cards", "\n".join(logs.output))
        self.assertEqual(self._catalog(CardGame.DIGIMON), {})

    def test_a_source_that_goes_past_the_ceiling_fails_and_records_nothing(self):
        """A floor of 5 is a ceiling of 20: 100 different cards fail"""
        fake = self._fakes(CardGame.DIGIMON)[CardGame.DIGIMON]
        fake.WORLD = [_digimon_item(f"BT74-{i:03}", f"Mon {i:03}") for i in range(100)]

        with mock.patch.object(card_catalog_service, "CATALOG_CEILING_FACTOR", 4):
            with mock.patch.dict(CATALOG_MIN_SIZE[CardGame.DIGIMON], {"en": 5}):
                with self.assertLogs(
                    "application.services.card_catalog_service", "ERROR"
                ) as logs:
                    self.assertEqual(self._main("--force", "--game", "digimon"), 1)

        self.assertIn("more than 20 cards", "\n".join(logs.output))
        self.assertEqual(self._catalog(CardGame.DIGIMON), {})

    def test_a_portuguese_that_failed_does_not_download_the_english_again(self):
        """Yu-Gi-Oh!: Portuguese under its floor on day one; on day two the English is in date and
        only the Portuguese is asked of the API (0 requests for the 21 MB of English)"""
        fake = self._fakes(CardGame.YUGIOH)[CardGame.YUGIOH]
        fake.ENGLISH = [_ygo_item(7400 + i, f"{NAME} Card {i:03}") for i in range(5)]
        fake.PORTUGUESE = []

        with mock.patch.dict(CATALOG_MIN_SIZE[CardGame.YUGIOH], {"en": 2, "pt": 1}):
            with self.assertLogs("application.services.card_catalog_service", "ERROR"):
                self.assertEqual(self._main("--game", "yugioh"), 1)

            self.assertEqual(set(self._catalog(CardGame.YUGIOH)), {"en"})
            self.assertEqual(len(fake.calls), 2)
            fake.calls.clear()
            fake.PORTUGUESE = [_ygo_item(7401, f"{NAME} Cartão", name_en=f"{NAME} Card 001")]

            self.assertEqual(self._main("--game", "yugioh"), 0)

        self.assertEqual([call[1] for call in fake.calls], [{"language": "pt"}])
        self.assertEqual(set(self._catalog(CardGame.YUGIOH)), {"en", "pt"})

    @unittest.skipUnless(hasattr(signal, "setitimer"), "needs SIGALRM (Linux)")
    def test_a_game_that_takes_too_long_fails_and_its_lock_is_let_go(self):
        """A source that never answers in time: the job exits 1 in about the deadline and the
        advisory lock of the game is not in pg_locks"""
        fake = self._fakes(CardGame.DIGIMON)[CardGame.DIGIMON]
        original = fake.route

        def slow(url, params, kwargs):
            time.sleep(10)

            return original(url, params, kwargs)

        fake.route = slow

        with mock.patch.object(card_catalog_service, "CATALOG_GAME_DEADLINE_SECONDS", 1):
            with self.assertLogs("application.services.card_catalog_service", "ERROR") as logs:
                self.assertEqual(self._main("--force", "--game", "digimon"), 1)

        self.assertIn("TimeoutError", "\n".join(logs.output))
        self.assertEqual(
            _run("SELECT count(*) AS total FROM pg_locks WHERE locktype = 'advisory' "
                 "AND classid = 0 AND objid = 610007", fetch=True)[0]["total"],
            0,
        )


@unittest.skipUnless(HAS_CATALOG, "needs a live database with the card tables")
class TestTheRowsPutAsideSurviveAKilledRun(_Case):
    """Item 15"""

    def test_a_run_cut_short_gives_the_rows_back_at_the_start_of_the_next(self):
        """The rows are in a table of the database while a test runs; if that run dies before
        its cleanup, the next one finds the table and gives them back before putting aside again"""
        restore(BACKUP)  # the base class put them aside: give them back to build the scene
        _run(
            "INSERT INTO card_catalog (game, lang, synced_at, cards) "
            "VALUES ('magic', 'bp74', now(), 7)"
        )
        self.addCleanup(_run, "DELETE FROM card_catalog WHERE lang = 'bp74'")
        original = _run("SELECT game, lang, cards FROM card_catalog ORDER BY 1, 2", fetch=True)
        put_aside(BACKUP)

        self.assertEqual(
            _run("SELECT count(*) AS total FROM card_catalog", fetch=True)[0]["total"], 0
        )
        # The run dies here: no restore. The next run begins with put_aside again.
        put_aside(BACKUP)
        restore(BACKUP)

        after = _run("SELECT game, lang, cards FROM card_catalog ORDER BY 1, 2", fetch=True)
        self.assertEqual(after, original)
        self.assertIsNone(
            _run("SELECT to_regclass(%(n)s) AS found", {"n": BACKUP}, fetch=True)[0]["found"]
        )
        # The row of the scene goes before the last put aside, or the cleanup gives it back.
        _run("DELETE FROM card_catalog WHERE lang = 'bp74'")
        # setUp's cleanup gives back what it put aside: nothing is left to give.
        put_aside(BACKUP)

    def test_a_row_left_by_a_run_that_died_is_cleaned_by_the_next_setup(self):
        """The `bp74` row of the test above, left in the table and in the backup: the setUp of
        the next test removes it before putting the real rows aside"""
        _run(
            "INSERT INTO card_catalog (game, lang, synced_at, cards) "
            "VALUES ('magic', 'bp74', now(), 7)"
        )
        restore(BACKUP)
        put_aside(BACKUP)
        # A run starts: what _Case.setUp does.
        restore(BACKUP)
        _run("DELETE FROM card_catalog WHERE lang = 'bp74'")
        put_aside(BACKUP)

        self.assertEqual(
            _run("SELECT count(*) AS total FROM card_catalog WHERE lang = 'bp74'", fetch=True)[0][
                "total"
            ],
            0,
        )
        self.assertEqual(
            _run("SELECT count(*) AS total FROM " + BACKUP + " WHERE lang = 'bp74'", fetch=True)[
                0
            ]["total"],
            0,
        )


class _Stream:
    """A client whose catalog is the lots it is given, for a test that needs no HTTP at all."""

    def __init__(self, lots):
        self.lots = lots

    def iter_catalog(self, unused_lang="en"):
        """The lots, as a client yields them."""
        yield from self.lots


def _digimon_cards(prefix: str, count: int) -> list:
    """`count` Digimon cards of the `bp74zz` family, the ids `prefix` + number."""
    return [
        Card(
            game=CardGame.DIGIMON, lang="en", api_id=f"{prefix}{index}",
            name=f"{NAME} {prefix}{index}", image_url="https://x.example/c.jpg", type="T",
            set_name="S",
        )
        for index in range(count)
    ]


@unittest.skipUnless(HAS_CATALOG, "needs a live database with the card tables")
class TestEmenda4E2E(_Case):
    """Emenda 4: the name of Lorcana without case and quotes, the load refused by the ceiling that
    cleans what it created, the timeout of the session, and the import of Magic that reads the
    database before Scryfall"""

    def setUp(self):
        super().setUp()
        self.addCleanup(_run, "DELETE FROM saved_decklist WHERE name = 'bp74zz saved4'")
        _require_no_old_rows(self, CardGame.DIGIMON, "en")

    def test_lorcana_names_that_differ_in_case_or_in_quotes_are_one_card(self):
        """"Brave Little Tailor" has the Coconut print with quotes, and "Down in New Orleans" a
        promo spelled with a capital: the search shows one card each, the numbered set's, and the
        import of the name in any case takes it; the name with quotes is not a card"""
        fake = self._fakes(CardGame.LORCANA)[CardGame.LORCANA]
        tailor = {"name": "Mickey Mouse", "version": "Brave Little Tailor"}
        fake.RELEASED = {"1": "2023-08-18", "Coconut": "2026-07-28", "5": "2024-02-09",
                         "P1": "2023-08-18"}
        fake.SETS = {
            "1": [_lorcast_item("t1", collector_number="115", **tailor)],
            "Coconut": [
                _lorcast_item("tc", name="Mickey Mouse", version='"Brave Little Tailor"')
            ],
            "5": [_lorcast_item("n5", "Down in New Orleans", collector_number="100")],
            "P1": [_lorcast_item("n1", "Down In New Orleans", collector_number="1")],
        }

        self._sync(CardGame.LORCANA)

        self.assertEqual(self._stored(CardGame.LORCANA, "en"), ["bp74-ln5", "bp74-lt1"])
        self.assertEqual(
            [c["apiId"] for c in self._search(CardGame.LORCANA, f"{NAME} mickey")], ["bp74-lt1"]
        )
        imported = self._import_lorcana(f"1 {NAME} down in new orleans")
        quoted = self._import_lorcana(f'1 {NAME} Mickey Mouse - "Brave Little Tailor"')

        self.assertEqual([c["apiId"] for c in imported["cards"]], ["bp74-ln5"])
        self.assertEqual(quoted["cards"], [])

    def _import_lorcana(self, text: str) -> dict:
        """POST /cards/import of a Lorcana list as the seeded player, 200."""
        response = self.client.post(
            "/cards/import", json={"game": "lorcana", "text": text}, headers=self.player
        )
        self.assertEqual(response.status_code, 200, response.text)

        return response.json()

    def _run_refused_load(self, new_lots: list[int], citing: str = None) -> None:
        """A Digimon load of 100 cards that exist (stamped 40 days ago) and then lots of new ones
        until the ceiling (400) is passed. Raises nothing: the refusal is asserted."""
        _run(
            "INSERT INTO card (game, api_id, name, image_url, type, set_name, lang, fetched_at) "
            "SELECT 'digimon', 'bp74-keep' || i, 'bp74zz keep' || i, '', 'T', 'S', 'en', "
            "now() - interval '40 days' FROM generate_series(0, 99) AS i"
        )

        if citing:
            player = _run("SELECT id FROM player ORDER BY id LIMIT 1", fetch=True)[0]["id"]
            _run(
                "INSERT INTO saved_decklist (player_id, game, name, cards, created_at, updated_at)"
                " VALUES (%(p)s, 'digimon', 'bp74zz saved4', %(cards)s::jsonb, now(), now())",
                {"p": player, "cards": json.dumps(
                    [{"apiId": citing, "name": "x", "imageUrl": "", "section": "main", "qty": 1}]
                )},
            )

        lots = [_digimon_cards("bp74-keep", 100)]
        lots += [_digimon_cards(f"bp74-new{n}-", size) for n, size in enumerate(new_lots)]
        connection = DbUtils.connect()

        try:
            with mock.patch.dict(CATALOG_MIN_SIZE[CardGame.DIGIMON], {"en": 100}), \
                    mock.patch.object(card_catalog_service, "CATALOG_CEILING_FACTOR", 4):
                service = card_catalog_service.CardCatalogService(
                    repo=CardsRepository(connection), clients={CardGame.DIGIMON: _Stream(lots)}
                )

                with self.assertRaisesRegex(ValueError, "more than 400 cards"):
                    service.sync_game(CardGame.DIGIMON)
        finally:
            connection.close()

    def _digimon_rows(self) -> list:
        """The `bp74zz` Digimon English rows that are left."""
        return sorted(
            row["api_id"]
            for row in _run(
                "SELECT api_id FROM card WHERE game = 'digimon' AND lang = 'en' "
                "AND left(name, 6) = 'bp74zz'", fetch=True,
            )
        )

    def test_a_load_refused_by_the_ceiling_deletes_what_it_created_and_nothing_else(self):
        """100 rows that were there (and are stamped again by the load) and 300 new ones stored
        before the lot that passes the ceiling: the 300 are deleted, the 100 stay; a row of
        another game, and a new one that a saved decklist cites, stay too"""
        _insert_card(CardGame.MAGIC, "bp74-other", f"{NAME} Other game", age_days=40)

        self._run_refused_load([150, 150, 100], citing="bp74-new0-7")

        self.assertEqual(
            self._digimon_rows(),
            sorted([f"bp74-keep{i}" for i in range(100)] + ["bp74-new0-7"]),
        )
        self.assertEqual(
            _run("SELECT count(*) AS total FROM card WHERE api_id = 'bp74-other'", fetch=True)[0][
                "total"
            ],
            1,
        )
        self.assertEqual(self._catalog(CardGame.DIGIMON).get("en"), None)

    def test_a_load_that_is_not_refused_keeps_every_card_it_created(self):
        """The cleaning is only for the refusal by the ceiling: a source that comes under it keeps
        what it brought"""
        _insert_card(CardGame.DIGIMON, "bp74-old", f"{NAME} old", age_days=1)
        connection = DbUtils.connect()

        try:
            with mock.patch.dict(CATALOG_MIN_SIZE[CardGame.DIGIMON], {"en": 100}):
                card_catalog_service.CardCatalogService(
                    repo=CardsRepository(connection),
                    clients={CardGame.DIGIMON: _Stream([_digimon_cards("bp74-new", 150)])},
                ).sync_game(CardGame.DIGIMON)
        finally:
            connection.close()

        self.assertEqual(len(self._digimon_rows()), 151)

    def test_a_table_held_by_another_session_ends_the_game_in_failed_and_frees_its_lock(self):
        """`card` locked for 3 s, the timeout of the session at 300 ms: Digimon is FAILED in under
        2 s, and the advisory lock of the game is let go"""
        self._fakes(CardGame.DIGIMON)
        holding, release = threading.Event(), threading.Event()

        def hold():
            connection = DbUtils.connect()

            try:
                with connection.cursor() as cur:
                    cur.execute("LOCK TABLE card IN ACCESS EXCLUSIVE MODE")
                    holding.set()
                    release.wait(3)
            finally:
                connection.rollback()
                connection.close()

        holder = threading.Thread(target=hold)
        holder.start()
        self.addCleanup(holder.join)
        self.addCleanup(release.set)
        self.assertTrue(holding.wait(5))
        started = time.monotonic()

        with mock.patch.object(cards_repository, "CATALOG_STATEMENT_TIMEOUT_MS", 300):
            with self.assertLogs("infrastructure.repositories.cards_repository", "ERROR"):
                outcomes = self._sync(CardGame.DIGIMON)

        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(outcomes, {CardGame.DIGIMON: CatalogSyncOutcome.FAILED})
        release.set()
        holder.join()
        held = _run(
            "SELECT count(*) AS total FROM pg_locks WHERE locktype = 'advisory' AND objid = 610007",
            fetch=True,
        )[0]["total"]
        self.assertEqual(held, 0)

    def test_the_import_of_an_english_name_of_magic_never_asks_scryfall(self):
        """The catalog holds the English cards: "bp74zz Bolt" is found with no call, even cold;
        the same line in Portuguese is asked once, in Portuguese, and the card is the
        Portuguese print"""
        fake = self._fakes(CardGame.MAGIC)[CardGame.MAGIC]
        fake.PORTUGUESE = [
            _magic_item("5", "Raio", lang="pt", printed_name=f"{NAME} Raio", id="bp74-mp5")
        ]
        self._sync(CardGame.MAGIC)
        fake.calls.clear()

        english = self._import_magic(f"2 {NAME} Bolt")

        self.assertEqual([(c["apiId"], c["qty"]) for c in english["cards"]], [("bp74-m1", 2)])
        self.assertEqual(fake.calls, [])

        portuguese = self._import_magic(f"1 {NAME} Raio")

        self.assertEqual([c["apiId"] for c in portuguese["cards"]], ["bp74-mp5"])
        self.assertEqual([c[1]["q"] for c in fake.calls], [f"lang:pt {NAME} raio"])

    def _import_magic(self, text: str) -> dict:
        """POST /cards/import of a Magic list as the seeded player, 200."""
        response = self.client.post(
            "/cards/import", json={"game": "magic", "text": text}, headers=self.player
        )
        self.assertEqual(response.status_code, 200, response.text)

        return response.json()
