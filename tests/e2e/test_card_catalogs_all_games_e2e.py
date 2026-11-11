"""
@module e2e.test_card_catalogs_all_games_e2e

End-to-end of BP-74 against the real database: the catalog job of the seven games, the search
and the import answered by it, and the places where the local search differs from the API.

No test reaches a card API. Each game has a fake behind the `requests.get` of its real client:
it serves the catalog the way the API does (a gzip stream, pages, lists, one answer) and the
search by name, and counts the calls. The real routes, services, repositories and tables run.

Every card it writes has a name that starts with `bp74zz` and is deleted by that literal
prefix, listed before it goes. The `card_catalog` rows of the database are put aside and given
back. Skips when there is no Postgres or no `card_catalog`.
"""

import gc
import gzip
import io
import json
import re
import unittest
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

import requests
from fastapi.testclient import TestClient

from application.domain.enums.card_game import CardGame
from application.domain.enums.catalog_sync_outcome import CatalogSyncOutcome
from application.services import card_catalog_service
from application.services.card_catalog_service import (
    CATALOG_LANGUAGES,
    CATALOG_MIN_SIZE,
    CardCatalogService,
)
from infrastructure.clients.scryfall_client import EXTRA_LAYOUTS
from infrastructure.repositories.cards_repository import CardsRepository
from jobs import sync_card_catalogs
from main import app
from utils import datetime_utils
from utils.sql_db_utils import DbUtils

from tests.e2e.catalog_support import put_aside, restore
from tests.e2e.e2e_support import PLAYER_EMAIL, auth_header, table_exists

NAME = "bp74zz"
BACKUP = "card_catalog_bak_e2e"
SEARCH_BACKUP = "card_search_bak_e2e"
SEARCH_KEY = "game, term, lang"
# What follows `bp74zz ` in every term the e2e files of the catalogs search (a guard test keeps
# the list whole). A term of a real player that is inside one of them ("bolt", "ma") makes a search
# of ours "held by a shorter term", which never reaches the API these tests watch
# (EXISTS_COMPLETE_SEARCH_CONTAINED): only those rows of `card_search` are put aside.
SEARCH_PHRASES = (
    "agumon", "anna", "bla", "bolt", "card", "cart", "carta", "counter", "counterspell", "d",
    "down in new orleans", "dragon", "elf", "elsa", "frozen", "gabumon", "in decklist",
    "in saved", "jinx", "lightning bolt", "luffy", "ma", "magia", "magic", "magical",
    "magical mallet", "magician", "mago", "marreta", "marreta m", "mickey", "mickey mouse", "mon",
    "nami", "nothing here", "nul", "old", "other game", "pt", "raio", "roronoa zoro",
    "roronoa zoro op", "spell", "surrogate", "vi", "zoro",
)
SEARCH_TERMS = "|".join(f"{NAME} {phrase}" for phrase in ("", *SEARCH_PHRASES))
SEARCH_WHERE = f"strpos(lower('{SEARCH_TERMS}'), term) > 0"
HAS_CATALOG = table_exists("card") and table_exists("card_catalog")
DAY = timedelta(days=1)


def _answer(body=None, status: int = 200, *, pieces=None, raw=None, text: str = "") -> MagicMock:
    """A requests response, and the context manager `requests.get(stream=True)` returns."""
    response = MagicMock()
    response.status_code = status
    response.json.return_value = body
    response.text = text
    response.headers = {}
    response.iter_content.return_value = pieces or []
    response.raw = raw
    response.__enter__.return_value = response

    if status >= 400:
        response.raise_for_status.side_effect = requests.HTTPError(str(status))

    return response


class _Fake:
    """A card API behind the `requests.get` of one client: counts the calls it gets."""

    module = ""
    host = ""

    def __init__(self):
        self.calls = []

    def __call__(self, url, params=None, **kwargs):
        self.calls.append((url, dict(params or {})))

        return self.route(url, dict(params or {}), kwargs)

    def route(self, url, params, kwargs):
        """The answer to a call."""
        raise NotImplementedError

    def pace(self):
        """The patch that lets the real client call this fake without waiting for its pace."""
        return patch(f"{self.module}._PACE")

    def searches(self) -> list:
        """The calls that were a search by name, not the catalog."""
        return [call for call in self.calls if self.is_search(*call)]

    def is_search(self, url, params) -> bool:  # pylint: disable=unused-argument
        """Whether a call was a search by name."""
        raise NotImplementedError


# --- Magic -----------------------------------------------------------------------------------


def _magic_item(code: str, name: str, **fields) -> dict:
    return {
        "id": f"bp74-m{code}",
        "name": f"{NAME} {name}",
        "layout": "normal",
        "type_line": "Creature",
        "set_name": "Alpha",
        "image_uris": {"normal": f"https://cards.scryfall.io/normal/bp74-m{code}.jpg"},
        **fields,
    }


class FakeScryfall(_Fake):
    """Scryfall: the bulk file of oracle cards, and the search, in English and in Portuguese."""

    module = "infrastructure.clients.scryfall_client"
    host = "scryfall."
    DATA = "https://data.scryfall.io/oracle-cards/bp74.jsonl.gz"
    WORLD = [
        _magic_item("1", "Bolt"),
        _magic_item("2", "Big Dragon", layout="saga"),
        _magic_item("3", "Elf", layout="token"),
        _magic_item("4", "Blank", image_uris=None),
    ]
    PORTUGUESE = [
        _magic_item("5", "Bolt", lang="pt", printed_name=f"{NAME} Raio", id="bp74-mp5")
    ]

    def is_search(self, url, params):
        return url.endswith("/cards/search")

    def route(self, url, params, kwargs):
        if url.endswith("/bulk-data/oracle_cards"):
            return _answer({"jsonl_download_uri": self.DATA})

        if url == self.DATA:
            text = "\n".join(json.dumps(card) for card in self.WORLD) + "\n"

            return _answer(raw=SimpleNamespace(read=io.BytesIO(gzip.compress(text.encode())).read))

        query = params["q"]
        pool = self.PORTUGUESE if query.startswith("lang:pt") else [
            card for card in self.WORLD
            if card["layout"] not in EXTRA_LAYOUTS and card.get("image_uris")
        ]
        found = [card for card in pool if query.split()[-1] in card["name"].lower()]

        return _answer({"data": found, "has_more": False}) if found else _answer(status=404)


# --- Yu-Gi-Oh! -------------------------------------------------------------------------------


def _ygo_item(code: int, name: str, **fields) -> dict:
    return {
        "id": code,
        "name": name,
        "type": "Effect Monster",
        "card_sets": [{"set_name": "LOB"}],
        "card_images": [{"image_url_small": f"https://images.ygoprodeck.com/s/{code}.jpg"}],
        **fields,
    }


class FakeYgoprodeck(_Fake):
    """YGOPRODeck: cardinfo.php whole, in English and Portuguese, and the search by name."""

    module = "infrastructure.clients.ygoprodeck_client"
    host = "ygoprodeck.com"
    ENGLISH = [_ygo_item(7410, f"{NAME} Dragon"), _ygo_item(7411, f"{NAME} Magician")]
    PORTUGUESE = [_ygo_item(7411, f"{NAME} Mago", name_en=f"{NAME} Magician")]

    def is_search(self, url, params):
        return "fname" in params or "id" in params

    def route(self, url, params, kwargs):
        pool = self.PORTUGUESE if params.get("language") == "pt" else self.ENGLISH

        if kwargs.get("stream"):
            body = json.dumps({"data": pool}).encode()

            return _answer(pieces=[body[i : i + 300] for i in range(0, len(body), 300)])

        if "id" in params:
            ids = params["id"].split(",")

            return _answer({"data": [c for c in self.PORTUGUESE if str(c["id"]) in ids]})

        found = [c for c in pool if params["fname"].lower() in c["name"].lower()]

        return _answer({"data": found}) if found else _answer(status=400)


# --- Lorcana ---------------------------------------------------------------------------------


def _lorcast_item(code: str, name: str, **fields) -> dict:
    return {
        "id": f"bp74-l{code}",
        "name": f"{NAME} {name}",
        "collector_number": code,
        "version": fields.pop("version", None),
        "image_uris": {"digital": {"small": f"https://cards.lorcast.io/bp74-l{code}.avif"}},
        "type": ["Character"],
        "set": {"name": "The First Chapter"},
        **fields,
    }


class FakeLorcast(_Fake):
    """Lorcast: the sets, the cards of each, and the search by name."""

    module = "infrastructure.clients.lorcast_client"
    host = "lorcast.com"
    SETS = {
        "1": [_lorcast_item("1", "Elsa", version="Queen"), _lorcast_item("2", "Anna")],
        "P1": [_lorcast_item("3", "Frozen Promo", image_uris=None)],
    }
    # The release date of a set, by code; the sets here are listed without one by default.
    RELEASED = {}

    def is_search(self, url, params):
        return url.endswith("/cards/search")

    def route(self, url, params, kwargs):
        if url.endswith("/v0/sets"):
            return _answer({"results": [
                {"code": code, **({"released_at": self.RELEASED[code]} if code in self.RELEASED
                                  else {})}
                for code in self.SETS
            ]})

        if url.endswith("/cards"):
            return _answer(self.SETS[url.split("/")[-2]])

        cards = [c for cards in self.SETS.values() for c in cards if c.get("image_uris")]

        return _answer({"results": [c for c in cards if params["q"] in c["name"].lower()]})


# --- One Piece -------------------------------------------------------------------------------


def _optcg_item(code: str, name: str, **fields) -> dict:
    return {
        "card_image_id": code,
        "card_name": f"{NAME} {name}",
        "card_image": f"https://optcgapi.com/media/{code}.jpg",
        "card_type": "Character",
        "set_name": "Romance Dawn",
        **fields,
    }


class FakeOptcg(_Fake):
    """optcgapi.com: the three whole lists, the three searches by name, and a card by code."""

    module = "infrastructure.clients.optcg_client"
    host = "optcgapi.com"
    LISTS = {
        "sets": [_optcg_item("OP74-901", "Luffy"), _optcg_item("OP74-901_p1", "Luffy")],
        "decks": [_optcg_item("ST74-901", "Zoro")],
        "promos": [_optcg_item("P-901", "Nami Promo", card_image=None)],
    }
    BULK = {"allSetCards/": "sets", "allSTCards/": "decks", "allPromos/": "promos"}

    def is_search(self, url, params):
        return "card_name" in params or "/card/" in url

    def route(self, url, params, kwargs):
        path = url.split("/api/")[1]

        if path in self.BULK:
            return _answer(self.LISTS[self.BULK[path]])

        if "card_name" in params:
            kind = path.split("/")[0]

            return _answer([
                c for c in self.LISTS[kind]
                if params["card_name"].lower() in c["card_name"].lower()
            ])

        if "/card/" in path:
            kind, code = path.split("/")[0], path.split("/")[2]
            found = [c for c in self.LISTS[kind] if c["card_image_id"] == code]

            return _answer(found) if found else _answer([], 404)

        return _answer([], 404)


# --- Riftbound -------------------------------------------------------------------------------


def _rift_item(code: str, name: str, **fields) -> dict:
    return {
        "id": f"bp74-r{code}",
        "name": f"{NAME} {name}",
        "media": {"image_url": f"https://cmsassets.rgpub.io/bp74-r{code}.png"},
        "classification": {"type": "Unit"},
        "set": {"label": "Unleashed"},
        **fields,
    }


class FakeRiftcodex(_Fake):
    """Riftcodex: /cards in pages of 100, and the approximate search by name."""

    module = "infrastructure.clients.riftcodex_client"
    host = "riftcodex.com"
    WORLD = [_rift_item("1", "Jinx - Rebel"), _rift_item("2", "Jinx - Loose Cannon"),
             _rift_item("3", "Vi")]

    def is_search(self, url, params):
        return url.endswith("/cards/name")

    def route(self, url, params, kwargs):
        if url.endswith("/cards/name"):
            # Approximate: it answers the cards that share a word with the term, 10 at most.
            words = set(params["fuzzy"].lower().split())
            found = [c for c in self.WORLD if words & set(c["name"].lower().split())]

            return _answer({"items": found[:10]})

        start = (params["page"] - 1) * params["size"]

        return _answer({"items": self.WORLD[start : start + params["size"]]})


# --- Digimon ---------------------------------------------------------------------------------


def _digimon_item(code: str, name: str) -> dict:
    return {"name": f"{NAME} {name}", "type": "Digimon", "id": code, "set_name": ["BT-01"]}


class FakeDigimon(_Fake):
    """digimoncard.io: the search, with a name or with none (the whole game)."""

    module = "infrastructure.clients.digimon_client"
    host = "digimoncard.io"
    WORLD = [_digimon_item("BT74-001", "Agumon"), _digimon_item("BT74-002", "Gabumon")]

    def is_search(self, url, params):
        return "n" in params

    def route(self, url, params, kwargs):
        if "n" in params:
            found = [c for c in self.WORLD if params["n"].lower() in c["name"].lower()]

            return _answer(found) if found else _answer(
                None, 400, text="No cards found for this search."
            )

        return _answer(self.WORLD)


# One fake, one term that finds cards in it, and the ids that term finds, per game.
GAMES = {
    CardGame.MAGIC: (FakeScryfall, f"{NAME} bolt", ["bp74-mp5"]),
    CardGame.YUGIOH: (FakeYgoprodeck, f"{NAME} ma", ["7411"]),
    CardGame.LORCANA: (FakeLorcast, f"{NAME} elsa", ["bp74-l1"]),
    CardGame.ONE_PIECE: (FakeOptcg, f"{NAME} luffy", ["OP74-901", "OP74-901_p1"]),
    CardGame.RIFTBOUND: (FakeRiftcodex, f"{NAME} jinx", ["bp74-r2", "bp74-r1"]),
    CardGame.DIGIMON: (FakeDigimon, f"{NAME} agumon", ["BT74-001"]),
}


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
    """Delete what the tests wrote, by the literal prefix of the name, listing it first."""
    rows = _run(
        "SELECT game, count(*) AS total FROM card WHERE left(name, 6) = 'bp74zz' "
        "GROUP BY game ORDER BY 1",
        fetch=True,
    )
    print("bp74 cleanup, card:", [(row["game"], row["total"]) for row in rows])
    _run("DELETE FROM card WHERE left(name, 6) = 'bp74zz'")
    rows = _run(
        "SELECT game, term, lang FROM card_search WHERE left(term, 6) = 'bp74zz' ORDER BY 1, 2, 3",
        fetch=True,
    )
    print("bp74 cleanup, card_search:", [tuple(row.values()) for row in rows])
    _run("DELETE FROM card_search WHERE left(term, 6) = 'bp74zz'")


class _Case(TestCase):
    """The setup of every test: the catalogs put aside, no leftovers, small floors."""

    def setUp(self):
        self.addCleanup(gc.collect)
        self.client = TestClient(app)
        self.player = auth_header(PLAYER_EMAIL)
        _purge()
        self.addCleanup(_purge)
        # A run that died halfway left the rows in the table of the database: give them back
        # first, then drop the `bp74` row some test of the catalog writes, so it is never put
        # aside as if it were a real one.
        restore(BACKUP)
        restore(SEARCH_BACKUP, None, "card_search", SEARCH_KEY)
        _run("DELETE FROM card_catalog WHERE lang = 'bp74'")
        # In a table of the database, so a run that is killed does not lose the rows.
        print("bp74 catalogs put aside:", put_aside(BACKUP))
        self.addCleanup(restore, BACKUP, "TRUE")
        # The terms real players searched (a database that was used) hold a term inside ours, and a
        # search that is "held by a shorter term" never reaches the API these tests watch.
        print("bp74 searches put aside:",
              put_aside(SEARCH_BACKUP, SEARCH_WHERE, "card_search", SEARCH_KEY))
        self.addCleanup(restore, SEARCH_BACKUP, SEARCH_WHERE, "card_search", SEARCH_KEY)

        for floors in CATALOG_MIN_SIZE.values():
            patcher = patch.dict(floors, {lang: 1 for lang in floors})
            patcher.start()
            self.addCleanup(patcher.stop)

        # A catalog of a few cards stands for the real one, so its ceiling (four times a floor
        # of 1) is lifted; the tests of the ceiling put it back.
        ceiling = patch.object(card_catalog_service, "CATALOG_CEILING_FACTOR", 1000)
        ceiling.start()
        self.addCleanup(ceiling.stop)

    def _fakes(self, *games):
        """Fakes for these games, installed behind their clients until the test ends."""
        fakes = {game: GAMES[game][0]() for game in games}

        def dispatch(url, **kwargs):
            # `requests.get` is one function for every client: the host says whose call it is.
            for fake in fakes.values():
                if fake.host in url:
                    return fake(url, **kwargs)

            raise AssertionError(f"a call to {url} that no fake of this test serves")

        patchers = [patch("requests.get", side_effect=dispatch)]
        patchers += [fake.pace() for fake in fakes.values()]

        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

        return fakes

    def _sync(self, *games, force: bool = True) -> dict:
        """The job once on a connection of its own, for these games (all when none)."""
        connection = DbUtils.connect()

        try:
            return CardCatalogService(repo=CardsRepository(connection)).sync(
                force=force, games=games or None
            )
        finally:
            connection.close()

    def _search(self, game, term, offset: int = 0) -> list:
        """GET /cards/search as the seeded player, 200."""
        response = self.client.get(
            "/cards/search",
            params={"game": game.value, "q": term, "offset": offset},
            headers=self.player,
        )
        self.assertEqual(response.status_code, 200, response.text)

        return response.json()

    def _catalog(self, game) -> dict:
        """The card_catalog rows of a game: cards by language."""
        return {
            r["lang"]: r["cards"]
            for r in _run(
                "SELECT lang, cards FROM card_catalog WHERE game = %(game)s",
                {"game": game.value}, fetch=True,
            )
        }

    def _stored(self, game, lang) -> list:
        """The api_ids of the bp74 cards of a game and language."""
        return sorted(
            r["api_id"]
            for r in _run(
                "SELECT api_id FROM card WHERE game = %(game)s AND lang = %(lang)s "
                "AND left(name, 6) = 'bp74zz'",
                {"game": game.value, "lang": lang}, fetch=True,
            )
        )


@unittest.skipUnless(HAS_CATALOG, "needs a live database with the card tables")
class TestTheJobOfEveryGame(_Case):
    """CardCatalogService against Postgres, with a fake API for each game"""

    def test_each_game_writes_its_cards_and_its_record_in_each_language(self):
        """Every game with a fake (Pokémon has its own e2e) gets its rows and its card_catalog
        row, a second run changes nothing, and the job never searched by name"""
        fakes = self._fakes(*GAMES)

        for game in GAMES:
            with self.subTest(game=game):
                outcomes = self._sync(game)
                first = (self._stored(game, "en"), self._stored(game, "pt"), self._catalog(game))
                self._sync(game)
                second = (self._stored(game, "en"), self._stored(game, "pt"), self._catalog(game))

                self.assertEqual(outcomes, {game: CatalogSyncOutcome.SYNCED})
                self.assertEqual(first, second)
                self.assertEqual(set(first[2]), set(CATALOG_LANGUAGES[game]))
                self.assertEqual(first[2]["en"], len(first[0]))
                self.assertGreater(len(first[0]), 0)

        self.assertEqual(self._stored(CardGame.YUGIOH, "pt"), ["7411"])
        # The catalog is the requests of the catalog: no search by name was ever made.
        self.assertEqual([fake.searches() for fake in fakes.values()], [[]] * len(GAMES))

    def test_the_card_of_the_catalog_is_the_card_of_the_search(self):
        """Same api_id, name, picture, type and set, in every game (the games whose search
        is exact about it)"""
        fakes = self._fakes(*GAMES)

        for game, (_, term, _) in GAMES.items():
            if game == CardGame.RIFTBOUND:
                continue

            with self.subTest(game=game):
                via_api = self._search(game, term)
                _purge()
                self._sync(game)
                fakes[game].calls.clear()

                self.assertEqual(self._search(game, term), via_api)
                # Magic in Portuguese is the one language the catalog does not have.
                self.assertEqual(len(fakes[game].searches()), int(game == CardGame.MAGIC))

    def test_a_second_run_of_a_game_at_the_same_time_leaves_and_another_game_goes_on(self):
        """The lock of Magic is held: Magic leaves at once with no request; Digimon runs"""
        fakes = self._fakes(CardGame.MAGIC, CardGame.DIGIMON)
        holder = CardsRepository(DbUtils.connect())
        self.assertTrue(holder.try_lock_catalog(CardGame.MAGIC))

        try:
            outcomes = self._sync(CardGame.MAGIC, CardGame.DIGIMON)
        finally:
            holder.unlock_catalog(CardGame.MAGIC)
            holder._conn.close()  # pylint: disable=protected-access

        self.assertEqual(
            outcomes,
            {CardGame.MAGIC: CatalogSyncOutcome.BUSY, CardGame.DIGIMON: CatalogSyncOutcome.SYNCED},
        )
        self.assertEqual(fakes[CardGame.MAGIC].calls, [])
        self.assertEqual(self._catalog(CardGame.MAGIC), {})
        self.assertEqual(set(self._catalog(CardGame.DIGIMON)), {"en"})

    def test_a_game_that_fails_leaves_the_others_complete_and_exits_with_1(self):
        """Lorcana's second set answers 500: Lorcana keeps the cards of the first and is not
        recorded; Digimon is recorded; the command line says 1; tomorrow Lorcana is done"""
        fakes = self._fakes(CardGame.LORCANA, CardGame.DIGIMON)
        real = fakes[CardGame.LORCANA].route
        fakes[CardGame.LORCANA].route = lambda url, params, kwargs: (
            _answer(status=500) if url.endswith("/sets/P1/cards") else real(url, params, kwargs)
        )

        with patch("jobs.sync_card_catalogs.logging.basicConfig"):
            with self.assertLogs("application.services.card_catalog_service", "ERROR"):
                code = sync_card_catalogs.main(
                    ["--force", "--game", "lorcana", "--game", "digimon"]
                )

        self.assertEqual(code, 1)
        self.assertEqual(self._catalog(CardGame.LORCANA), {})
        self.assertEqual(self._stored(CardGame.LORCANA, "en"), ["bp74-l1", "bp74-l2"])
        self.assertEqual(set(self._catalog(CardGame.DIGIMON)), {"en"})

        fakes[CardGame.LORCANA].route = real

        with patch("jobs.sync_card_catalogs.logging.basicConfig"):
            self.assertEqual(sync_card_catalogs.main(["--game", "lorcana", "--game", "digimon"]), 0)

        self.assertEqual(set(self._catalog(CardGame.LORCANA)), {"en"})

    def test_no_connection_is_left_idle_in_transaction_in_any_game(self):
        """In the middle of every HTTP call and after the run, the connection of the job is
        idle and not in a transaction (the incident of 28/10)"""
        fakes = self._fakes(*GAMES)
        connection = DbUtils.connect()
        with connection.cursor() as cur:
            cur.execute("SELECT pg_backend_pid() AS pid")
            pid = cur.fetchone()["pid"]
        connection.commit()
        states = []

        def state():
            rows = _run(
                "SELECT state FROM pg_stat_activity WHERE pid = %(pid)s", {"pid": pid}, fetch=True
            )
            states.append(rows[0]["state"] if rows else "gone")

        for fake in fakes.values():
            original = fake.route
            fake.route = lambda url, params, kwargs, original=original: (state(), original(
                url, params, kwargs))[1]

        try:
            outcomes = CardCatalogService(repo=CardsRepository(connection)).sync(
                force=True, games=list(GAMES)
            )
            state()
        finally:
            connection.close()

        self.assertEqual(set(outcomes.values()), {CatalogSyncOutcome.SYNCED})
        self.assertGreater(len(states), 10)
        self.assertEqual(set(states), {"idle"})


@unittest.skipUnless(HAS_CATALOG, "needs a live database with the card tables")
class TestTheSearchOfEveryGame(_Case):
    """GET /cards/search with the catalog loaded, and without it"""

    def test_with_the_catalog_loaded_the_search_makes_no_request_and_finds_the_same_cards(self):
        """The term finds exactly the cards the API found for it; none of the fakes is called"""
        fakes = self._fakes(*GAMES)

        for game, (_, term, expected) in GAMES.items():
            with self.subTest(game=game):
                self._sync(game)
                fakes[game].calls.clear()

                found = self._search(game, term)

                self.assertEqual([card["apiId"] for card in found], expected)
                # Magic in Portuguese is the one language the catalog does not have.
                self.assertEqual(
                    [call[1].get("q") for call in fakes[game].calls],
                    [f"lang:pt {term}"] if game == CardGame.MAGIC else [],
                )

    def test_without_the_catalog_the_api_is_called_as_before(self):
        """Before the first load: the term goes to the API, once per language of the game"""
        fakes = self._fakes(*GAMES)

        for game, (_, term, expected) in GAMES.items():
            with self.subTest(game=game):
                found = self._search(game, term)

                self.assertGreaterEqual(len(fakes[game].searches()), 1)
                self.assertEqual([c["apiId"] for c in found], expected)

    def test_a_catalog_missing_a_language_is_no_catalog(self):
        """Yu-Gi-Oh! recorded in English only: the search goes to the API"""
        fakes = self._fakes(CardGame.YUGIOH)
        self._sync(CardGame.YUGIOH)
        _run("DELETE FROM card_catalog WHERE game = 'yugioh' AND lang = 'pt'")
        fakes[CardGame.YUGIOH].calls.clear()

        self._search(CardGame.YUGIOH, GAMES[CardGame.YUGIOH][1])

        self.assertGreaterEqual(len(fakes[CardGame.YUGIOH].searches()), 1)

    def test_yugioh_in_portuguese_comes_first_and_in_english_where_there_is_no_portuguese(self):
        """The Magician has a name in both and shows in Portuguese; the Dragon only in English"""
        self._fakes(CardGame.YUGIOH)
        self._sync(CardGame.YUGIOH)

        found = self._search(CardGame.YUGIOH, NAME)

        self.assertEqual(
            [(c["apiId"], c["name"]) for c in found],
            [("7410", f"{NAME} Dragon"), ("7411", f"{NAME} Mago")],
        )

    def test_magic_in_portuguese_goes_to_the_api_and_is_joined_with_the_english_of_the_catalog(
        self,
    ):
        """One call, in Portuguese, remembered; the Portuguese printing takes the place of the
        English card with the same name; the second search calls nothing"""
        fakes = self._fakes(CardGame.MAGIC)
        self._sync(CardGame.MAGIC)
        fakes[CardGame.MAGIC].calls.clear()

        found = self._search(CardGame.MAGIC, f"{NAME} bolt")

        self.assertEqual(
            [(c["apiId"], c["name"]) for c in found], [("bp74-mp5", f"{NAME} Raio")]
        )
        self.assertEqual(
            [call[1]["q"] for call in fakes[CardGame.MAGIC].calls], [f"lang:pt {NAME} bolt"]
        )
        fakes[CardGame.MAGIC].calls.clear()
        self.assertEqual(self._search(CardGame.MAGIC, f"{NAME} bolt"), found)
        self.assertEqual(fakes[CardGame.MAGIC].calls, [])

    def test_magic_in_portuguese_down_still_answers_the_english_of_the_catalog(self):
        """The API fails for pt: what the catalog has is the answer"""
        fakes = self._fakes(CardGame.MAGIC)
        self._sync(CardGame.MAGIC)
        fakes[CardGame.MAGIC].route = lambda url, params, kwargs: _answer(status=503)

        self.assertEqual(
            [c["apiId"] for c in self._search(CardGame.MAGIC, f"{NAME} bolt")], ["bp74-m1"]
        )

    def test_the_catalog_has_what_the_search_leaves_out_and_leaves_out_the_extras(self):
        """Documented, and fixed here so nobody 'fixes' it: a card with no picture is in the
        catalog with an empty address (the rule of Pokémon) and the search by the API drops it;
        the token of Magic is in neither"""
        self._fakes(CardGame.MAGIC, CardGame.LORCANA, CardGame.ONE_PIECE)
        terms = {
            CardGame.MAGIC: f"{NAME} bla",
            CardGame.LORCANA: f"{NAME} frozen",
            CardGame.ONE_PIECE: f"{NAME} nami",
        }
        ids = {CardGame.MAGIC: "bp74-m4", CardGame.LORCANA: "bp74-l3", CardGame.ONE_PIECE: "P-901"}

        for game, term in terms.items():
            with self.subTest(game=game):
                self.assertEqual(self._search(game, term), [])
                self._sync(game)

                [card] = self._search(game, term)

                self.assertEqual((card["apiId"], card["imageUrl"]), (ids[game], ""))

        self.assertEqual(self._search(CardGame.MAGIC, f"{NAME} elf"), [])
        self.assertNotIn("bp74-m3", self._stored(CardGame.MAGIC, "en"))

    def test_riftbound_local_search_has_every_match_and_not_the_10_of_the_api(self):
        """Riftcodex answered 10 cards at most, approximately; the catalog finds all the names
        that contain the term (documented in the README)"""
        fakes = self._fakes(CardGame.RIFTBOUND)
        fakes[CardGame.RIFTBOUND].WORLD = [_rift_item(f"{i:02}", f"Jinx {i:02}") for i in range(12)]
        term = f"{NAME} jinx"
        via_api = self._search(CardGame.RIFTBOUND, term)
        self._sync(CardGame.RIFTBOUND)
        fakes[CardGame.RIFTBOUND].calls.clear()

        local = self._search(CardGame.RIFTBOUND, term)

        self.assertEqual(len(via_api), 10)
        self.assertEqual([c["apiId"] for c in local], [f"bp74-r{i:02}" for i in range(12)])
        self.assertEqual(fakes[CardGame.RIFTBOUND].calls, [])

    def test_show_more_goes_through_the_catalog_in_pages_of_60(self):
        """130 cards in a game: offset 0, 60 and 120 cover the list with no card twice and no
        request to the API"""
        fakes = self._fakes(CardGame.DIGIMON)
        fakes[CardGame.DIGIMON].WORLD = [
            _digimon_item(f"BT74-{i:03}", f"Mon {i:03}") for i in range(130)
        ]
        self._sync(CardGame.DIGIMON)
        fakes[CardGame.DIGIMON].calls.clear()

        pages = [self._search(CardGame.DIGIMON, f"{NAME} mon", offset) for offset in (0, 60, 120)]

        self.assertEqual([len(page) for page in pages], [60, 60, 10])
        self.assertEqual(
            [c["apiId"] for page in pages for c in page], [f"BT74-{i:03}" for i in range(130)]
        )
        self.assertEqual(fakes[CardGame.DIGIMON].calls, [])


@unittest.skipUnless(HAS_CATALOG, "needs a live database with the card tables")
class TestTheImportOfEveryGame(_Case):
    """POST /cards/import answers from the catalog: no request for a name"""

    def _import(self, game, text):
        response = self.client.post(
            "/cards/import", json={"game": game.value, "text": text}, headers=self.player
        )
        self.assertEqual(response.status_code, 200, response.text)

        return response.json()

    def test_a_list_of_each_game_is_imported_with_no_request(self):
        """A name found in the catalog, a name that is not there, in all six games"""
        fakes = self._fakes(*GAMES)
        names = {
            CardGame.MAGIC: f"{NAME} Bolt",
            CardGame.YUGIOH: f"{NAME} Dragon",
            CardGame.LORCANA: f"{NAME} Anna",
            CardGame.ONE_PIECE: f"{NAME} Zoro",
            CardGame.RIFTBOUND: f"{NAME} Vi",
            CardGame.DIGIMON: f"{NAME} Gabumon",
        }
        ids = {
            CardGame.MAGIC: "bp74-mp5", CardGame.YUGIOH: "7410", CardGame.LORCANA: "bp74-l2",
            CardGame.ONE_PIECE: "ST74-901", CardGame.RIFTBOUND: "bp74-r3",
            CardGame.DIGIMON: "BT74-002",
        }

        for game in GAMES:
            with self.subTest(game=game):
                self._sync(game)
                fakes[game].calls.clear()
                # Magic in Portuguese: a term searched lately, as the player's first search.
                if game == CardGame.MAGIC:
                    self._search(game, names[game])
                    fakes[game].calls.clear()

                result = self._import(game, f"3 {names[game]}\n2 {NAME} Nothing Here")

                self.assertEqual(
                    [(c["apiId"], c["qty"]) for c in result["cards"]], [(ids[game], 3)]
                )
                self.assertEqual([n["name"] for n in result["notFound"]], [f"{NAME} Nothing Here"])
                # Magic in Portuguese is the one language the catalog does not have: the line
                # that is not found is asked of the API in it.
                self.assertEqual(
                    [c[1]["q"] for c in fakes[game].calls],
                    [f"lang:pt {NAME} nothing here"] if game == CardGame.MAGIC else [],
                )

    def test_one_piece_by_code_finds_the_printing_in_the_catalog_with_no_request(self):
        """The code is the id of the printing: both lines are found in the catalog by it"""
        fakes = self._fakes(CardGame.ONE_PIECE)
        self._sync(CardGame.ONE_PIECE)
        fakes[CardGame.ONE_PIECE].calls.clear()

        result = self._import(CardGame.ONE_PIECE, "2 ST74-901\n1 Luffy OP74-901")

        self.assertEqual(
            [(c["apiId"], c["qty"]) for c in result["cards"]],
            [("ST74-901", 2), ("OP74-901", 1)],
        )
        self.assertEqual(result["notFound"], [])
        self.assertEqual(fakes[CardGame.ONE_PIECE].calls, [])

    def test_one_piece_by_code_without_the_catalog_asks_the_api_and_stores_the_printing(self):
        """The old path still works before the first load"""
        fakes = self._fakes(CardGame.ONE_PIECE)

        result = self._import(CardGame.ONE_PIECE, "1 ST74-901")

        self.assertEqual([c["apiId"] for c in result["cards"]], ["ST74-901"])
        self.assertTrue(fakes[CardGame.ONE_PIECE].calls)
        self.assertEqual(self._stored(CardGame.ONE_PIECE, "en"), ["ST74-901"])


@unittest.skipUnless(HAS_CATALOG, "needs a live database with the card tables")
class TestACatalogOlderThan30Days(_Case):
    """The catalog still answers, and the job does it again after 15 days"""

    def test_it_answers_with_a_warning_and_the_job_sees_it_due(self):
        """40 days: the search is local and warns; the job, without --force, downloads it"""
        fakes = self._fakes(CardGame.LORCANA)
        self._sync(CardGame.LORCANA)
        old = datetime_utils.now() - 40 * DAY
        _run("UPDATE card_catalog SET synced_at = %(at)s WHERE game = 'lorcana'", {"at": old})
        fakes[CardGame.LORCANA].calls.clear()

        with self.assertLogs("application.services.cards_service", "WARNING"):
            found = self._search(CardGame.LORCANA, f"{NAME} anna")

        self.assertEqual([c["apiId"] for c in found], ["bp74-l2"])
        self.assertEqual(fakes[CardGame.LORCANA].calls, [])
        self.assertEqual(self._sync(CardGame.LORCANA, force=False),
                         {CardGame.LORCANA: CatalogSyncOutcome.SYNCED})
        self.assertEqual(self._sync(CardGame.LORCANA, force=False),
                         {CardGame.LORCANA: CatalogSyncOutcome.UP_TO_DATE})

    def test_the_15_days_hold_for_each_game_on_its_own(self):
        """Digimon at 14 days is left alone while Lorcana at 15 is downloaded, in one run"""
        self._fakes(CardGame.LORCANA, CardGame.DIGIMON)
        self._sync(CardGame.LORCANA, CardGame.DIGIMON)
        now = datetime_utils.now()
        _run("UPDATE card_catalog SET synced_at = %(at)s WHERE game = 'digimon'",
             {"at": now - 14 * DAY})
        _run("UPDATE card_catalog SET synced_at = %(at)s WHERE game = 'lorcana'",
             {"at": now - 15 * DAY - timedelta(minutes=1)})

        outcomes = self._sync(CardGame.LORCANA, CardGame.DIGIMON, force=False)

        self.assertEqual(
            outcomes,
            {
                CardGame.LORCANA: CatalogSyncOutcome.SYNCED,
                CardGame.DIGIMON: CatalogSyncOutcome.UP_TO_DATE,
            },
        )


class TestTheSearchTermsPutAsideAreWhole(TestCase):
    """No database: the list of terms whose `card_search` rows are put aside covers every term
    these e2e files search, so a new test cannot be fooled by a real player's term"""

    def test_every_term_of_the_e2e_files_of_the_catalogs_is_in_the_list(self):
        """`bp74zz` and a phrase, in the source of both files"""
        here = Path(__file__).parent
        found = set()

        for name in (
            "test_card_catalogs_all_games_e2e.py",
            "test_card_catalogs_hardening_e2e.py",
        ):
            source = (here / name).read_text(encoding="utf-8")
            found |= {
                phrase.strip().lower()
                for phrase in re.findall(r"\{NAME\} ([A-Za-z ]+)", source)
            }

        self.assertTrue(found)
        self.assertEqual(sorted(found - set(SEARCH_PHRASES)), [])
