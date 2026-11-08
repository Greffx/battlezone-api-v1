"""
@module e2e.test_card_catalogs_hardening_e2e

End-to-end of BP-74, Emenda 2, against the real database: one line a name in Magic and Lorcana,
the cards the source no longer has, the promo with no picture, the card the database cannot hold,
the cards counted by id, the ceiling, the languages that are due, and the rows put aside by the
other tests of the catalog.

Same fakes as `test_card_catalogs_all_games_e2e.py`: no test reaches a card API. Every card it
writes has a name that starts with `bp74zz` and is deleted by that literal prefix.
"""

import json
import signal
import time
import unittest
from datetime import timedelta
from unittest import mock

from application.domain.enums.card_game import CardGame
from application.domain.enums.catalog_sync_outcome import CatalogSyncOutcome
from application.services import card_catalog_service
from application.services.card_catalog_service import CATALOG_MIN_SIZE
from infrastructure.db.queries.card_queries import DELETE_STALE_CARDS
from jobs import sync_card_catalogs
from utils import datetime_utils
from utils.sql_db_utils import DbUtils

from tests.e2e.catalog_support import put_aside, restore
from tests.e2e.test_card_catalogs_all_games_e2e import (
    BACKUP,
    HAS_CATALOG,
    NAME,
    _Case,
    _digimon_item,
    _lorcast_item,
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

    def test_lorcana_shows_a_name_once_and_the_import_takes_the_print_it_always_took(self):
        """"Elsa - Snow Queen" in four prints (three with a picture, one without, other sets):
        the search has the name once; the import takes the first of the prints that have a
        picture, as it did with the four lines visible"""
        fake = self._fakes(CardGame.LORCANA)[CardGame.LORCANA]
        fake.SETS = {
            "1": [
                _lorcast_item("4", "Elsa", version="Snow Queen"),
                _lorcast_item("2", "Elsa", version="Snow Queen", image_uris=None),
            ],
            "2": [
                _lorcast_item("1", "Elsa", version="Snow Queen"),
                _lorcast_item("3", "Elsa", version="Snow Queen"),
                _lorcast_item("5", "Elsa", version="Concerned Sister"),
            ],
        }
        with mock.patch.dict(CATALOG_MIN_SIZE[CardGame.LORCANA], {"en": 5}):
            self._sync(CardGame.LORCANA)

        found = self._search(CardGame.LORCANA, f"{NAME} elsa")
        imported = self.client.post(
            "/cards/import",
            json={"game": "lorcana", "text": f"2 {NAME} Elsa - Snow Queen"},
            headers=self.player,
        )

        self.assertEqual(
            sorted(card["name"] for card in found),
            [f"{NAME} Elsa - Concerned Sister", f"{NAME} Elsa - Snow Queen"],
        )
        self.assertEqual(
            [card["apiId"] for card in found if card["name"].endswith("Snow Queen")], ["bp74-l1"]
        )
        self.assertEqual(
            [(card["apiId"], card["qty"]) for card in imported.json()["cards"]], [("bp74-l1", 2)]
        )
        self.assertEqual(self._stored(CardGame.LORCANA, "en").count("bp74-l2"), 1)


@unittest.skipUnless(HAS_CATALOG, "needs a live database with the card tables")
class TestStaleCardsE2E(_Case):
    """Item 4: the six situations, in one database"""

    def setUp(self):
        super().setUp()
        self.addCleanup(self._clean_decklists)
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
        """The plan has the ids of the decklists as one hashed set (a CTE or a hashed subplan),
        and the delete of 500 old rows takes well under 2 seconds"""
        _run(
            "INSERT INTO card (game, api_id, name, image_url, type, set_name, lang, fetched_at) "
            "SELECT 'lorcana', 'bp74-bulk' || i, 'bp74zz Bulk ' || i, '', 'T', 'S', 'en', "
            "now() - interval '40 days' FROM generate_series(1, 500) AS i"
        )
        connection = DbUtils.connect()

        try:
            with connection.cursor() as cur:
                params = {"game": "lorcana", "lang": "en", "before": datetime_utils.now()}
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
        # The ids of the decklists are one hashed set, built once (SubPlan 1), and not a query
        # for each row of card.
        self.assertIn("hashed SubPlan 1", plan)
        self.assertEqual(plan.count("SubPlan 1"), 2)
        self.assertNotIn("SubPlan 2", plan)
        self.assertEqual(plan.count("Seq Scan on decklist"), 1)
        self.assertEqual(plan.count("Seq Scan on saved_decklist"), 1)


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
        self.assertEqual(sum("cannot hold" in line for line in logs.output), 3)
        self.assertEqual(self._catalog(CardGame.YUGIOH), {"en": 197, "pt": 1})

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
        # setUp's cleanup gives back what it put aside: nothing is left to give.
        put_aside(BACKUP)
