"""
@module e2e.test_card_catalog_e2e

End-to-end of BP-61 against the real database: the Pokémon catalog job, the
search answered by it, the term without accent and the longer term answered by
a shorter one.

No test reaches a card API. TCGdex is a fake behind the `requests` session of
the real client (a few collections, the GraphQL and the REST lists), and the
others are patched to a canned answer or to fail, where the route must not call
them.

Everything it writes starts with `bp61-` and is deleted by that literal prefix,
listed before it goes. The `card_catalog` rows of the database are put aside
and given back. Skips when there is no Postgres or no changeSet 050.
"""

import gc
import re
import unittest
from datetime import date, timedelta
from unittest import TestCase
from unittest.mock import MagicMock, patch

import requests
from fastapi.testclient import TestClient

from application.domain.enums.card_game import CardGame
from application.domain.enums.catalog_sync_outcome import CatalogSyncOutcome
from application.domain.models.card import Card
from application.services import card_catalog_service
from application.services.card_catalog_service import CATALOG_MIN_SIZE, CardCatalogService
from infrastructure.clients.tcgdex_client import CATALOG_PAGE, TcgdexClient
from infrastructure.repositories.cards_repository import CardsRepository
from jobs import sync_card_catalogs
from main import app
from utils import datetime_utils
from utils.sql_db_utils import DbUtils

from tests.e2e.catalog_support import put_aside, restore
from tests.e2e.e2e_support import PLAYER_EMAIL, auth_header, table_exists

PREFIX = "bp61-"
BACKUP = "card_catalog_bak_e2e_pokemon"
# A term that is to be stored as complete has only letters, digits and spaces, so the
# searches of the reuse tests start with "bp61 " and not with the prefix of the ids.
TERM_PREFIXES = ("bp61-", "bp61 ")


def _has_changeset_050() -> bool:
    """Whether card_search has the column of changeSet 050."""
    if not (table_exists("card_search") and table_exists("card_catalog")):
        return False

    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                "SELECT 1 AS found FROM information_schema.columns "
                "WHERE table_name = 'card_search' AND column_name = 'complete'"
            )

            return cur.fetchone() is not None
    finally:
        connection.close()


HAS_CATALOG = _has_changeset_050()

TCGDEX = "infrastructure.clients.tcgdex_client._SESSION"
LORCAST_GET = "infrastructure.clients.lorcast_client.requests.get"
RIFTCODEX_GET = "infrastructure.clients.riftcodex_client.requests.get"
SCRYFALL_GET = "infrastructure.clients.scryfall_client.requests.get"
YGO_GET = "infrastructure.clients.ygoprodeck_client.requests.get"
OPTCG_GET = "infrastructure.clients.optcg_client.requests.get"

FIRST = {"id": "bp61-s1", "name": "bp61 First"}
POCKET = {"id": "bp61-pocket", "name": "bp61 Pocket"}
EN_CARDS = [
    {"id": "bp61-s1-1", "name": "bp61-Pikachu", "category": "Pokemon", "regulationMark": "G",
     "image": "https://assets.tcgdex.net/en/bp61/s1/1", "set": FIRST},
    {"id": "bp61-s1-2", "name": "Wild bp61-Pikachu", "category": "Pokemon",
     "image": "https://assets.tcgdex.net/en/bp61/s1/2", "set": FIRST},
    {"id": "bp61-s1-3", "name": "bp61-Pikachu V", "category": "Pokemon",
     "image": "https://assets.tcgdex.net/en/bp61/s1/3", "set": FIRST},
    {"id": "bp61-s1-4", "name": "bp61-Raichu", "category": "Pokemon",
     "image": "https://assets.tcgdex.net/en/bp61/s1/4", "set": FIRST},
    {"id": "bp61-s2-1", "name": "bp61-Pikachu Pocket", "category": "Pokemon",
     "image": "https://assets.tcgdex.net/en/tcgp/bp61/1", "set": POCKET},
    {"id": "bp61-s2-2", "name": "bp61-Pikachu Blank", "category": "Pokemon",
     "image": None, "set": {"id": "bp61-s2", "name": "bp61 Second"}},
    {"id": "bp61-p-1", "name": "bp61-Pikachu Pocket Blank", "category": "Pokemon",
     "image": None, "set": {"id": "bp61-pocket", "name": "bp61 Pocket Edition"}},
]
# The day each edition of the fake came out, as the GraphQL of the editions says it; the
# edition `bp61-s2` has none.
EDITIONS = {
    "bp61-s1": "2024-11-08",
    "bp61-s2": None,
    "bp61-set": "2020-02-07",
    "bp61-pocket": "2024-10-30",
}
# What TCGdex says is Pocket: the cards of these editions are out, picture or not.
POCKET_SERIE = {"id": "tcgp", "sets": [{"id": "bp61-pocket"}]}
PT_CARDS = [
    {"id": "bp61-s1-1", "localId": "1", "name": "bp61-Pikachu PT",
     "image": "https://assets.tcgdex.net/pt/bp61/s1/1"},
    {"id": "bp61-s1-3", "localId": "3", "name": "bp61-Pikachu V PT"},
    {"id": "bp61-s2-1", "localId": "1", "name": "bp61-Pikachu Pocket PT",
     "image": "https://assets.tcgdex.net/pt/tcgp/bp61/1"},
]


def _json(body, status: int = 200) -> MagicMock:
    """A requests response."""
    response = MagicMock()
    response.status_code = status
    response.json.return_value = body

    if status >= 400:
        response.raise_for_status.side_effect = requests.HTTPError(str(status))
    else:
        response.raise_for_status.return_value = None

    return response


class FakeTcgdex:
    """The TCGdex of a few collections, as the real client talks to it.

    It answers the three GraphQL queries of the client (the search by name, the
    English twins by id and a page of the catalog) and the REST list of
    Portuguese, and counts the requests. `on_request` runs before each one, to
    look at the database in the middle of the HTTP.
    """

    def __init__(
        self,
        on_request=None,
        *,
        fail_in_portuguese: bool = False,
        empty: bool = False,
        english=None,
        portuguese=None,
        editions="ok",
    ):
        self.editions = editions
        self.empty = empty
        self.english = EN_CARDS if english is None else english
        self.portuguese = PT_CARDS if portuguese is None else portuguese
        self.requests = []
        self.on_request = on_request
        self.fail_in_portuguese = fail_in_portuguese

    def post(self, url, json=None, **_):  # pylint: disable=redefined-outer-name
        """The GraphQL endpoint."""
        self._record("POST", url)
        variables = (json or {}).get("variables") or {}
        query = json["query"]

        if query.strip().startswith("{ sets"):
            if self.editions == "404":
                return _json({}, 404)

            return _json(
                {"data": {"sets": [] if self.editions == "empty" else [
                    {"id": key, "releaseDate": day} for key, day in EDITIONS.items()
                ]}}
            )

        if "page" in variables:
            ordered = [] if self.empty else sorted(self.english, key=lambda card: card["id"])
            start = (variables["page"] - 1) * variables["size"]

            return _json({"data": {"cards": ordered[start : start + variables["size"]]}})

        if "name" in variables:
            term = variables["name"].lower()

            return _json(
                {"data": {"cards": [c for c in self.english if term in c["name"].lower()]}}
            )

        ids = re.findall(r'c(\d+): card\(id: "([^"]+)"\)', query)
        by_id = {card["id"]: card for card in self.english}

        return _json({"data": {f"c{index}": by_id.get(card_id) for index, card_id in ids}})

    def get(self, url, params=None, **_):
        """The REST lists."""
        self._record("GET", url)

        if url.endswith("/en/series/tcgp"):
            return _json(POCKET_SERIE)

        if self.fail_in_portuguese:
            raise requests.ConnectionError("TCGdex went away")

        if not url.endswith("/pt/cards"):
            raise AssertionError(f"unexpected {url}")

        term = ((params or {}).get("name") or "").lower()

        return _json(
            [] if self.empty else [c for c in self.portuguese if term in c["name"].lower()]
        )

    def _record(self, method: str, url: str) -> None:
        """Count the request and let the test look at the database."""
        self.requests.append((method, url))

        if self.on_request:
            self.on_request()

    def installed(self):
        """Patches that route the real client's session here."""
        return (
            patch(f"{TCGDEX}.post", side_effect=self.post),
            patch(f"{TCGDEX}.get", side_effect=self.get),
        )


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
    """Delete what the tests wrote, by the literal prefix, listing it first."""
    for table, column, prefix in (
        ("card", "api_id", PREFIX),
        ("card_search", "term", TERM_PREFIXES[0]),
        ("card_search", "term", TERM_PREFIXES[1]),
    ):
        rows = _run(
            f"SELECT game, {column} AS key, count(*) AS total FROM {table} "
            f"WHERE left({column}, 5) = %(prefix)s GROUP BY game, {column} ORDER BY 1, 2",
            {"prefix": prefix},
            fetch=True,
        )
        listed = [(row["game"], row["key"], row["total"]) for row in rows]
        print(f"bp61 cleanup, {table}: {listed}")
        _run(f"DELETE FROM {table} WHERE left({column}, 5) = %(prefix)s", {"prefix": prefix})
    _run("DELETE FROM card_catalog WHERE left(lang, 4) = 'bp61'")


def _count(sql: str, params: dict = None) -> int:
    """A COUNT(*) AS total query."""
    return _run(sql, params, fetch=True)[0]["total"]


def _backend_state(pid: int) -> str:
    """What pg_stat_activity says of a backend."""
    rows = _run(
        "SELECT state FROM pg_stat_activity WHERE pid = %(pid)s", {"pid": pid}, fetch=True
    )

    return rows[0]["state"] if rows else "gone"


class _CatalogCase(TestCase):
    """The setup every test of the module shares: no catalog, no leftovers."""

    def setUp(self):
        self.addCleanup(gc.collect)
        self.client = TestClient(app)
        self.player = auth_header(PLAYER_EMAIL)
        _purge()
        self.addCleanup(_purge)
        self._put_the_catalog_aside()
        # A catalog of a few cards stands for the real one; the floor is for its own tests.
        floors = patch.dict(CATALOG_MIN_SIZE[CardGame.POKEMON], {"en": 1, "pt": 1})
        floors.start()
        self.addCleanup(floors.stop)
        ceiling = patch.object(card_catalog_service, "CATALOG_CEILING_FACTOR", 1000)
        ceiling.start()
        self.addCleanup(ceiling.stop)

    def _put_the_catalog_aside(self) -> None:
        """Take every catalog row out, of every game (a database with the catalogs of the seven
        games loaded changes what a search does for a game that goes to the API), to a table of
        the database (a run killed in the middle gives them back at the start of the next), and
        give them back at the end."""
        print("bp61 catalog put aside:", put_aside(BACKUP))
        self.addCleanup(restore, BACKUP, "TRUE")

    def _search(self, game: str, term: str):
        """GET /cards/search as the seeded player."""
        return self.client.get(
            "/cards/search", params={"game": game, "q": term}, headers=self.player
        )

    def _sync(self, fake: FakeTcgdex, *, force: bool = True) -> CatalogSyncOutcome:
        """Run the job once on its own connection, which it closes."""
        connection = DbUtils.connect()
        post, get = fake.installed()

        try:
            with post, get:
                return CardCatalogService(
                    repo=CardsRepository(connection), clients={CardGame.POKEMON: TcgdexClient()}
                ).sync_game(CardGame.POKEMON, force=force)
        finally:
            connection.close()


@unittest.skipUnless(HAS_CATALOG, "needs a live database with changeSet 050 applied")
class TestCatalogJobE2E(_CatalogCase):
    """CardCatalogService against Postgres"""

    def _stored(self, lang: str) -> list:
        """The bp61 Pokémon cards of a language, by id."""
        return _run(
            "SELECT api_id, name, name_en, image_url, type, set_name FROM card "
            "WHERE game = 'pokemon' AND lang = %(lang)s AND left(api_id, 5) = %(prefix)s "
            "ORDER BY api_id",
            {"lang": lang, "prefix": PREFIX},
            fetch=True,
        )

    def _catalog(self) -> dict:
        """The card_catalog rows of Pokémon: cards by language."""
        return {
            row["lang"]: row["cards"]
            for row in _run(
                "SELECT lang, cards FROM card_catalog WHERE game = 'pokemon'", fetch=True
            )
        }

    def test_it_writes_both_tables_and_is_idempotent(self):
        """Two runs: the same cards, no duplicate, the same counts. The Pocket card
        and the card with no picture stay out; the Portuguese one is completed from
        the English"""
        fake = FakeTcgdex()

        self.assertEqual(self._sync(fake), CatalogSyncOutcome.SYNCED)
        first = (self._stored("en"), self._stored("pt"), self._catalog())
        self.assertEqual(self._sync(fake), CatalogSyncOutcome.SYNCED)
        second = (self._stored("en"), self._stored("pt"), self._catalog())

        self.assertEqual(first, second)
        english, portuguese, catalog = first
        self.assertEqual(
            [c["api_id"] for c in english],
            ["bp61-s1-1", "bp61-s1-2", "bp61-s1-3", "bp61-s1-4", "bp61-s2-2"],
        )
        self.assertEqual([c["api_id"] for c in portuguese], ["bp61-s1-1", "bp61-s1-3"])
        self.assertEqual(
            portuguese[0],
            {
                "api_id": "bp61-s1-1",
                "name": "bp61-Pikachu PT",
                "name_en": "bp61-Pikachu",
                "image_url": "https://assets.tcgdex.net/pt/bp61/s1/1/low.webp",
                "type": "Pokemon",
                "set_name": "bp61 First",
            },
        )
        # No Portuguese picture: the English one fills it in.
        self.assertEqual(
            portuguese[1]["image_url"], "https://assets.tcgdex.net/en/bp61/s1/3/low.webp"
        )
        # The cards each sync stored, the same after two runs.
        self.assertEqual(catalog, {"en": 5, "pt": 2})

    def test_the_regulation_mark_is_stored_in_both_languages_and_a_reload_keeps_it(self):
        """The letter comes with the card (and to the Portuguese one from its twin), null
        for a card with none; the same cards again with no mark keep the stored one"""
        self._sync(FakeTcgdex())

        def marks():
            rows = _run(
                "SELECT lang, api_id, regulation_mark FROM card WHERE game = 'pokemon' "
                "AND left(api_id, 5) = 'bp61-' AND api_id IN ('bp61-s1-1', 'bp61-s1-2') "
                "ORDER BY lang, api_id", fetch=True,
            )

            return [(r["lang"], r["api_id"], r["regulation_mark"]) for r in rows]

        expected = [("en", "bp61-s1-1", "G"), ("en", "bp61-s1-2", None), ("pt", "bp61-s1-1", "G")]
        self.assertEqual(marks(), expected)

        # What the import weighs comes back from the query by name: the mark and the day.
        repo = CardsRepository(DbUtils.connect())
        self.addCleanup(repo._conn.close)  # pylint: disable=protected-access
        listed = {
            card.api_id: card
            for card in repo.list_by_name(CardGame.POKEMON, "bp61-pikachu", "en")
        }
        self.assertEqual(
            (listed["bp61-s1-1"].regulation_mark, str(listed["bp61-s1-1"].released_on)),
            ("G", "2024-11-08"),
        )
        self.assertIsNone(listed["bp61-s1-2"].regulation_mark)

        no_mark = [{**card, "regulationMark": None} for card in EN_CARDS]
        self._sync(FakeTcgdex(english=no_mark))

        self.assertEqual(marks(), expected)

    def test_a_mark_that_is_not_one_letter_is_stored_as_null_and_the_job_exits_with_0(self):
        """"ABCDEFG" (it would not fit the column) and "None" are no mark and no card is lost;
        "h" is the H; the job answers 0 and records both languages"""
        marked = [
            {**card, "regulationMark": mark}
            for card, mark in zip(EN_CARDS[:4], ("ABCDEFG", "None", "h", None))
        ]
        post, get = FakeTcgdex(english=marked).installed()
        self.enterContext(patch("jobs.sync_card_catalogs.logging.basicConfig"))

        with post, get:
            self.assertEqual(sync_card_catalogs.main(["--force", "--game", "pokemon"]), 0)

        rows = _run(
            "SELECT api_id, regulation_mark FROM card WHERE game = 'pokemon' AND lang = 'en' "
            "AND left(api_id, 5) = 'bp61-' ORDER BY api_id", fetch=True,
        )
        self.assertEqual(
            [(r["api_id"], r["regulation_mark"]) for r in rows],
            [("bp61-s1-1", None), ("bp61-s1-2", None), ("bp61-s1-3", "H"), ("bp61-s1-4", None)],
        )
        self.assertEqual(set(self._catalog()), {"en", "pt"})

    def test_the_day_of_the_edition_is_stored_and_the_failing_editions_stop_the_run(self):
        """released_on is the day of the edition, in both languages (the Portuguese card
        takes it from its English twin), null for an edition with none; with the editions
        failing, answering 404 or nothing, the run fails before it writes a card and
        records nothing"""
        self._sync(FakeTcgdex())
        rows = _run(
            "SELECT lang, api_id, released_on FROM card WHERE game = 'pokemon' "
            "AND left(api_id, 5) = 'bp61-' ORDER BY lang, api_id", fetch=True,
        )

        self.assertEqual(
            [(r["lang"], r["api_id"], str(r["released_on"])) for r in rows],
            [("en", "bp61-s1-1", "2024-11-08"), ("en", "bp61-s1-2", "2024-11-08"),
             ("en", "bp61-s1-3", "2024-11-08"), ("en", "bp61-s1-4", "2024-11-08"),
             ("en", "bp61-s2-2", "None"),
             ("pt", "bp61-s1-1", "2024-11-08"), ("pt", "bp61-s1-3", "2024-11-08")],
        )
        _run("DELETE FROM card WHERE left(api_id, 5) = 'bp61-'")
        _run("DELETE FROM card_catalog WHERE game = 'pokemon'")

        for editions in ("404", "empty"):
            with self.subTest(editions=editions):
                with self.assertRaises((requests.HTTPError, ValueError)):
                    self._sync(FakeTcgdex(editions=editions))

                self.assertEqual(self._catalog(), {})
                self.assertEqual(self._stored("en"), [])

    def test_a_first_load_of_30_cards_is_refused_by_the_floor(self):
        """Nothing stored before, 30 cards: exit 1 and no card_catalog row; the cards that
        came stay (the writes are upserts)"""
        post, get = FakeTcgdex().installed()
        self.enterContext(patch("jobs.sync_card_catalogs.logging.basicConfig"))

        with post, get, patch.dict(CATALOG_MIN_SIZE[CardGame.POKEMON], {"en": 10_000, "pt": 5_000}):
            with self.assertLogs("application.services.card_catalog_service", "ERROR"):
                self.assertEqual(sync_card_catalogs.main(["--force", "--game", "pokemon"]), 1)

        self.assertEqual(self._catalog(), {})

    def test_a_load_with_no_pictures_never_wipes_the_good_ones(self):
        """The same cards again with an empty address and no day keep the picture and
        the day; a new picture replaces the old; a card with none gets one"""
        repo = CardsRepository(DbUtils.connect())
        self.addCleanup(repo._conn.close)  # pylint: disable=protected-access
        moment = datetime_utils.now()

        def card(api_id, image, day, name="bp61 Carta", mark=None):
            return Card(
                game=CardGame.POKEMON, api_id=api_id, name=name, image_url=image, type="Pokemon",
                set_name="bp61", released_on=day, regulation_mark=mark,
            )

        def read():
            rows = _run(
                "SELECT api_id, name, image_url, released_on, regulation_mark FROM card "
                "WHERE game = 'pokemon' AND left(api_id, 5) = 'bp61-' ORDER BY api_id",
                fetch=True,
            )

            return {
                r["api_id"]: (
                    r["name"], r["image_url"], str(r["released_on"]), r["regulation_mark"]
                )
                for r in rows
            }

        good = "https://assets.tcgdex.net/en/bp61/u/1/low.webp"
        newer = "https://assets.tcgdex.net/en/bp61/u/2/low.webp"
        day = date(2024, 11, 8)
        repo.save_cards(
            CardGame.POKEMON,
            [
                card("bp61-u-1", good, day, mark="G"),
                card("bp61-u-2", good, day, mark="G"),
                card("bp61-u-3", "", None),
            ],
            fetched_at=moment,
        )

        repo.save_cards(
            CardGame.POKEMON,
            [
                card("bp61-u-1", "", None, name="bp61 Carta nova"),
                card("bp61-u-2", newer, date(2025, 1, 1), mark="J"),
                card("bp61-u-3", good, day, mark="H"),
            ],
            fetched_at=moment,
        )

        self.assertEqual(
            read(),
            {
                "bp61-u-1": ("bp61 Carta nova", good, "2024-11-08", "G"),
                "bp61-u-2": ("bp61 Carta", newer, "2025-01-01", "J"),
                "bp61-u-3": ("bp61 Carta", good, "2024-11-08", "H"),
            },
        )

    def test_the_run_uses_few_requests(self):
        """The editions of Pocket, the days of the editions, one GraphQL page for English
        and the empty one that ends it, and one REST list for Portuguese: 6 requests"""
        fake = FakeTcgdex()

        self._sync(fake)

        self.assertEqual(
            fake.requests,
            [("GET", "https://api.tcgdex.net/v2/en/series/tcgp"),
             ("POST", "https://api.tcgdex.net/v2/graphql"),
             ("POST", "https://api.tcgdex.net/v2/graphql"),
             ("POST", "https://api.tcgdex.net/v2/graphql"),
             ("GET", "https://api.tcgdex.net/v2/pt/cards")],
        )
        self.assertLess(len(EN_CARDS), CATALOG_PAGE)

    def test_no_connection_is_left_idle_in_transaction(self):
        """In the middle of every HTTP call and after the run, the connection of
        the job is idle and not in a transaction"""
        connection = DbUtils.connect()
        with connection.cursor() as cur:
            cur.execute("SELECT pg_backend_pid() AS pid")
            pid = cur.fetchone()["pid"]
        connection.commit()
        states = []
        fake = FakeTcgdex(on_request=lambda: states.append(_backend_state(pid)))
        post, get = fake.installed()

        try:
            with post, get:
                CardCatalogService(
                    repo=CardsRepository(connection), clients={CardGame.POKEMON: TcgdexClient()}
                ).sync_game(CardGame.POKEMON, force=True)

            states.append(_backend_state(pid))
        finally:
            connection.close()

        # Five requests (the Pocket serie, the editions, two pages of English, one list of
        # Portuguese) and the end.
        self.assertEqual(states, ["idle"] * 6)

    def test_a_second_run_at_the_same_time_leaves_without_doing_anything(self):
        """While one connection holds the lock the other run leaves at once: no
        request, no card, no catalog row"""
        holder = CardsRepository(DbUtils.connect())
        self.assertTrue(holder.try_lock_catalog(CardGame.POKEMON))
        fake = FakeTcgdex()

        try:
            outcome = self._sync(fake)
        finally:
            holder.unlock_catalog(CardGame.POKEMON)
            holder._conn.close()  # pylint: disable=protected-access

        self.assertEqual(outcome, CatalogSyncOutcome.BUSY)
        self.assertEqual(fake.requests, [])
        self.assertEqual(self._stored("en"), [])
        self.assertEqual(self._catalog(), {})
        # Released: the next run goes through.
        self.assertEqual(self._sync(FakeTcgdex()), CatalogSyncOutcome.SYNCED)

    def test_a_failure_halfway_keeps_what_was_written_and_is_not_complete(self):
        """English stored and recorded, Portuguese down: the catalog has no
        Portuguese row, so it is not complete; the next run does all of it again"""
        with self.assertRaises(requests.ConnectionError):
            self._sync(FakeTcgdex(fail_in_portuguese=True))

        self.assertEqual(len(self._stored("en")), 5)
        self.assertEqual(set(self._catalog()), {"en"})
        self.assertEqual(self._stored("pt"), [])

        self.assertEqual(self._sync(FakeTcgdex()), CatalogSyncOutcome.SYNCED)
        self.assertEqual(set(self._catalog()), {"en", "pt"})
        self.assertEqual(len(self._stored("pt")), 2)

    def test_the_15_days_and_the_force(self):
        """A catalog of 14 days is left alone, one of 15 is downloaded again, and
        --force downloads a recent one"""
        self._sync(FakeTcgdex())
        fake = FakeTcgdex()

        for age, force, outcome in (
            (timedelta(days=15, minutes=-1), False, CatalogSyncOutcome.UP_TO_DATE),
            (timedelta(days=15), False, CatalogSyncOutcome.SYNCED),
            (timedelta(days=1), False, CatalogSyncOutcome.UP_TO_DATE),
            (timedelta(days=1), True, CatalogSyncOutcome.SYNCED),
        ):
            with self.subTest(age=age, force=force):
                # The Portuguese row has the age; the English one is a day old.
                for lang, synced in (("pt", age), ("en", timedelta(days=1))):
                    _run(
                        "UPDATE card_catalog SET synced_at = %(at)s "
                        "WHERE game = 'pokemon' AND lang = %(lang)s",
                        {"at": datetime_utils.now() - synced, "lang": lang},
                    )
                fake.requests.clear()

                self.assertEqual(self._sync(fake, force=force), outcome)
                self.assertEqual(bool(fake.requests), outcome == CatalogSyncOutcome.SYNCED)

    def test_an_empty_answer_is_not_recorded_and_the_old_catalog_stands(self):
        """TCGdex answering 200 with no card: exit 1 from the command line, no new
        row, and the record of the last good synchronization is not touched"""
        self._sync(FakeTcgdex())
        old = datetime_utils.now() - timedelta(days=20)
        _run("UPDATE card_catalog SET synced_at = %(at)s WHERE game = 'pokemon'", {"at": old})
        _run("UPDATE card_catalog SET cards = 20000 WHERE game = 'pokemon'")
        empty = FakeTcgdex(empty=True)
        post, get = empty.installed()
        self.enterContext(patch("jobs.sync_card_catalogs.logging.basicConfig"))

        with post, get, self.assertLogs("application.services.card_catalog_service", "ERROR"):
            self.assertEqual(sync_card_catalogs.main(["--game", "pokemon"]), 1)

        rows = _run("SELECT lang, cards, synced_at FROM card_catalog ORDER BY lang", fetch=True)
        self.assertEqual(
            [(r["lang"], r["cards"], r["synced_at"]) for r in rows],
            [("en", 20000, old), ("pt", 20000, old)],
        )

    def test_marking_a_language_again_updates_the_row_of_that_game_only(self):
        """The upsert of card_catalog on the real table: the second mark moves
        synced_at and cards, keeps one row, and another game's row is another row
        that the reads of this game do not see"""
        repo = CardsRepository(DbUtils.connect())
        self.addCleanup(repo._conn.close)  # pylint: disable=protected-access
        first = datetime_utils.now() - timedelta(days=20)
        second = datetime_utils.now()

        repo.mark_catalog_synced(CardGame.POKEMON, "bp61", 10, synced_at=first)
        self.assertEqual(repo.get_catalog(CardGame.POKEMON), {"bp61": first})
        repo.mark_catalog_synced(CardGame.POKEMON, "bp61", 25, synced_at=second)
        repo.mark_catalog_synced(CardGame.LORCANA, "bp61b", 7, synced_at=first)

        self.assertEqual(repo.get_catalog(CardGame.POKEMON), {"bp61": second})
        self.assertEqual(repo.get_catalog_sizes(CardGame.POKEMON), {"bp61": 25})
        # The sizes cover every language of the game, Portuguese too.
        repo.mark_catalog_synced(CardGame.POKEMON, "pt", 33, synced_at=second)
        repo.mark_catalog_synced(CardGame.POKEMON, "en", 44, synced_at=second)
        self.assertEqual(
            repo.get_catalog_sizes(CardGame.POKEMON), {"bp61": 25, "en": 44, "pt": 33}
        )
        self.assertEqual(repo.get_catalog(CardGame.LORCANA), {"bp61b": first})
        self.assertEqual(repo.get_catalog_sizes(CardGame.LORCANA), {"bp61b": 7})
        self.assertEqual(
            _count("SELECT count(*) AS total FROM card_catalog WHERE left(lang, 4) = 'bp61'"), 2
        )

    def test_the_command_line_runs_it_and_a_busy_run_exits_with_1(self):
        """main() on its own connection: 0 when it synchronized, 1 when another run holds the
        lock (a run stuck, if it is the one of yesterday), and nothing is written then"""
        fake = FakeTcgdex()
        post, get = fake.installed()
        # The job sets up the logging of a process of its own: not in the test run.
        self.enterContext(patch("jobs.sync_card_catalogs.logging.basicConfig"))

        with post, get, self.assertLogs("jobs.sync_card_catalogs", "INFO"):
            self.assertEqual(sync_card_catalogs.main(["--force", "--game", "pokemon"]), 0)

        self.assertEqual(set(self._catalog()), {"en", "pt"})
        _run("DELETE FROM card_catalog WHERE game = 'pokemon'")
        holder = CardsRepository(DbUtils.connect())
        self.assertTrue(holder.try_lock_catalog(CardGame.POKEMON))
        fake.requests.clear()

        try:
            with post, get, self.assertLogs("jobs.sync_card_catalogs", "INFO"):
                self.assertEqual(sync_card_catalogs.main(["--force", "--game", "pokemon"]), 1)
        finally:
            holder.unlock_catalog(CardGame.POKEMON)
            holder._conn.close()  # pylint: disable=protected-access

        self.assertEqual(fake.requests, [])
        self.assertEqual(self._catalog(), {})


@unittest.skipUnless(HAS_CATALOG, "needs a live database with changeSet 050 applied")
class TestPokemonSearchE2E(_CatalogCase):
    """GET /cards/search?game=pokemon, from the API and from the catalog"""

    def test_the_catalog_answers_what_the_api_answered_without_a_request(self):
        """The same cards in the same order with the same fields, plus the card with no
        picture that the search of the API leaves out and the catalog keeps; the second
        time TCGdex is not called, and card_search is not written"""
        api = FakeTcgdex()
        post, get = api.installed()

        with post, get:
            from_api = self._search("pokemon", "bp61-pika")

        self.assertEqual(from_api.status_code, 200, from_api.text)
        self.assertTrue(api.requests)
        self.assertEqual(
            _count("SELECT count(*) AS total FROM card_search WHERE left(term, 5) = 'bp61-' "
                   "AND game = 'pokemon'"),
            2,
        )
        _run("DELETE FROM card_search WHERE left(term, 5) = 'bp61-'")
        self._sync(FakeTcgdex())

        with patch(f"{TCGDEX}.post", side_effect=AssertionError("TCGdex was called")), patch(
            f"{TCGDEX}.get", side_effect=AssertionError("TCGdex was called")
        ):
            from_catalog = self._search("pokemon", "BP61-PIKA ")

        self.assertEqual(from_catalog.status_code, 200, from_catalog.text)
        with_picture = [card for card in from_catalog.json() if card["imageUrl"]]
        self.assertEqual(with_picture, from_api.json())
        self.assertEqual(
            [(card["name"], card["imageUrl"] == "") for card in from_catalog.json()],
            [
                ("bp61-Pikachu PT", False),
                ("bp61-Pikachu Blank", True),
                ("bp61-Pikachu V PT", False),
                ("Wild bp61-Pikachu", False),
            ],
        )
        self.assertEqual(
            _count("SELECT count(*) AS total FROM card_search WHERE left(term, 5) = 'bp61-' "
                   "AND game = 'pokemon'"),
            0,
        )

    def test_the_import_of_a_name_does_not_call_the_api_either(self):
        """POST /cards/import finds the Portuguese name in the catalog"""
        self._sync(FakeTcgdex())

        with patch(f"{TCGDEX}.post", side_effect=AssertionError("TCGdex was called")), patch(
            f"{TCGDEX}.get", side_effect=AssertionError("TCGdex was called")
        ):
            response = self.client.post(
                "/cards/import",
                json={"game": "pokemon", "text": "3 bp61-Pikachu PT"},
                headers=self.player,
            )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            [(c["apiId"], c["qty"]) for c in response.json()["cards"]], [("bp61-s1-1", 3)]
        )

    def test_without_a_catalog_the_api_is_called_as_before(self):
        """A catalog in one language only is no catalog"""
        self._sync(FakeTcgdex())
        _run("DELETE FROM card_catalog WHERE game = 'pokemon' AND lang = 'pt'")
        api = FakeTcgdex()
        post, get = api.installed()

        with post, get:
            response = self._search("pokemon", "bp61-pika")

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(api.requests), 3)

    def test_a_catalog_of_40_days_still_answers_and_warns(self):
        """The job is not running, but the database is the last truth"""
        self._sync(FakeTcgdex())
        _run(
            "UPDATE card_catalog SET synced_at = %(at)s WHERE game = 'pokemon'",
            {"at": datetime_utils.now() - timedelta(days=40)},
        )

        with patch(f"{TCGDEX}.post", side_effect=AssertionError("TCGdex was called")), patch(
            f"{TCGDEX}.get", side_effect=AssertionError("TCGdex was called")
        ), self.assertLogs("application.services.cards_service", "WARNING") as logs:
            response = self._search("pokemon", "bp61-pika")

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(response.json()), 4)
        self.assertIn("last synchronized", logs.output[0])


def _lorcast(*cards: tuple) -> MagicMock:
    """A Lorcast answer with (id, name) cards."""
    return _json(
        {
            "results": [
                {
                    "id": api_id,
                    "name": name,
                    "version": None,
                    "type": ["Character"],
                    "set": {"name": "bp61 set"},
                    "image_uris": {"digital": {"small": f"https://cards.lorcast.io/{api_id}.avif"}},
                }
                for api_id, name in cards
            ]
        }
    )


def _scryfall(has_more: bool, *cards: tuple) -> MagicMock:
    """A Scryfall answer with (id, name) cards."""
    return _json(
        {
            "has_more": has_more,
            "data": [
                {
                    "id": api_id,
                    "name": name,
                    "type_line": "Instant",
                    "set_name": "bp61 set",
                    "image_uris": {"normal": f"https://cards.scryfall.io/{api_id}.jpg"},
                }
                for api_id, name in cards
            ],
        }
    )


@unittest.skipUnless(HAS_CATALOG, "needs a live database with changeSet 050 applied")
class TestTermReuseE2E(_CatalogCase):
    """Item 2 and 3: the term without accent, and the longer term"""

    def test_the_plain_term_after_the_accented_one_does_not_call_the_api(self):
        """Lorcana: bp61-relâmpago then bp61-relampago. The API is asked what was
        typed; one row, without the accent"""
        with patch(LORCAST_GET, return_value=_lorcast(("bp61-l-1", "bp61-Relâmpago"))) as api:
            first = self._search("lorcana", "bp61-relâmpago")
            second = self._search("lorcana", "bp61-relampago")

        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(second.json(), first.json())
        self.assertEqual(api.call_count, 1)
        self.assertEqual(api.call_args.kwargs["params"], {"q": "bp61-relâmpago"})
        self.assertEqual(
            [r["term"] for r in _run(
                "SELECT term FROM card_search WHERE game = 'lorcana' AND left(term, 5) = 'bp61-'",
                fetch=True,
            )],
            ["bp61-relampago"],
        )

    def test_a_game_that_keeps_the_accent_asks_twice(self):
        """Riftbound: two terms, two calls, two rows"""
        with patch(RIFTCODEX_GET, return_value=_json({"items": []})) as api:
            self._search("riftbound", "bp61-jínx")
            self._search("riftbound", "bp61-jinx")

        self.assertEqual(api.call_count, 2)
        self.assertEqual(
            _count("SELECT count(*) AS total FROM card_search WHERE game = 'riftbound' "
                   "AND left(term, 5) = 'bp61-'"),
            2,
        )

    def test_the_longer_term_after_a_complete_one_does_not_call_the_api(self):
        """Lorcana answers everything at once: "bp61 drag" complete, then "bp61 dragap"
        comes from the database with the cards that hold it, and writes no row"""
        cards = (("bp61-l-1", "bp61 Dragaporte"), ("bp61-l-2", "bp61 Dragon Fire"))
        with patch(LORCAST_GET, return_value=_lorcast(*cards)) as api:
            self._search("lorcana", "bp61 drag")
            api.reset_mock()

            response = self._search("lorcana", "bp61 dragap")

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([c["name"] for c in response.json()], ["bp61 Dragaporte"])
        api.assert_not_called()
        self.assertEqual(
            [r["complete"] for r in _run(
                "SELECT term, complete FROM card_search WHERE game = 'lorcana' "
                "AND left(term, 5) = 'bp61 ' ORDER BY term",
                fetch=True,
            )],
            [True],
        )

    def test_the_longer_term_after_a_cut_one_calls_the_api(self):
        """Magic, where Scryfall says there is another page: bp61-drag is not complete"""
        cut = _scryfall(True, ("bp61-m-1", "bp61 Dragaporte"))

        with patch(SCRYFALL_GET, return_value=cut) as api:
            self._search("magic", "bp61 drag")
            api.reset_mock()

            self._search("magic", "bp61 dragap")

        self.assertGreaterEqual(api.call_count, 1)
        self.assertEqual(
            {r["complete"] for r in _run(
                "SELECT complete FROM card_search WHERE game = 'magic' AND left(term, 5) = 'bp61 '",
                fetch=True,
            )},
            {False},
        )

    def test_a_game_with_the_reuse_off_calls_the_api(self):
        """Riftbound, whatever the first search was"""
        with patch(RIFTCODEX_GET, return_value=_json({"items": []})) as api:
            self._search("riftbound", "bp61 drag")
            self._search("riftbound", "bp61 dragap")

        self.assertEqual(api.call_count, 2)

    def test_a_term_with_syntax_is_never_stored_as_complete(self):
        """Lorcast reads the loose dash of "mouse -" as a negation and finds nothing:
        the empty answer is stored, but not as complete, so "mouse - brave" asks the
        API and finds its 2 cards, where it would have answered [] for 30 days"""
        brave = (("bp61-l-1", "bp61 mouse - brave"), ("bp61-l-2", "bp61 mouse - brave too"))

        with patch(LORCAST_GET, return_value=_lorcast()) as api:
            self._search("lorcana", "bp61 mouse -")

        flags = {
            r["term"]: r["complete"]
            for r in _run(
                "SELECT term, complete FROM card_search WHERE game = 'lorcana' "
                "AND left(term, 5) = 'bp61 '",
                fetch=True,
            )
        }
        self.assertEqual(flags, {"bp61 mouse -": False})

        with patch(LORCAST_GET, return_value=_lorcast(*brave)) as api:
            response = self._search("lorcana", "bp61 mouse - brave")

        self.assertEqual(api.call_count, 1)
        self.assertEqual(
            [card["apiId"] for card in response.json()], ["bp61-l-1", "bp61-l-2"]
        )

        with patch(LORCAST_GET, return_value=_lorcast()):
            self._search("lorcana", "bp61 mouse")

        self.assertTrue(
            _run(
                "SELECT complete FROM card_search WHERE game = 'lorcana' "
                "AND term = 'bp61 mouse'",
                fetch=True,
            )[0]["complete"]
        )

    def _remember(self, game: str, term: str, lang: str) -> None:
        """A complete search of a term, made yesterday, for the reuse to find."""
        _run(
            "INSERT INTO card_search (game, term, lang, searched_at, complete) "
            "VALUES (%(game)s, %(term)s, %(lang)s, %(at)s, true)",
            {"game": game, "term": term, "lang": lang,
             "at": datetime_utils.now() - timedelta(days=1)},
        )

    def test_a_complete_search_in_one_language_does_not_serve_the_other(self):
        """Yu-Gi-Oh!: "bp61 drag" complete in English only. "bp61 dragap" is answered
        in English by the database and asked of the API in Portuguese, and the other
        way round"""
        for complete_in, asked in (("en", "pt"), ("pt", "en")):
            with self.subTest(complete_in=complete_in):
                _run("DELETE FROM card_search WHERE left(term, 5) = 'bp61 '")
                self._remember("yugioh", "bp61 drag", complete_in)

                with patch(YGO_GET, return_value=_json({}, 400)) as api:
                    response = self._search("yugioh", "bp61 dragap")

                self.assertEqual(response.status_code, 200, response.text)
                languages = [c.kwargs["params"].get("language", "en") for c in api.call_args_list]
                self.assertEqual(languages, [asked])

    def test_a_complete_search_of_one_game_does_not_serve_another(self):
        """"bp61 drag" complete in Lorcana answers "bp61 dragap" there from the
        database and calls the API of One Piece, which has its own"""
        self._remember("lorcana", "bp61 drag", "en")

        with patch(LORCAST_GET, side_effect=AssertionError("Lorcast was called")):
            self.assertEqual(self._search("lorcana", "bp61 dragap").status_code, 200)

        with patch(OPTCG_GET, return_value=_json([], 404)) as api:
            response = self._search("one_piece", "bp61 dragap")

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(api.call_count, 3)


@unittest.skipUnless(HAS_CATALOG, "needs a live database with changeSet 050 applied")
class TestShowMoreE2E(_CatalogCase):
    """GET /cards/search?offset=...: the pages of "show more" (BP-61, Emenda 4)"""

    def _page(self, game: str, term: str, offset: int):
        """One page of the search as the seeded player."""
        return self.client.get(
            "/cards/search", params={"game": game, "q": term, "offset": offset},
            headers=self.player,
        )

    def test_a_game_by_api_asks_for_the_first_page_only(self):
        """130 cards from Lorcast: the page 0 calls it once and stores them; the pages 60
        and 120 answer from the database with no call; together the 130, once each, in the
        order of the first page"""
        cards = tuple((f"bp61-l-{i:03}", f"bp61 Dragon {i:03}") for i in range(130))

        with patch(LORCAST_GET, return_value=_lorcast(*cards)) as api:
            first = self._page("lorcana", "bp61 dragon", 0)
            self.assertEqual(api.call_count, 1)

        with patch(LORCAST_GET, side_effect=AssertionError("Lorcast was called")):
            second = self._page("lorcana", "bp61 dragon", 60)
            third = self._page("lorcana", "bp61 dragon", 120)
            beyond = self._page("lorcana", "bp61 dragon", 180)

        for response in (first, second, third, beyond):
            self.assertEqual(response.status_code, 200, response.text)

        ids = [card["apiId"] for page in (first, second, third) for card in page.json()]
        self.assertEqual([len(page.json()) for page in (first, second, third)], [60, 60, 10])
        self.assertEqual(beyond.json(), [])
        self.assertEqual(ids, [cid for cid, _ in cards])

    def test_the_offset_out_of_range_is_a_422(self):
        """Over 600 or under 0, with the real validation and no search"""
        for offset in (601, -1):
            with self.subTest(offset=offset):
                self.assertEqual(self._page("lorcana", "bp61 dragon", offset).status_code, 422)

        self.assertEqual(self._page("lorcana", "bp61 dragon", 600).status_code, 200)


@unittest.skipUnless(HAS_CATALOG, "needs a live database with changeSet 050 applied")
class TestShowMoreOnTheCatalogE2E(TestCase):
    """"pikachu" in the catalog the job loaded: every page by the database alone"""

    def setUp(self):
        self.addCleanup(gc.collect)
        self.client = TestClient(app)
        self.player = auth_header(PLAYER_EMAIL)
        rows = _run("SELECT lang FROM card_catalog WHERE game = 'pokemon'", fetch=True)

        if {row["lang"] for row in rows} != {"en", "pt"}:
            self.skipTest("the Pokémon catalog is not loaded in this database")

    def test_the_pages_of_pikachu_are_every_card_once_with_no_call_to_tcgdex(self):
        """Offsets 0, 60, 120 and 180: pages of 60 and the rest, each card of the catalog
        whose name holds the term exactly once, nothing past the end"""
        expected = _count(
            "SELECT count(DISTINCT api_id) AS total FROM card WHERE game = 'pokemon' "
            "AND (lower(name) LIKE '%%pikachu%%' "
            "OR lower(coalesce(name_en, '')) LIKE '%%pikachu%%')"
        )
        pages = []

        with patch(f"{TCGDEX}.post", side_effect=AssertionError("TCGdex was called")), patch(
            f"{TCGDEX}.get", side_effect=AssertionError("TCGdex was called")
        ):
            for offset in (0, 60, 120, 180, 240, 600):
                response = self.client.get(
                    "/cards/search",
                    params={"game": "pokemon", "q": "pikachu", "offset": offset},
                    headers=self.player,
                )
                self.assertEqual(response.status_code, 200, response.text)
                pages.append(response.json())

        print("bp61 pikachu:", expected, [len(page) for page in pages])
        ids = [card["apiId"] for page in pages for card in page]
        self.assertGreater(expected, 180)
        self.assertEqual([len(page) for page in pages[:3]], [60, 60, 60])
        self.assertEqual(len(ids), expected)
        self.assertEqual(len(set(ids)), expected)
        self.assertEqual(pages[-1], [])
