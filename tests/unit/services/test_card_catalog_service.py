"""
@module: test_card_catalog_service

The catalog of each game (BP-61 for Pokémon, BP-74 for the seven): what is stored, when it is
recorded, the floor, the lock and the independence of the games.
"""

from datetime import datetime, timedelta
from unittest import TestCase
from unittest.mock import MagicMock, call, patch

import requests

from application.domain.enums.card_game import CardGame
from application.domain.enums.catalog_sync_outcome import CatalogSyncOutcome
from application.domain.models.card import Card
from application.services.card_catalog_service import (
    CATALOG_LANGUAGES,
    CATALOG_MAX_AGE,
    CATALOG_MIN_SIZE,
    LOT_SIZE,
    CardCatalogService,
    CatalogTooSmallError,
)
from utils.exceptions.common_exceptions import RepositoryException

NOW = datetime(2026, 10, 29, 4, 0)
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

    def __init__(self, game: CardGame = POKEMON, pages=None, fail_on=None):
        self.game = game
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
                    [[_card("a", "pt"), _card("b", "pt")]]
                    if portuguese is None
                    else [portuguese]
                ),
            },
            fail_on=("en", fail_on_page) if fail_on_page else ("pt", 1) if fail_in_portuguese else None,
        )


def _floors(value: int = 1):
    """Patches that make the floor of every language of every game this small, so a
    catalog of a few cards stands for the real one; the floor has tests of its own."""
    return [
        patch.dict(CATALOG_MIN_SIZE[game], {lang: value for lang in CATALOG_MIN_SIZE[game]})
        for game in CATALOG_MIN_SIZE
    ]


def _repository() -> MagicMock:
    """A repository with no catalog stored, where the lock is free."""
    repo = MagicMock()
    repo.try_lock_catalog.return_value = True
    repo.get_catalog.return_value = {}
    repo.get_catalog_sizes.return_value = {}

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
            [m for m in self.repo.method_calls if m[0] in ("save_cards", "mark_catalog_synced")],
            [
                call.save_cards(POKEMON, [_card("a"), _card("b")], fetched_at=NOW),
                call.save_cards(POKEMON, [_card("c")], fetched_at=NOW),
                call.mark_catalog_synced(POKEMON, "en", 3, synced_at=NOW),
                call.save_cards(POKEMON, [_card("a", "pt"), _card("b", "pt")], fetched_at=NOW),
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

    def test_a_page_is_stored_in_lots_of_1000(self, unused_now):
        """Each lot is a commit of its own, so a failure loses at most one lot"""
        self.client.pages["en"] = [[_card(f"c{index}") for index in range(2 * LOT_SIZE + 1)]]

        self._sync()

        sizes = [len(c.args[1]) for c in self.repo.save_cards.call_args_list]
        self.assertEqual(sizes, [LOT_SIZE, LOT_SIZE, 1, 2])
        self.assertEqual(
            self.repo.mark_catalog_synced.call_args_list[0],
            call(POKEMON, "en", 2 * LOT_SIZE + 1, synced_at=NOW),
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
        """Exactly 15 days is due, in either language"""
        self.assertEqual(CATALOG_MAX_AGE, timedelta(days=15))
        recent = NOW - timedelta(days=1)
        old = NOW - CATALOG_MAX_AGE
        for synced in ({"en": old, "pt": recent}, {"en": recent, "pt": old}):
            with self.subTest(synced=synced):
                self.repo.get_catalog.return_value = synced
                self.client.asked.clear()

                self.assertEqual(self._sync(), CatalogSyncOutcome.SYNCED)
                self.assertTrue(self.client.asked)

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

    def test_a_lot_is_a_thousand_cards(self, unused_now):
        """A commit holds a thousand cards, so a failure loses little and no
        transaction grows with the catalog"""
        self.assertEqual(LOT_SIZE, 1000)

    def test_the_busy_run_is_logged(self, unused_now):
        """It says why it left, and of which game"""
        self.repo.try_lock_catalog.return_value = False

        with self.assertLogs(SERVICE, "INFO") as logs:
            self._sync()

        self.assertIn("Another pokemon catalog synchronization is running", logs.output[0])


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
            [(game, lang, 2) for game in CATALOG_LANGUAGES for lang in CATALOG_LANGUAGES[game]],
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
        self.assertEqual(
            {game for game, outcome in outcomes.items() if outcome == CatalogSyncOutcome.UP_TO_DATE},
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
        """Measured on 07/11/2026: Magic 35062 (extras out), Yu-Gi-Oh! 14656 and 10887, Lorcana 3519,
        One Piece 5009, Riftbound 1451, Digimon 4586, Pokémon 21256 and 13907 (29/10)"""
        self.assertEqual(
            CATALOG_MIN_SIZE,
            {
                CardGame.POKEMON: {"en": 10_000, "pt": 5_000},
                CardGame.MAGIC: {"en": 17_000},
                CardGame.YUGIOH: {"en": 7_000, "pt": 5_000},
                CardGame.LORCANA: {"en": 1_700},
                CardGame.ONE_PIECE: {"en": 2_500},
                CardGame.RIFTBOUND: {"en": 700},
                CardGame.DIGIMON: {"en": 2_300},
            },
        )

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
                                total if other == lang else CATALOG_MIN_SIZE[game][other])]]
                            for other in floors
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
