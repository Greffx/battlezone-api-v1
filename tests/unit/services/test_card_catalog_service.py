"""
@module: test_card_catalog_service

The catalog of each game (BP-61 for Pokémon, BP-74 for the seven): what is stored, when it is
recorded, the floor, the lock and the independence of the games.
"""

import signal
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from datetime import datetime, timedelta
from itertools import count
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import MagicMock, call, patch

import requests

from application.domain.enums.card_game import CardGame
from application.domain.enums.catalog_sync_outcome import CatalogSyncOutcome
from application.domain.models.card import Card
from application.services import card_catalog_service
from application.services.card_catalog_service import (
    CATALOG_CEILING_FACTOR,
    CATALOG_GAME_DEADLINE_SECONDS,
    CATALOG_LANGUAGES,
    CATALOG_MAX_AGE,
    CATALOG_MIN_SIZE,
    CATALOG_NEEDS,
    CATALOG_STALE_AFTER,
    CardCatalogService,
    CatalogTooSmallError,
    _deadline,
)
from infrastructure.clients.card_results import CardList
from utils.exceptions.common_exceptions import RepositoryException

NOW = datetime(2026, 10, 29, 4, 0)
# The highest id of `card` before the run, as the fake repository answers it.
FIRST_ID = 1234
POKEMON = CardGame.POKEMON
SERVICE = "application.services.card_catalog_service"


def _card(api_id: str, lang: str = "en", game: CardGame = POKEMON) -> Card:
    """A card of a game."""
    return Card(
        game=game,
        api_id=api_id,
        name=f"Name {api_id}",
        image_url=f"https://images.example/{lang}/{api_id}/low.webp",
        type="Type",
        set_name="Set",
        lang=lang,
    )


class _FakeClient:
    """The client of a game with a few cards: the pages of each language, and a record of
    what was asked, in order (`(lang, page)`, the way every client yields a catalog)."""

    def __init__(self, game: CardGame = POKEMON, pages=None, fail_on=None, sleep: float = 0):
        self.game = game
        # Seconds each page takes to come, for the deadline.
        self.sleep = sleep
        self.pages = pages or {
            lang: [[_card(f"{lang}-a", lang, game), _card(f"{lang}-b", lang, game)]]
            for lang in CATALOG_LANGUAGES[game]
        }
        # (lang, page number) of the request that fails, if any.
        self.fail_on = fail_on
        self.asked = []

    def iter_catalog(self, lang):
        """The pages of a language, one request each."""
        for index, page in enumerate(self.pages[lang], start=1):
            self.asked.append((lang, index))
            time.sleep(self.sleep)

            if self.fail_on == (lang, index):
                raise requests.ConnectionError("down")

            yield page


class _FakeTcgdex(_FakeClient):
    """Pokémon with the cards of the first tests: three in English and two in Portuguese."""

    def __init__(self, pages=None, portuguese=None, fail_on_page=None, fail_in_portuguese=False):
        super().__init__(
            POKEMON,
            {
                "en": [[_card("a"), _card("b")], [_card("c")]] if pages is None else pages,
                "pt": (
                    [[_card("a", "pt"), _card("b", "pt")]] if portuguese is None else [portuguese]
                ),
            },
            fail_on=(
                ("en", fail_on_page) if fail_on_page else ("pt", 1) if fail_in_portuguese else None
            ),
        )


def _floors(value: int = 1):
    """Patches that make the floor of every language of every game this small, so a
    catalog of a few cards stands for the real one; the floor has tests of its own."""
    return [
        patch.dict(sizes, {lang: value for lang in sizes}) for sizes in CATALOG_MIN_SIZE.values()
    ]


def _repository() -> MagicMock:
    """A repository with no catalog stored, where the lock is free."""
    repo = MagicMock()
    repo.try_lock_catalog.return_value = True
    repo.get_catalog.return_value = {}
    repo.get_catalog_sizes.return_value = {}
    repo.delete_stale_cards.return_value = 0
    repo.last_card_id.return_value = FIRST_ID

    return repo


@patch(f"{SERVICE}.datetime_utils.now", return_value=NOW)
class TestCardCatalogService(TestCase):
    """The job on one game, Pokémon, with a TCGdex of a few cards"""

    def setUp(self):
        self.repo = _repository()
        self.client = _FakeTcgdex()
        self.sut = CardCatalogService(repo=self.repo, clients={POKEMON: self.client})
        for patcher in _floors():
            patcher.start()
            self.addCleanup(patcher.stop)

    def _sync(self, **kwargs):
        """The Pokémon catalog, once."""
        return self.sut.sync_game(POKEMON, **kwargs)

    def test_it_stores_both_languages_and_records_each_when_it_is_done(self, unused_now):
        """English first, then Portuguese; each language is recorded only after all its
        cards are stored"""
        outcome = self._sync()

        self.assertEqual(outcome, CatalogSyncOutcome.SYNCED)
        self.assertEqual(self.client.asked, [("en", 1), ("en", 2), ("pt", 1)])
        self.assertEqual(
            [
                m
                for m in self.repo.method_calls
                if m[0] in ("save_cards", "delete_stale_cards", "mark_catalog_synced")
            ],
            [
                call.save_cards(POKEMON, [_card("a"), _card("b")], fetched_at=NOW),
                call.save_cards(POKEMON, [_card("c")], fetched_at=NOW),
                call.delete_stale_cards(POKEMON, "en", before=NOW - CATALOG_STALE_AFTER, limit=1),
                call.mark_catalog_synced(POKEMON, "en", 3, synced_at=NOW),
                call.save_cards(POKEMON, [_card("a", "pt"), _card("b", "pt")], fetched_at=NOW),
                call.delete_stale_cards(POKEMON, "pt", before=NOW - CATALOG_STALE_AFTER, limit=1),
                call.mark_catalog_synced(POKEMON, "pt", 2, synced_at=NOW),
            ],
        )

    def test_the_lock_of_the_game_is_taken_first_and_released_last(self, unused_now):
        """Around everything, so no other run of the game starts in the middle"""
        self._sync()

        names = [m[0] for m in self.repo.method_calls]
        self.assertEqual(names[0], "try_lock_catalog")
        self.assertEqual(names[-1], "unlock_catalog")
        self.assertEqual(names.count("unlock_catalog"), 1)
        self.repo.try_lock_catalog.assert_called_once_with(POKEMON)
        self.repo.unlock_catalog.assert_called_once_with(POKEMON)

    def test_every_call_of_the_job_is_limited_by_a_timeout_of_the_session_set_after_the_lock(
        self, unused_now
    ):
        """Taken the lock, before anything is read or downloaded: a table someone holds ends a
        call in an error and the job lets the lock go. A run that finds the lock taken sets none"""
        self._sync()

        names = [m[0] for m in self.repo.method_calls]
        self.assertEqual(names[:2], ["try_lock_catalog", "set_session_timeout"])
        self.assertLess(names.index("set_session_timeout"), names.index("get_catalog"))
        self.assertLess(names.index("set_session_timeout"), names.index("save_cards"))
        self.repo.set_session_timeout.assert_called_once_with()

        self.repo.reset_mock()
        self.repo.try_lock_catalog.return_value = False
        self._sync()

        self.repo.set_session_timeout.assert_not_called()

    def test_a_timeout_that_cannot_be_set_ends_the_run_and_lets_the_lock_go(self, unused_now):
        """Nothing is downloaded without the limit"""
        self.repo.set_session_timeout.side_effect = RepositoryException("boom")

        with self.assertRaises(RepositoryException):
            self._sync()

        self.repo.unlock_catalog.assert_called_once_with(POKEMON)
        self.assertEqual(self.client.asked, [])

    def test_a_card_with_no_picture_is_stored_like_any_other(self, unused_now):
        """An empty address goes to the table in both languages, and counts"""
        blank = _card("blank").model_copy(update={"image_url": ""})
        blank_pt = _card("blank", "pt").model_copy(update={"image_url": ""})
        self.client.pages = {"en": [[_card("a"), blank]], "pt": [[blank_pt]]}

        self._sync()

        stored = [c for call_ in self.repo.save_cards.call_args_list for c in call_.args[1]]
        self.assertEqual(
            [(c.api_id, c.lang, c.image_url) for c in stored if c.api_id == "blank"],
            [("blank", "en", ""), ("blank", "pt", "")],
        )
        self.assertEqual(
            self.repo.mark_catalog_synced.call_args_list[0],
            call(POKEMON, "en", 2, synced_at=NOW),
        )

    def test_each_lot_of_the_client_is_a_commit_as_it_comes(self, unused_now):
        """The clients cut their answers into lots of a thousand; the service stores each one in a
        commit of its own and does not cut it again"""
        self.client.pages["en"] = [[_card(f"a{i}") for i in range(3)], [_card("b")], [_card("c")]]

        with patch.dict(CATALOG_MIN_SIZE[POKEMON], {"en": 2}):
            self._sync()

        sizes = [len(c.args[1]) for c in self.repo.save_cards.call_args_list]
        self.assertEqual(sizes, [3, 1, 1, 2])
        self.assertEqual(
            self.repo.mark_catalog_synced.call_args_list[0], call(POKEMON, "en", 5, synced_at=NOW)
        )

    def test_a_second_run_that_finds_the_lock_taken_does_nothing(self, unused_now):
        """Leaves at once: no read, no request, no write, and no unlock of a lock
        that is not its own"""
        self.repo.try_lock_catalog.return_value = False

        self.assertEqual(self._sync(force=True), CatalogSyncOutcome.BUSY)

        self.assertEqual([m[0] for m in self.repo.method_calls], ["try_lock_catalog"])
        self.assertEqual(self.client.asked, [])

    def test_a_catalog_of_the_last_days_is_left_alone(self, unused_now):
        """Both languages synchronized less than 15 days ago: nothing to do, and the
        lock is released"""
        self.repo.get_catalog.return_value = {
            "en": NOW - CATALOG_MAX_AGE + timedelta(seconds=1),
            "pt": NOW - timedelta(days=1),
        }

        self.assertEqual(self._sync(), CatalogSyncOutcome.UP_TO_DATE)

        self.assertEqual(self.client.asked, [])
        self.repo.save_cards.assert_not_called()
        self.repo.unlock_catalog.assert_called_once()

    def test_fifteen_days_or_more_in_any_language_is_due(self, unused_now):
        """Exactly 15 days is due, in either language; 15 days less a second is not"""
        self.assertEqual(CATALOG_MAX_AGE, timedelta(days=15))
        recent = NOW - timedelta(days=1)
        old = NOW - CATALOG_MAX_AGE
        almost = NOW - CATALOG_MAX_AGE + timedelta(seconds=1)
        for synced in ({"en": old, "pt": recent}, {"en": recent, "pt": old}):
            with self.subTest(synced=synced):
                self.repo.get_catalog.return_value = synced
                self.client.asked.clear()

                self.assertEqual(self._sync(), CatalogSyncOutcome.SYNCED)
                self.assertTrue(self.client.asked)

        self.repo.get_catalog.return_value = {"en": almost, "pt": almost}
        self.assertEqual(self._sync(), CatalogSyncOutcome.UP_TO_DATE)

    def test_a_language_never_synchronized_is_due(self, unused_now):
        """One language recorded and the other missing: a failed run is done again"""
        self.repo.get_catalog.return_value = {"en": NOW - timedelta(days=1)}

        self.assertEqual(self._sync(), CatalogSyncOutcome.SYNCED)

    def test_force_ignores_the_15_days(self, unused_now):
        """--force downloads a catalog that is a day old, and does not even read it"""
        self.repo.get_catalog.return_value = {
            "en": NOW - timedelta(days=1),
            "pt": NOW - timedelta(days=1),
        }

        self.assertEqual(self._sync(force=True), CatalogSyncOutcome.SYNCED)
        self.assertTrue(self.client.asked)

    def test_a_failure_halfway_does_not_record_the_language(self, unused_now):
        """English fails on page 2: page 1 stays stored, nothing is recorded as
        complete, the error reaches the caller and the lock is released"""
        self.client.fail_on = ("en", 2)

        with self.assertRaises(requests.ConnectionError):
            self._sync()

        self.assertEqual(self.repo.save_cards.call_count, 1)
        self.repo.mark_catalog_synced.assert_not_called()
        self.repo.unlock_catalog.assert_called_once()

    def test_a_failure_in_portuguese_leaves_english_recorded_and_portuguese_not(
        self, unused_now
    ):
        """The catalog is complete in no language the search needs until the next run"""
        self.client.fail_on = ("pt", 1)

        with self.assertRaises(requests.ConnectionError):
            self._sync()

        self.assertEqual(
            self.repo.mark_catalog_synced.call_args_list,
            [call(POKEMON, "en", 3, synced_at=NOW)],
        )
        self.repo.unlock_catalog.assert_called_once()

    def test_a_database_failure_reaches_the_caller_and_releases_the_lock(self, unused_now):
        """A write that fails stops the run"""
        self.repo.save_cards.side_effect = RepositoryException("boom")

        with self.assertRaises(RepositoryException):
            self._sync()

        self.repo.mark_catalog_synced.assert_not_called()
        self.repo.unlock_catalog.assert_called_once()

    def test_the_run_is_logged(self, unused_now):
        """Start, progress, and the total by language at the end; an error with its trace"""
        with self.assertLogs(SERVICE, "INFO") as logs:
            self._sync()

        text = "\n".join(logs.output)
        self.assertIn("pokemon catalog synchronization started", text)
        self.assertIn("pokemon catalog (en): 3 cards stored", text)
        self.assertIn("finished", text)
        self.assertIn("5 cards (en 3, pt 2)", text)

        self.client.fail_on = ("en", 2)
        with self.assertLogs(SERVICE, "ERROR") as logs:
            with self.assertRaises(requests.ConnectionError):
                self._sync()

        self.assertIn("pokemon catalog synchronization failed", logs.output[0])
        self.assertIn("ConnectionError", logs.output[0])

    def test_a_language_that_comes_empty_is_not_recorded(self, unused_now):
        """An API answering 200 and no card is no catalog: the error reaches the
        caller (exit 1), nothing is recorded, and the lock is released"""
        for pages, portuguese, lang in (([[]], None, "en"), (None, [], "pt")):
            with self.subTest(lang=lang):
                self.repo.reset_mock()
                self.repo.try_lock_catalog.return_value = True
                self.repo.get_catalog_sizes.return_value = {}
                self.client = _FakeTcgdex(pages=pages, portuguese=portuguese)
                self.sut = CardCatalogService(repo=self.repo, clients={POKEMON: self.client})

                with self.assertRaises(CatalogTooSmallError):
                    self._sync()

                recorded = [c.args[1] for c in self.repo.mark_catalog_synced.call_args_list]
                self.assertEqual(recorded, [] if lang == "en" else ["en"])
                self.repo.unlock_catalog.assert_called_once()

    def test_a_language_cut_to_less_than_half_is_not_recorded(self, unused_now):
        """3 cards against 20000 stored before: the old record stands; 10000 of
        20000, which is half, is recorded"""
        self.repo.get_catalog_sizes.return_value = {"en": 20000, "pt": 2}
        self.client.pages["en"] = [[_card("a"), _card("b"), _card("c")]]

        with self.assertRaises(CatalogTooSmallError):
            self._sync()

        self.repo.mark_catalog_synced.assert_not_called()

        self.repo.get_catalog_sizes.return_value = {"en": 6, "pt": 4}
        self.assertEqual(self._sync(), CatalogSyncOutcome.SYNCED)
        self.assertEqual(self.repo.mark_catalog_synced.call_count, 2)

    def test_the_line_is_half_and_not_a_third(self, unused_now):
        """4 cards against 10 stored before is under half and refused (the line is not
        a third); against 8, exactly half, and against 7, it is recorded"""
        self.client.pages["en"] = [[_card("a"), _card("b"), _card("c"), _card("d")]]

        for before, refused in ((10, True), (8, False), (7, False)):
            with self.subTest(before=before):
                self.repo.reset_mock()
                self.repo.try_lock_catalog.return_value = True
                self.repo.get_catalog.return_value = {}
                self.repo.get_catalog_sizes.return_value = {"en": before, "pt": 1}

                if refused:
                    with self.assertRaises(CatalogTooSmallError):
                        self._sync()
                else:
                    self._sync()

                self.assertEqual(
                    [c.args[1] for c in self.repo.mark_catalog_synced.call_args_list],
                    [] if refused else ["en", "pt"],
                )

    def test_the_catalog_read_is_the_one_of_the_game(self, unused_now):
        """What was stored before, and when, are asked of this game"""
        self._sync()

        self.repo.get_catalog.assert_called_with(POKEMON)
        self.repo.get_catalog_sizes.assert_called_with(POKEMON)

    def test_the_busy_run_is_logged(self, unused_now):
        """It says why it left, and of which game"""
        self.repo.try_lock_catalog.return_value = False

        with self.assertLogs(SERVICE, "WARNING") as logs:
            self._sync()

        self.assertIn("Another pokemon catalog synchronization holds the lock", logs.output[0])
        self.assertTrue(logs.output[0].startswith("WARNING"))


@patch(f"{SERVICE}.datetime_utils.now", return_value=NOW)
class TestSevenGames(TestCase):
    """The job on all the games: each its own lock, languages, record and failure"""

    def setUp(self):
        self.repo = _repository()
        self.clients = {game: _FakeClient(game) for game in CATALOG_LANGUAGES}
        self.sut = CardCatalogService(repo=self.repo, clients=self.clients)
        for patcher in _floors():
            patcher.start()
            self.addCleanup(patcher.stop)

    def _recorded(self) -> list:
        """(game, language, cards) of every record, in order."""
        return [
            (c.args[0], c.args[1], c.args[2]) for c in self.repo.mark_catalog_synced.call_args_list
        ]

    def test_every_game_of_the_enum_has_a_catalog_and_a_floor_in_each_language(self, unused_now):
        """A game added to CardGame without a catalog would search the API forever"""
        self.assertEqual(set(CATALOG_LANGUAGES), set(CardGame))
        self.assertEqual(
            {game: tuple(floors) for game, floors in CATALOG_MIN_SIZE.items()}, CATALOG_LANGUAGES
        )
        self.assertEqual(
            CATALOG_LANGUAGES,
            {
                CardGame.POKEMON: ("en", "pt"),
                CardGame.MAGIC: ("en",),
                CardGame.YUGIOH: ("en", "pt"),
                CardGame.LORCANA: ("en",),
                CardGame.ONE_PIECE: ("en",),
                CardGame.RIFTBOUND: ("en",),
                CardGame.DIGIMON: ("en",),
            },
        )

    def test_it_syncs_the_seven_games_each_in_its_languages(self, unused_now):
        """Every client is asked for each of its languages, and each is recorded for its game"""
        outcomes = self.sut.sync()

        self.assertEqual(outcomes, {game: CatalogSyncOutcome.SYNCED for game in CardGame})
        self.assertEqual(
            self._recorded(),
            [(game, lang, 2) for game, langs in CATALOG_LANGUAGES.items() for lang in langs],
        )

        for game, client in self.clients.items():
            with self.subTest(game=game):
                self.assertEqual(
                    client.asked, [(lang, 1) for lang in CATALOG_LANGUAGES[game]]
                )

    def test_each_game_takes_and_releases_a_lock_of_its_own(self, unused_now):
        """Two games can load together, because each lock is its game's"""
        self.sut.sync()

        self.assertEqual(
            self.repo.try_lock_catalog.call_args_list, [call(game) for game in CATALOG_LANGUAGES]
        )
        self.assertEqual(
            self.repo.unlock_catalog.call_args_list, [call(game) for game in CATALOG_LANGUAGES]
        )

    def test_the_cards_are_stored_under_the_game_of_the_client(self, unused_now):
        """No game's cards written as another's"""
        self.sut.sync()

        for saved in self.repo.save_cards.call_args_list:
            self.assertTrue(all(card.game == saved.args[0] for card in saved.args[1]))

    def test_games_asks_for_some_only_and_the_others_are_not_even_locked(self, unused_now):
        """--game magic --game yugioh"""
        outcomes = self.sut.sync(games=[CardGame.YUGIOH, CardGame.MAGIC])

        self.assertEqual(
            outcomes,
            {CardGame.MAGIC: CatalogSyncOutcome.SYNCED, CardGame.YUGIOH: CatalogSyncOutcome.SYNCED},
        )
        self.assertEqual(
            self.repo.try_lock_catalog.call_args_list, [call(CardGame.MAGIC), call(CardGame.YUGIOH)]
        )

        for game in set(CardGame) - {CardGame.MAGIC, CardGame.YUGIOH}:
            self.assertEqual(self.clients[game].asked, [])

    def test_a_game_asked_twice_runs_once(self, unused_now):
        """--game magic --game magic"""
        self.sut.sync(games=[CardGame.MAGIC, CardGame.MAGIC])

        self.repo.try_lock_catalog.assert_called_once_with(CardGame.MAGIC)

    def test_a_game_that_fails_does_not_stop_the_others(self, unused_now):
        """Magic is down: it is FAILED, its lock is released, its languages are not
        recorded, and every other game is downloaded"""
        self.clients[CardGame.MAGIC].fail_on = ("en", 1)

        with self.assertLogs(SERVICE, "ERROR") as logs:
            outcomes = self.sut.sync()

        self.assertEqual(outcomes[CardGame.MAGIC], CatalogSyncOutcome.FAILED)
        self.assertEqual(
            {game for game, outcome in outcomes.items() if outcome == CatalogSyncOutcome.SYNCED},
            set(CardGame) - {CardGame.MAGIC},
        )
        self.assertNotIn(CardGame.MAGIC, [game for game, _, _ in self._recorded()])
        self.assertIn(CardGame.MAGIC, [c.args[0] for c in self.repo.unlock_catalog.call_args_list])
        self.assertIn("magic catalog synchronization failed", logs.output[0])

    def test_a_game_that_comes_under_its_floor_fails_alone(self, unused_now):
        """Four cards of Yu-Gi-Oh! against a floor of 5 in English: Yu-Gi-Oh! is FAILED
        with its English kept out of the record, and the games after it go on"""
        self.clients[CardGame.YUGIOH].pages = {
            "en": [[_card(f"y{i}", "en", CardGame.YUGIOH) for i in range(4)]],
            "pt": [[_card("p1", "pt", CardGame.YUGIOH)]],
        }

        with patch.dict(CATALOG_MIN_SIZE[CardGame.YUGIOH], {"en": 5}):
            with self.assertLogs(SERVICE, "ERROR"):
                outcomes = self.sut.sync()

        self.assertEqual(outcomes[CardGame.YUGIOH], CatalogSyncOutcome.FAILED)
        self.assertEqual(outcomes[CardGame.DIGIMON], CatalogSyncOutcome.SYNCED)
        self.assertNotIn(CardGame.YUGIOH, [game for game, _, _ in self._recorded()])

    def test_a_game_held_by_another_run_is_left_to_it_and_the_others_go_on(self, unused_now):
        """The lock of Lorcana is taken: BUSY, no request, no write for it"""
        self.repo.try_lock_catalog.side_effect = lambda game: game != CardGame.LORCANA

        outcomes = self.sut.sync()

        self.assertEqual(outcomes[CardGame.LORCANA], CatalogSyncOutcome.BUSY)
        self.assertEqual(self.clients[CardGame.LORCANA].asked, [])
        self.assertEqual(outcomes[CardGame.ONE_PIECE], CatalogSyncOutcome.SYNCED)
        self.assertNotIn(
            CardGame.LORCANA, [c.args[0] for c in self.repo.unlock_catalog.call_args_list]
        )

    def test_the_fifteen_days_hold_for_each_game_and_language(self, unused_now):
        """Magic synced yesterday is left alone; Yu-Gi-Oh! with Portuguese 15 days old and
        English a day old is downloaded; Pokémon never synced is downloaded"""
        recent, old = NOW - timedelta(days=1), NOW - CATALOG_MAX_AGE
        synced = {
            CardGame.MAGIC: {"en": recent},
            CardGame.YUGIOH: {"en": recent, "pt": old},
            CardGame.LORCANA: {"en": old},
            CardGame.ONE_PIECE: {"en": recent},
            CardGame.RIFTBOUND: {"en": recent},
            CardGame.DIGIMON: {"en": recent},
        }
        self.repo.get_catalog.side_effect = lambda game: synced.get(game, {})

        outcomes = self.sut.sync()

        self.assertEqual(
            {game for game, outcome in outcomes.items() if outcome == CatalogSyncOutcome.SYNCED},
            {CardGame.POKEMON, CardGame.YUGIOH, CardGame.LORCANA},
        )
        self.assertEqual(self.clients[CardGame.MAGIC].asked, [])
        # Only the language that is due: the English of Yu-Gi-Oh! is in date.
        self.assertEqual(self.clients[CardGame.YUGIOH].asked, [("pt", 1)])
        self.assertEqual(self.clients[CardGame.POKEMON].asked, [("en", 1), ("pt", 1)])
        self.assertEqual(
            {
                game
                for game, outcome in outcomes.items()
                if outcome == CatalogSyncOutcome.UP_TO_DATE
            },
            {CardGame.MAGIC, CardGame.ONE_PIECE, CardGame.RIFTBOUND, CardGame.DIGIMON},
        )

    def test_force_downloads_every_game_that_is_recent(self, unused_now):
        """--force"""
        self.repo.get_catalog.return_value = {"en": NOW, "pt": NOW}

        outcomes = self.sut.sync(force=True)

        self.assertEqual(set(outcomes.values()), {CatalogSyncOutcome.SYNCED})

    def test_the_sizes_before_are_those_of_the_game(self, unused_now):
        """A game is held to what it had, not to what another had"""
        self.sut.sync()

        self.assertEqual(
            self.repo.get_catalog_sizes.call_args_list, [call(game) for game in CATALOG_LANGUAGES]
        )

    def test_the_games_are_logged_each_with_its_name(self, unused_now):
        """The log of a night says which game did what"""
        with self.assertLogs(SERVICE, "INFO") as logs:
            self.sut.sync()

        text = "\n".join(logs.output)

        for game in CardGame:
            self.assertIn(f"{game.value} catalog synchronization started", text)
            self.assertIn(f"{game.value} catalog synchronization finished", text)


def _lots(game, prefix, counts, lang="en"):
    """Cards of a game in lots of these sizes, every api_id different."""
    ids = count()

    return [[_card(f"{prefix}{next(ids)}", lang, game) for _ in range(size)] for size in counts]


@patch(f"{SERVICE}.datetime_utils.now", return_value=NOW)
class TestFloorCountsDifferentCards(TestCase):
    """Item 9: the floor, the half of the last load and the record count api_ids, not items."""

    def setUp(self):
        self.repo = _repository()

    def _sync(self, pages, floor=300, before=0):
        """A Magic load whose English comes in these lots, with this floor."""
        self.repo.get_catalog_sizes.return_value = {"en": before} if before else {}
        client = _FakeClient(CardGame.MAGIC, {"en": pages})

        with patch.dict(CATALOG_MIN_SIZE[CardGame.MAGIC], {"en": floor}):
            return CardCatalogService(repo=self.repo, clients={CardGame.MAGIC: client}).sync_game(
                CardGame.MAGIC
            )

    def test_301_equal_cards_do_not_reach_a_floor_of_300(self, unused_now):
        """A source that repeats one card is no catalog: nothing is recorded or deleted"""
        pages = [[_card("same", game=CardGame.MAGIC)] * 301]

        with self.assertRaises(CatalogTooSmallError):
            self._sync(pages)

        self.repo.mark_catalog_synced.assert_not_called()
        self.repo.delete_stale_cards.assert_not_called()

    def test_600_items_of_300_different_cards_pass_and_the_record_says_300(self, unused_now):
        """The copies are written (the upsert takes them) but counted once"""
        cards = [_card(f"m{i}", game=CardGame.MAGIC) for i in range(300)]

        self.assertEqual(self._sync([cards, cards]), CatalogSyncOutcome.SYNCED)

        self.repo.mark_catalog_synced.assert_called_once_with(
            CardGame.MAGIC, "en", 300, synced_at=NOW
        )

    def test_half_of_the_last_load_is_counted_in_different_cards_too(self, unused_now):
        """300 items of 100 cards against 400 stored before is under half of it"""
        cards = [_card(f"m{i % 100}", game=CardGame.MAGIC) for i in range(300)]

        with self.assertRaises(CatalogTooSmallError):
            self._sync([cards], floor=100, before=400)

    def test_the_log_counts_different_cards(self, unused_now):
        """"N cards stored" is the number of api_ids so far."""
        cards = [_card(f"m{i % 5}", game=CardGame.MAGIC) for i in range(20)]

        with self.assertLogs(SERVICE, "INFO") as logs:
            self._sync([cards], floor=5)

        self.assertIn("(en): 5 cards stored", "\n".join(logs.output))


@patch(f"{SERVICE}.datetime_utils.now", return_value=NOW)
class TestCeiling(TestCase):
    """Item 11: a source that goes on without end is stopped, and is no catalog."""

    def setUp(self):
        self.repo = _repository()

    def _run(self, counts, floor=10, before=0):
        """A Magic load of lots of these sizes."""
        self.repo.get_catalog_sizes.return_value = {"en": before} if before else {}
        client = _FakeClient(CardGame.MAGIC, {"en": _lots(CardGame.MAGIC, "m", counts)})

        with patch.dict(CATALOG_MIN_SIZE[CardGame.MAGIC], {"en": floor}):
            return CardCatalogService(repo=self.repo, clients={CardGame.MAGIC: client}).sync_game(
                CardGame.MAGIC
            )

    def test_the_factor_is_four(self, unused_now):
        """Twice the real catalog of every game."""
        self.assertEqual(CATALOG_CEILING_FACTOR, 4)

    def test_exactly_the_ceiling_passes_and_one_more_does_not(self, unused_now):
        """Four times a floor of 10 is 40 items: 40 are recorded, 41 are an error"""
        self.assertEqual(self._run([20, 20]), CatalogSyncOutcome.SYNCED)
        self.repo.mark_catalog_synced.assert_called_once()
        self.repo.reset_mock()
        self.repo.try_lock_catalog.return_value = True
        self.repo.get_catalog_sizes.return_value = {}

        with self.assertRaisesRegex(ValueError, "more than 40 cards"):
            self._run([20, 21])

        self.repo.mark_catalog_synced.assert_not_called()
        self.repo.unlock_catalog.assert_called_once()

    def test_the_ceiling_is_absolute_whatever_the_last_load_was(self, unused_now):
        """A floor of 10 and 60 stored before: a ceiling of twice the last load would take 120
        items, and the source could grow its own ceiling; 40 pass and 41 do not"""
        self.assertEqual(self._run([40], before=60), CatalogSyncOutcome.SYNCED)

        with self.assertRaisesRegex(ValueError, "more than 40 cards"):
            self._run([20, 21], before=60)

    def test_a_catalog_past_three_quarters_of_the_ceiling_says_so(self, unused_now):
        """30 different cards of a ceiling of 40 are exactly 75%: quiet; 31 are close"""
        with self.assertNoLogs(SERVICE, "WARNING"):
            self._run([30])

        with self.assertLogs(SERVICE, "WARNING") as logs:
            self._run([31])

        self.assertIn("close to the ceiling", "\n".join(logs.output))
        self.assertIn("31 items of 40", "\n".join(logs.output))

    def _run_with_skipped(self, stored: int, skipped: int, game=CardGame.POKEMON):
        """A one-lot load of `stored` cards that the client says it left `skipped` items out of."""
        lot = CardList(_lots(game, "p", [stored])[0])
        lot.skipped = skipped
        self.repo.get_catalog_sizes.return_value = {}
        # The Portuguese catalog of Pokémon is due with the English one: its floor, no more.
        portuguese = _lots(game, "q", [CATALOG_MIN_SIZE[game]["pt"]], "pt")
        client = _FakeClient(game, {"en": [lot], "pt": portuguese})

        return CardCatalogService(repo=self.repo, clients={game: client}).sync_game(game)

    def test_the_warning_counts_the_items_and_not_only_the_cards_stored(self, unused_now):
        """Pokémon en, floor 10,000 and ceiling 40,000: 10,001 stored and 29,000 left out are
        39,001 items and warn; the same 10,001 with none left out are 25% and do not"""
        with self.assertLogs(SERVICE, "WARNING") as logs:
            self.assertEqual(self._run_with_skipped(10_001, 29_000), CatalogSyncOutcome.SYNCED)

        self.assertIn("39001 items of 40000", "\n".join(logs.output))

        with self.assertNoLogs(SERVICE, "WARNING"):
            self.assertEqual(self._run_with_skipped(10_001, 0), CatalogSyncOutcome.SYNCED)

    def test_exactly_three_quarters_of_the_items_is_quiet_and_one_more_warns(self, unused_now):
        """Of a ceiling of 40,000: 30,000 items (10,000 stored, 20,000 left out) do not warn,
        30,001 do"""
        with self.assertNoLogs(SERVICE, "WARNING"):
            self._run_with_skipped(10_000, 20_000)

        with self.assertLogs(SERVICE, "WARNING"):
            self._run_with_skipped(10_000, 20_001)

    def test_the_items_a_client_discarded_count_toward_the_ceiling(self, unused_now):
        """A source of only bad cards yields empty lots with `skipped`: it reaches the ceiling
        instead of turning for ever"""
        turns = []

        class OnlyBad:
            """A client whose every lot is empty, with a thousand items thrown away."""

            @staticmethod
            def iter_catalog(lang):  # pylint: disable=unused-argument
                for turn in range(10_000):
                    turns.append(turn)
                    lot = CardList()
                    lot.skipped = 1000

                    yield lot

                raise AssertionError("the ceiling did not stop the load")

        with patch.dict(CATALOG_MIN_SIZE[CardGame.MAGIC], {"en": 1000}):
            with self.assertRaisesRegex(ValueError, "more than 4000 cards"):
                CardCatalogService(
                    repo=self.repo, clients={CardGame.MAGIC: OnlyBad()}
                ).sync_game(CardGame.MAGIC)

        self.assertEqual(len(turns), 5)
        self.repo.mark_catalog_synced.assert_not_called()

    def test_the_ceiling_is_a_factor_of_the_floor_and_not_the_floor(self, unused_now):
        """11 items against a floor of 10 are fine: a ceiling of the floor itself would stop them"""
        self.assertEqual(self._run([11]), CatalogSyncOutcome.SYNCED)

    def test_a_source_with_no_end_stops_at_the_ceiling(self, unused_now):
        """An endless stream of different cards: the load stops at the lot that passes 40, which
        is not stored"""
        stored = []
        self.repo.save_cards.side_effect = lambda game, lot, fetched_at: stored.append(len(lot))

        class Endless:
            """A client whose catalog never ends."""

            @staticmethod
            def iter_catalog(lang):
                ids = count()

                for _ in range(CATALOG_CEILING_FACTOR * 10 + 10):
                    yield [_card(f"m{next(ids)}", lang, CardGame.MAGIC) for _ in range(15)]

                raise AssertionError("the ceiling did not stop the load")

        with patch.dict(CATALOG_MIN_SIZE[CardGame.MAGIC], {"en": 10}):
            with self.assertRaises(ValueError):
                CardCatalogService(
                    repo=self.repo, clients={CardGame.MAGIC: Endless()}
                ).sync_game(CardGame.MAGIC)

        self.assertEqual(stored, [15, 15])
        self.repo.mark_catalog_synced.assert_not_called()
        # Only what the load created is cleaned (see TestACeilingCleansWhatTheLoadCreated).
        self.repo.delete_stale_cards.assert_called_once()


@patch(f"{SERVICE}.datetime_utils.now", return_value=NOW)
class TestACeilingCleansWhatTheLoadCreated(TestCase):
    """A load refused for passing the ceiling deletes the cards it created, and only that load."""

    def setUp(self):
        self.repo = _repository()

    def _run(self, counts, game=CardGame.MAGIC, floor=10, client=None):
        """A load of lots of these sizes (a ceiling of four times the floor)."""
        client = client or _FakeClient(game, {"en": _lots(game, "m", counts)})

        with patch.dict(CATALOG_MIN_SIZE[game], {"en": floor}):
            return CardCatalogService(repo=self.repo, clients={game: client}).sync_game(game)

    def test_the_refused_load_deletes_what_it_created_and_nothing_older(self, unused_now):
        """The cards stamped with the moment of the run (one microsecond more than the moment is
        the bound), with an id above the highest one before it, as many as the ceiling allows"""
        with self.assertRaises(ValueError):
            self._run([20, 20, 5])

        self.repo.delete_stale_cards.assert_called_once_with(
            CardGame.MAGIC,
            "en",
            before=NOW + timedelta(microseconds=1),
            limit=CATALOG_CEILING_FACTOR * 10,
            after_id=FIRST_ID,
            since=NOW,
        )
        self.repo.mark_catalog_synced.assert_not_called()
        self.repo.unlock_catalog.assert_called_once()

    def test_the_cleaning_comes_after_the_lots_that_were_stored_and_before_the_error(
        self, unused_now
    ):
        """The lot that passes the ceiling is not stored, and the cleaning is the last write"""
        with self.assertRaises(ValueError):
            self._run([20, 20, 5])

        names = [
            m[0] for m in self.repo.method_calls if m[0] in ("save_cards", "delete_stale_cards")
        ]

        self.assertEqual(names, ["save_cards", "save_cards", "delete_stale_cards"])

    def test_the_log_says_how_many_were_deleted(self, unused_now):
        """A warning with the number, for whoever reads the cron log"""
        self.repo.delete_stale_cards.return_value = 37

        with self.assertLogs(SERVICE, "WARNING") as logs:
            with self.assertRaises(ValueError):
                self._run([20, 20, 5])

        self.assertIn("37 cards the refused load had created were deleted", "\n".join(logs.output))

    def test_a_load_that_comes_short_never_cleans(self, unused_now):
        """The cards it stored are valid and the next upsert takes them again"""
        with self.assertRaises(CatalogTooSmallError):
            self._run([5])

        self.repo.delete_stale_cards.assert_not_called()

    def test_a_failure_of_the_source_never_cleans(self, unused_now):
        """Nor does a network error halfway"""
        client = _FakeClient(
            CardGame.MAGIC, {"en": _lots(CardGame.MAGIC, "m", [20, 20])}, fail_on=("en", 2)
        )

        with self.assertRaises(requests.ConnectionError):
            self._run([], client=client)

        self.repo.delete_stale_cards.assert_not_called()

    def test_a_cleaning_that_fails_still_ends_in_the_error_of_the_ceiling(self, unused_now):
        """The load is refused either way: the ValueError is the one that reaches the caller, the
        failure of the cleaning is logged, and the lock is let go"""
        self.repo.delete_stale_cards.side_effect = RepositoryException("boom")

        with self.assertLogs(SERVICE, "ERROR") as logs:
            with self.assertRaisesRegex(ValueError, "more than 40 cards"):
                self._run([20, 20, 5])

        self.assertIn("could not be deleted", "\n".join(logs.output))
        self.repo.unlock_catalog.assert_called_once()

    def test_the_first_id_is_read_once_before_the_first_write_whatever_the_languages(
        self, unused_now
    ):
        """Pokémon loads two languages after one reading; the Portuguese one that is refused
        cleans its own language only, from the same id"""
        client = _FakeClient(
            POKEMON,
            {"en": _lots(POKEMON, "e", [20]), "pt": _lots(POKEMON, "p", [20, 21], "pt")},
        )

        with patch.dict(CATALOG_MIN_SIZE[POKEMON], {"en": 10, "pt": 10}):
            with self.assertRaises(ValueError):
                CardCatalogService(repo=self.repo, clients={POKEMON: client}).sync_game(POKEMON)

        names = [m[0] for m in self.repo.method_calls]

        self.repo.last_card_id.assert_called_once_with()
        self.assertLess(names.index("last_card_id"), names.index("save_cards"))
        self.assertEqual(
            self.repo.delete_stale_cards.call_args_list[-1],
            call(
                POKEMON,
                "pt",
                before=NOW + timedelta(microseconds=1),
                limit=CATALOG_CEILING_FACTOR * 10,
                after_id=FIRST_ID,
                since=NOW,
            ),
        )


@patch(f"{SERVICE}.datetime_utils.now", return_value=NOW)
class TestStaleCardsAreDeleted(TestCase):
    """Item 4: what two loads in a row did not bring is deleted, after the floor and before the
    record."""

    def setUp(self):
        self.repo = _repository()
        self.client = _FakeClient(POKEMON)
        self.sut = CardCatalogService(repo=self.repo, clients={POKEMON: self.client})
        for patcher in _floors():
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_the_window_is_two_loads_that_is_thirty_days(self, unused_now):
        """A card must miss two loads of 15 days to go."""
        self.assertEqual(CATALOG_STALE_AFTER, timedelta(days=30))
        self.assertEqual(CATALOG_STALE_AFTER, 2 * CATALOG_MAX_AGE)

    def test_it_deletes_each_language_after_its_floor_and_before_its_record(self, unused_now):
        """The order of the calls of one language: stores, delete, record. The language is the one
        that just finished, and the moment is the start of the run minus the window"""
        self.repo.delete_stale_cards.return_value = 7

        with self.assertLogs(SERVICE, "INFO") as logs:
            self.sut.sync_game(POKEMON)

        names = [m[0] for m in self.repo.method_calls]
        english = names.index("delete_stale_cards")
        self.assertEqual(
            names[english - 1 : english + 2],
            ["save_cards", "delete_stale_cards", "mark_catalog_synced"],
        )
        self.assertEqual(
            self.repo.delete_stale_cards.call_args_list,
            [
                call(POKEMON, "en", before=NOW - timedelta(days=30), limit=1),
                call(POKEMON, "pt", before=NOW - timedelta(days=30), limit=1),
            ],
        )
        self.assertIn("(en): 7 cards no longer in the source deleted", "\n".join(logs.output))

    def test_one_load_deletes_a_tenth_of_the_language_at_most(self, unused_now):
        """The limit is 10% of the different cards of the load, and at least one"""
        for size, limit in ((1, 1), (9, 1), (10, 1), (19, 1), (20, 2), (55, 5)):
            with self.subTest(size=size):
                self.repo.reset_mock()
                client = _FakeClient(
                    POKEMON, {"en": [_lots(POKEMON, "c", [size])[0]], "pt": [[_card("p")]]}
                )

                with patch.dict(CATALOG_MIN_SIZE[POKEMON], {"en": size}):
                    CardCatalogService(repo=self.repo, clients={POKEMON: client}).sync_game(POKEMON)

                self.assertEqual(
                    self.repo.delete_stale_cards.call_args_list[0].kwargs["limit"], limit
                )

    def test_deleting_the_most_a_load_may_is_a_warning(self, unused_now):
        """The rest waits for the next load, and the log says so; less than the most is quiet"""
        self.repo.delete_stale_cards.return_value = 1

        with self.assertLogs(SERVICE, "WARNING") as logs:
            self.sut.sync_game(POKEMON)

        self.assertIn("the most one load may", "\n".join(logs.output))
        self.repo.delete_stale_cards.return_value = 0

        with self.assertNoLogs(SERVICE, "WARNING"):
            self.sut.sync_game(POKEMON, force=True)

    def test_every_card_is_stamped_with_the_moment_of_the_run(self, now):
        """The stamp is what the delete reads: the start of the run, not the clock at each lot"""
        now.side_effect = [NOW + timedelta(hours=hour) for hour in range(50)]

        self.sut.sync_game(POKEMON)

        self.assertEqual(
            {c.kwargs["fetched_at"] for c in self.repo.save_cards.call_args_list}, {NOW}
        )
        self.assertEqual(
            {c.kwargs["synced_at"] for c in self.repo.mark_catalog_synced.call_args_list}, {NOW}
        )
        self.assertEqual(
            {c.kwargs["before"] for c in self.repo.delete_stale_cards.call_args_list},
            {NOW - CATALOG_STALE_AFTER},
        )

    def test_a_language_under_the_floor_deletes_nothing(self, unused_now):
        """A source that came short is the one that must not take cards away"""
        with patch.dict(CATALOG_MIN_SIZE[POKEMON], {"en": 5}):
            with self.assertRaises(CatalogTooSmallError):
                self.sut.sync_game(POKEMON)

        self.repo.delete_stale_cards.assert_not_called()
        self.repo.mark_catalog_synced.assert_not_called()

    def test_a_failure_of_the_source_halfway_deletes_nothing(self, unused_now):
        """Nor does a load that did not finish"""
        self.client.fail_on = ("en", 1)

        with self.assertRaises(requests.ConnectionError):
            self.sut.sync_game(POKEMON)

        self.repo.delete_stale_cards.assert_not_called()

    def test_a_delete_that_fails_leaves_the_language_unrecorded(self, unused_now):
        """So the next day does it all again"""
        self.repo.delete_stale_cards.side_effect = RepositoryException("boom")

        with self.assertRaises(RepositoryException):
            self.sut.sync_game(POKEMON)

        self.repo.mark_catalog_synced.assert_not_called()
        self.repo.unlock_catalog.assert_called_once()

    def test_only_the_languages_of_the_catalog_are_ever_deleted(self, unused_now):
        """Magic loads English; the Portuguese rows it holds come from searches and are not
        its catalog's"""
        magic = _FakeClient(CardGame.MAGIC)
        sut = CardCatalogService(repo=self.repo, clients={CardGame.MAGIC: magic})

        sut.sync_game(CardGame.MAGIC)

        self.assertEqual(
            self.repo.delete_stale_cards.call_args_list,
            [call(CardGame.MAGIC, "en", before=NOW - CATALOG_STALE_AFTER, limit=1)],
        )


@patch(f"{SERVICE}.datetime_utils.now", return_value=NOW)
class TestOnlyTheLanguagesDue(TestCase):
    """Item 12: each language has its own 15 days, and a failed one does not redo the other."""

    def setUp(self):
        self.repo = _repository()
        for patcher in _floors():
            patcher.start()
            self.addCleanup(patcher.stop)

    def _asked(self, game, synced, force=False):
        """The (language, page) the client was asked for."""
        client = _FakeClient(game)
        self.repo.get_catalog.return_value = synced

        CardCatalogService(repo=self.repo, clients={game: client}).sync_game(game, force=force)

        return client.asked

    def test_yugioh_english_in_date_and_portuguese_missing_asks_only_for_portuguese(
        self, unused_now
    ):
        """The 21 MB of English is not downloaded again because Portuguese failed"""
        asked = self._asked(CardGame.YUGIOH, {"en": NOW - timedelta(days=1)})

        self.assertEqual(asked, [("pt", 1)])

    def test_yugioh_portuguese_in_date_and_english_old_asks_only_for_english(self, unused_now):
        """And the other way round"""
        asked = self._asked(
            CardGame.YUGIOH, {"en": NOW - CATALOG_MAX_AGE, "pt": NOW - timedelta(days=1)}
        )

        self.assertEqual(asked, [("en", 1)])

    def test_pokemon_portuguese_due_takes_english_with_it(self, unused_now):
        """The Portuguese cards are made from the English ones (CATALOG_NEEDS)"""
        asked = self._asked(
            POKEMON, {"en": NOW - timedelta(days=1), "pt": NOW - CATALOG_MAX_AGE}
        )

        self.assertEqual(asked, [("en", 1), ("pt", 1)])

    def test_pokemon_english_due_and_portuguese_in_date_asks_only_for_english(self, unused_now):
        """English does not need Portuguese"""
        asked = self._asked(
            POKEMON, {"en": NOW - CATALOG_MAX_AGE, "pt": NOW - timedelta(days=1)}
        )

        self.assertEqual(asked, [("en", 1)])

    def test_force_asks_for_every_language(self, unused_now):
        """--force ignores the 15 days of all of them"""
        recent = NOW - timedelta(days=1)

        self.assertEqual(
            self._asked(CardGame.YUGIOH, {"en": recent, "pt": recent}, force=True),
            [("en", 1), ("pt", 1)],
        )

    def test_the_only_dependency_is_the_one_of_pokemon(self, unused_now):
        """A table written down, not a rule for everyone"""
        self.assertEqual(CATALOG_NEEDS, {(POKEMON, "pt"): "en"})

    def test_a_failed_portuguese_leaves_the_next_run_with_portuguese_only(self, unused_now):
        """Yu-Gi-Oh!: English recorded, Portuguese under its floor: the day after, the
        English is in date and no request is made for it"""
        client = _FakeClient(CardGame.YUGIOH)
        client.pages["pt"] = []
        sut = CardCatalogService(repo=self.repo, clients={CardGame.YUGIOH: client})

        with self.assertRaises(CatalogTooSmallError):
            sut.sync_game(CardGame.YUGIOH)

        self.repo.mark_catalog_synced.assert_called_once_with(
            CardGame.YUGIOH, "en", 2, synced_at=NOW
        )
        client.asked.clear()
        client.pages["pt"] = [[_card("p1", "pt", CardGame.YUGIOH)]]
        self.repo.get_catalog.return_value = {"en": NOW}

        sut.sync_game(CardGame.YUGIOH)

        self.assertEqual(client.asked, [("pt", 1)])


class TestDeadline(TestCase):
    """Item 11: a game that takes too long fails, the others go on, and the lock is let go."""

    def test_the_deadline_is_45_minutes(self):
        """The slowest load measured was 375 s."""
        self.assertEqual(CATALOG_GAME_DEADLINE_SECONDS, 45 * 60)

    def test_with_no_setitimer_there_is_no_deadline(self):
        """Windows: the block runs, and no handler is installed"""
        with patch.object(card_catalog_service, "signal", SimpleNamespace()):
            with _deadline(0.01):
                time.sleep(0.05)

    def test_outside_the_main_thread_there_is_no_deadline(self):
        """SIGALRM goes to the main thread only; a thread must not touch the handler"""
        seen = []

        def run():
            with patch.object(card_catalog_service.signal, "signal") as handler:
                with _deadline(0.01):
                    time.sleep(0.05)

                seen.append(handler.called)

        worker = threading.Thread(target=run)
        worker.start()
        worker.join()

        self.assertEqual(seen, [False])

    @skipUnless(hasattr(signal, "setitimer"), "needs SIGALRM (Linux)")
    def test_a_block_that_takes_too_long_gets_a_timeout_and_the_alarm_is_cleared(self):
        """The alarm goes off inside the block, and afterwards there is none and the old handler
        is back"""
        before = signal.getsignal(signal.SIGALRM)

        with self.assertRaises(TimeoutError):
            with _deadline(0.2):
                time.sleep(5)

        self.assertEqual(signal.getitimer(signal.ITIMER_REAL), (0.0, 0.0))
        self.assertIs(signal.getsignal(signal.SIGALRM), before)

    @skipUnless(hasattr(signal, "setitimer"), "needs SIGALRM (Linux)")
    def test_the_event_says_the_deadline_was_what_stopped_the_block(self):
        """Set before the TimeoutError leaves the handler, and not set for a block that ends
        in time or fails on its own"""
        with _deadline(30) as in_time:
            pass

        with self.assertRaises(ValueError):
            with _deadline(30) as failed:
                raise ValueError("not the deadline")

        with self.assertRaises(TimeoutError):
            with _deadline(0.1) as expired:
                time.sleep(5)

        self.assertFalse(in_time.is_set())
        self.assertFalse(failed.is_set())
        self.assertTrue(expired.is_set())

    def test_without_a_deadline_the_event_is_never_set(self):
        """Windows or a thread: the block runs and the event stays quiet"""
        with patch.object(card_catalog_service, "signal", SimpleNamespace()):
            with _deadline(0.01) as expired:
                time.sleep(0.05)

        self.assertFalse(expired.is_set())

    @skipUnless(hasattr(signal, "setitimer"), "needs SIGALRM (Linux)")
    def test_a_server_that_drips_a_byte_every_half_second_is_stopped_by_the_deadline(self):
        """The timeout of `requests` is for each wait on the socket and never trips on a byte
        now and then: only the deadline ends it. FAILED in under 3 s with a deadline of 1 s,
        the lock let go, the log with the phrase of the deadline, the alarm cleared"""

        class Drip(BaseHTTPRequestHandler):
            """One byte of an endless body every half second."""

            def do_GET(self):  # pylint: disable=invalid-name
                """Answer 200 and drip."""
                self.send_response(200)
                self.send_header("Content-Length", "100000")
                self.end_headers()

                try:
                    for _ in range(100):
                        self.wfile.write(b"x")
                        self.wfile.flush()
                        time.sleep(0.5)
                except OSError:
                    pass

            def log_message(self, *args):  # pylint: disable=arguments-differ
                """No noise."""

        server = ThreadingHTTPServer(("127.0.0.1", 0), Drip)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        class Dripping:
            """A client that reads the body of the local server, as a download does."""

            @staticmethod
            def iter_catalog(lang):  # pylint: disable=unused-argument
                with requests.get(
                    f"http://127.0.0.1:{server.server_port}/", stream=True, timeout=10
                ) as response:
                    for piece in response.iter_content(chunk_size=1):
                        yield [_card(piece.decode(), game=CardGame.MAGIC)]

        repo = _repository()
        sut = CardCatalogService(repo=repo, clients={CardGame.MAGIC: Dripping()})
        for patcher in _floors():
            patcher.start()
            self.addCleanup(patcher.stop)
        started = time.monotonic()

        with patch.object(card_catalog_service, "CATALOG_GAME_DEADLINE_SECONDS", 1):
            with self.assertLogs(SERVICE, "ERROR") as logs:
                outcomes = sut.sync(games=[CardGame.MAGIC])

        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual(outcomes[CardGame.MAGIC], CatalogSyncOutcome.FAILED)
        self.assertIn(
            "magic catalog synchronization stopped by the deadline of 1 s.", "\n".join(logs.output)
        )
        repo.unlock_catalog.assert_called_once_with(CardGame.MAGIC)
        repo.mark_catalog_synced.assert_not_called()
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL), (0.0, 0.0))

    def test_a_failure_with_no_deadline_does_not_say_the_deadline_stopped_it(self):
        """A language that comes short raises with the event quiet: the log has the failure, and
        not the phrase of the deadline"""
        repo = _repository()
        client = _FakeClient(CardGame.MAGIC, {"en": [[_card("m1", game=CardGame.MAGIC)]]})
        sut = CardCatalogService(repo=repo, clients={CardGame.MAGIC: client})

        with self.assertLogs(SERVICE, "ERROR") as logs:
            with self.assertRaises(CatalogTooSmallError):
                sut.sync_game(CardGame.MAGIC)

        self.assertIn("synchronization failed", "\n".join(logs.output))
        self.assertNotIn("stopped by the deadline", "\n".join(logs.output))

    def test_a_failure_after_the_deadline_expired_says_so_whatever_the_error(self):
        """The event is set and the error is another (the read error of `requests` when the
        alarm falls inside the download): the log has the phrase of the deadline"""

        @contextmanager
        def expired_deadline(unused_seconds):
            event = threading.Event()
            event.set()

            yield event

        repo = _repository()
        client = _FakeClient(
            CardGame.MAGIC, {"en": [[_card("m1", game=CardGame.MAGIC)]]}, fail_on=("en", 1)
        )
        sut = CardCatalogService(repo=repo, clients={CardGame.MAGIC: client})

        with patch.object(card_catalog_service, "_deadline", expired_deadline):
            with self.assertLogs(SERVICE, "ERROR") as logs:
                with self.assertRaises(requests.ConnectionError):
                    sut.sync_game(CardGame.MAGIC)

        self.assertIn(
            "magic catalog synchronization stopped by the deadline of 2700 s.",
            "\n".join(logs.output),
        )

    @skipUnless(hasattr(signal, "setitimer"), "needs SIGALRM (Linux)")
    def test_a_block_in_time_leaves_no_alarm(self):
        """Nothing fires later in the process."""
        with _deadline(30):
            pass

        self.assertEqual(signal.getitimer(signal.ITIMER_REAL), (0.0, 0.0))

    @skipUnless(hasattr(signal, "setitimer"), "needs SIGALRM (Linux)")
    def test_a_slow_game_fails_in_time_releases_its_lock_and_the_others_go_on(self):
        """A source that gives a page every 5 s, a deadline of 0.2 s: Magic is FAILED in under 2
        s with its lock released, and Digimon still loads"""
        repo = _repository()
        clients = {
            CardGame.MAGIC: _FakeClient(CardGame.MAGIC, sleep=5),
            CardGame.DIGIMON: _FakeClient(CardGame.DIGIMON),
        }
        sut = CardCatalogService(repo=repo, clients=clients)
        started = time.monotonic()

        with patch.object(card_catalog_service, "CATALOG_GAME_DEADLINE_SECONDS", 0.2):
            for patcher in _floors():
                patcher.start()
                self.addCleanup(patcher.stop)

            with self.assertLogs(SERVICE, "ERROR") as logs:
                outcomes = sut.sync(games=[CardGame.MAGIC, CardGame.DIGIMON])

        self.assertIn(
            "magic catalog synchronization stopped by the deadline of", "\n".join(logs.output)
        )

        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(outcomes[CardGame.MAGIC], CatalogSyncOutcome.FAILED)
        self.assertEqual(outcomes[CardGame.DIGIMON], CatalogSyncOutcome.SYNCED)
        self.assertIn(call(CardGame.MAGIC), repo.unlock_catalog.call_args_list)
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL), (0.0, 0.0))
        repo.mark_catalog_synced.assert_called_once()


class _FakeSignals:
    """The `signal` module, with a timer that never runs: what `_deadline` asked of it, in order."""

    SIGALRM = "SIGALRM"
    ITIMER_REAL = "ITIMER_REAL"

    def __init__(self):
        self.handlers = {"SIGALRM": "the handler from before"}
        self.timers = []

    def signal(self, signum, handler):
        """Install a handler, give back the one that was."""
        previous, self.handlers[signum] = self.handlers[signum], handler

        return previous

    def ring(self, signum):
        """The alarm going off: the handler installed for `signum` runs."""
        self.handlers[signum](signum, None)

    def setitimer(self, which, seconds):
        """Record the timer asked for."""
        self.timers.append((which, seconds))


class TestDeadlineAskedOfTheSystem(TestCase):
    """`_deadline` against a `signal` module that does not run a clock, so what it asks (and gives
    back) is read as it is, on any system and under any load. The alarm itself, that really goes
    off, is in `TestDeadline` above (Linux)."""

    def setUp(self):
        self.signals = _FakeSignals()
        patcher = patch.object(card_catalog_service, "signal", self.signals)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_it_sets_the_alarm_for_the_seconds_given_and_clears_it_and_the_handler_at_the_end(self):
        """In time: a timer of exactly 30 s, then a timer of 0 and the old handler back, with the
        event quiet"""
        with _deadline(30) as expired:
            self.assertEqual(self.signals.timers, [("ITIMER_REAL", 30)])
            self.assertNotEqual(
                self.signals.handlers["SIGALRM"], "the handler from before"
            )

        self.assertEqual(self.signals.timers, [("ITIMER_REAL", 30), ("ITIMER_REAL", 0)])
        self.assertEqual(self.signals.handlers["SIGALRM"], "the handler from before")
        self.assertFalse(expired.is_set())

    def test_the_handler_sets_the_event_the_block_got_and_raises_a_timeout_error(self):
        """The alarm going off: the event that was handed over is set, and the error says the
        seconds"""
        with self.assertRaisesRegex(TimeoutError, "more than 30 s"):
            with _deadline(30) as expired:
                self.signals.ring("SIGALRM")

        self.assertTrue(expired.is_set())
        self.assertEqual(self.signals.timers[-1], ("ITIMER_REAL", 0))
        self.assertEqual(self.signals.handlers["SIGALRM"], "the handler from before")

    def test_a_block_that_fails_on_its_own_clears_the_alarm_too(self):
        """Whatever error leaves the block: no timer left, no handler left"""
        with self.assertRaises(ValueError):
            with _deadline(30):
                raise ValueError("not the deadline")

        self.assertEqual(self.signals.timers[-1], ("ITIMER_REAL", 0))
        self.assertEqual(self.signals.handlers["SIGALRM"], "the handler from before")

    def test_a_thread_that_is_not_the_main_one_asks_nothing_of_the_system(self):
        """SIGALRM goes to the main thread only: here the handler is not installed and no timer
        is set, and the event stays quiet"""
        seen = []

        def run():
            with _deadline(30) as expired:
                seen.append((list(self.signals.timers), expired.is_set()))

        worker = threading.Thread(target=run)
        worker.start()
        worker.join()

        self.assertEqual(seen, [([], False)])
        self.assertEqual(self.signals.timers, [])
        self.assertEqual(self.signals.handlers["SIGALRM"], "the handler from before")


@patch(f"{SERVICE}.datetime_utils.now", return_value=NOW)
class TestCatalogFloor(TestCase):
    """The fewest cards a language of a game may come with, first load or not"""

    def setUp(self):
        self.repo = _repository()

    def _sync(self, english: int, portuguese: int) -> CatalogSyncOutcome:
        """A run of Pokémon whose API has these many cards in each language."""
        client = _FakeTcgdex(
            pages=[[_card(f"e{i}") for i in range(english)]],
            portuguese=[_card(f"p{i}", "pt") for i in range(portuguese)],
        )

        return CardCatalogService(repo=self.repo, clients={POKEMON: client}).sync_game(POKEMON)

    def _recorded(self) -> list:
        """The languages recorded as complete, in order."""
        return [c.args[1] for c in self.repo.mark_catalog_synced.call_args_list]

    def test_the_floors_are_about_half_of_what_each_api_had_on_7_11(self, unused_now):
        """Measured on 07/11/2026: Magic 35062 (extras out), Yu-Gi-Oh! 14656 and 10887, Lorcana 2720
        names (one print for each, case and quotes apart), One Piece 5009, Riftbound 1451,
        Digimon 4586, Pokémon 21432 and 14189"""
        self.assertEqual(
            CATALOG_MIN_SIZE,
            {
                CardGame.POKEMON: {"en": 10_000, "pt": 7_000},
                CardGame.MAGIC: {"en": 17_000},
                CardGame.YUGIOH: {"en": 7_000, "pt": 5_000},
                CardGame.LORCANA: {"en": 1_400},
                CardGame.ONE_PIECE: {"en": 2_500},
                CardGame.RIFTBOUND: {"en": 700},
                CardGame.DIGIMON: {"en": 2_300},
            },
        )

    def test_every_real_size_is_between_45_and_60_percent_of_its_ceiling(self, unused_now):
        """The ceiling is four times the floor: a real catalog at 71% of it (Pokémon in Portuguese
        with a floor of 5,000) would be warned about on the first growth, and one under 45% has a
        floor that catches nothing. Sizes of 07/11/2026"""
        real = {
            (CardGame.POKEMON, "en"): 21_432,
            (CardGame.POKEMON, "pt"): 14_189,
            (CardGame.MAGIC, "en"): 35_062,
            (CardGame.YUGIOH, "en"): 14_656,
            (CardGame.YUGIOH, "pt"): 10_887,
            (CardGame.LORCANA, "en"): 2_720,
            (CardGame.ONE_PIECE, "en"): 5_009,
            (CardGame.RIFTBOUND, "en"): 1_451,
            (CardGame.DIGIMON, "en"): 4_586,
        }

        self.assertEqual(
            set(real), {(g, lang) for g, floors in CATALOG_MIN_SIZE.items() for lang in floors}
        )

        for (game, lang), size in real.items():
            with self.subTest(game=game, lang=lang):
                share = size / (CATALOG_CEILING_FACTOR * CATALOG_MIN_SIZE[game][lang])

                self.assertGreater(share, 0.45)
                self.assertLess(share, 0.60)

    def test_a_first_load_of_50_cards_is_refused(self, unused_now):
        """Nothing stored before to compare with: the floor is all there is"""
        with self.assertRaises(CatalogTooSmallError):
            self._sync(50, 5_000)

        self.assertEqual(self._recorded(), [])
        self.repo.unlock_catalog.assert_called_once()

    def test_english_over_the_floor_and_three_in_portuguese_records_only_english(
        self, unused_now
    ):
        """The language that came right stays recorded, the other does not"""
        with self.assertRaises(CatalogTooSmallError):
            self._sync(10_000, 3)

        self.assertEqual(self._recorded(), ["en"])

    def test_exactly_the_floor_passes_and_one_under_does_not_in_every_language_of_every_game(
        self, unused_now
    ):
        """For each game and language: the floor itself is recorded, one card less is not, and
        the languages before it stay recorded"""
        for game, floors in CATALOG_MIN_SIZE.items():
            for lang, floor in floors.items():
                for total in (floor, floor - 1):
                    with self.subTest(game=game, lang=lang, total=total):
                        self.repo.reset_mock()
                        self.repo.try_lock_catalog.return_value = True
                        self.repo.get_catalog.return_value = {}
                        self.repo.get_catalog_sizes.return_value = {}
                        pages = {
                            other: [[_card(f"{other}{i}", other, game) for i in range(
                                total if other == lang else other_floor)]]
                            for other, other_floor in floors.items()
                        }
                        sut = CardCatalogService(
                            repo=self.repo, clients={game: _FakeClient(game, pages)}
                        )

                        if total == floor:
                            self.assertEqual(sut.sync_game(game), CatalogSyncOutcome.SYNCED)
                            self.assertEqual(self._recorded(), list(floors))
                        else:
                            with self.assertRaises(CatalogTooSmallError):
                                sut.sync_game(game)

                            self.assertEqual(
                                self._recorded(), list(floors)[: list(floors).index(lang)]
                            )

    def test_each_language_is_held_to_the_size_it_had_before(self, unused_now):
        """English 4 of 6 stored before is fine; Portuguese 4 of 20 is over the floor (2) and
        under half of what it was: only English is recorded, with the total it came with"""
        with patch.dict(CATALOG_MIN_SIZE[POKEMON], {"en": 2, "pt": 2}):
            self.repo.get_catalog_sizes.return_value = {"en": 6, "pt": 20}

            with self.assertRaises(CatalogTooSmallError):
                self._sync(4, 4)

        self.assertEqual(
            self.repo.mark_catalog_synced.call_args_list,
            [call(POKEMON, "en", 4, synced_at=NOW)],
        )

    def test_the_line_is_the_greater_of_the_floor_and_half_of_before(self, unused_now):
        """Floor 4: 4 of 6 stored before passes (half is 3); 4 of 10 does not (half is 5)"""
        with patch.dict(CATALOG_MIN_SIZE[POKEMON], {"en": 4, "pt": 1}):
            self.repo.get_catalog_sizes.return_value = {"en": 6}
            self.assertEqual(self._sync(4, 2), CatalogSyncOutcome.SYNCED)

            self.repo.get_catalog_sizes.return_value = {"en": 10}
            with self.assertRaises(CatalogTooSmallError):
                self._sync(4, 2)

    def test_the_message_says_the_game_the_language_and_the_numbers(self, unused_now):
        """What cron's log shows on the night it fails"""
        self.repo.get_catalog_sizes.return_value = {"en": 30_000}

        with self.assertRaisesRegex(
            CatalogTooSmallError, r"pokemon en catalog came with 50 cards, against 30000 before"
        ):
            self._sync(50, 5_000)
