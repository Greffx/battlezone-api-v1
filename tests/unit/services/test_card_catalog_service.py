"""
@module: test_card_catalog_service
"""

from datetime import datetime, timedelta
from unittest import TestCase
from unittest.mock import MagicMock, call, patch

import requests

from application.domain.enums.card_game import CardGame
from application.domain.enums.catalog_sync_outcome import CatalogSyncOutcome
from application.domain.models.card import Card
from application.services.card_catalog_service import (
    CATALOG_MAX_AGE,
    CATALOG_MIN_SIZE,
    LOT_SIZE,
    CardCatalogService,
    CatalogTooSmallError,
)
from utils.exceptions.common_exceptions import RepositoryException

NOW = datetime(2026, 10, 29, 4, 0)


def _card(api_id: str, lang: str = "en") -> Card:
    """A Pokémon card."""
    return Card(
        game=CardGame.POKEMON,
        api_id=api_id,
        name=f"Name {api_id}",
        image_url=f"https://assets.tcgdex.net/{lang}/{api_id}/low.webp",
        type="Pokemon",
        set_name="Set",
        lang=lang,
    )


class _FakeTcgdex:
    """TCGdex with a few cards: the pages of the English catalog and the
    Portuguese list, and a record of what was asked, in order."""

    def __init__(self, pages=None, portuguese=None, fail_on_page=None, fail_in_portuguese=False):
        self.pages = [[_card("a"), _card("b")], [_card("c")]] if pages is None else pages
        self.portuguese = [_card("a", "pt"), _card("b", "pt")] if portuguese is None else portuguese
        self.fail_on_page = fail_on_page
        self.fail_in_portuguese = fail_in_portuguese
        self.asked = []

    def iter_catalog_en(self, english):
        """The English pages, one request each."""
        for index, page in enumerate(self.pages, start=1):
            self.asked.append(("en", index))

            if index == self.fail_on_page:
                raise requests.ConnectionError("down")

            english.update({card.api_id: card for card in page})

            yield page

    def get_catalog_pt(self, english):
        """The Portuguese list, which needs the English cards."""
        self.asked.append(("pt", sorted(english)))

        if self.fail_in_portuguese:
            raise requests.HTTPError("500")

        return self.portuguese


@patch("application.services.card_catalog_service.datetime_utils.now", return_value=NOW)
class TestCardCatalogService(TestCase):
    """The catalog job, with a TCGdex of a few cards"""

    def setUp(self):
        self.repo = MagicMock()
        self.repo.try_lock_catalog.return_value = True
        self.repo.get_catalog.return_value = {}
        self.repo.get_catalog_sizes.return_value = {}
        self.client = _FakeTcgdex()
        self.sut = CardCatalogService(repo=self.repo, client=self.client)
        # A catalog of a few cards stands for the real one: the floor is its own tests'.
        patcher = patch.dict(CATALOG_MIN_SIZE, {"en": 1, "pt": 1})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_it_stores_both_languages_and_records_each_when_it_is_done(self, unused_now):
        """English first, then Portuguese completed from it; each language is
        recorded only after all its cards are stored"""
        outcome = self.sut.sync()

        self.assertEqual(outcome, CatalogSyncOutcome.SYNCED)
        self.assertEqual(self.client.asked, [("en", 1), ("en", 2), ("pt", ["a", "b", "c"])])
        self.assertEqual(
            [m for m in self.repo.method_calls if m[0] in ("save_cards", "mark_catalog_synced")],
            [
                call.save_cards(CardGame.POKEMON, [_card("a"), _card("b")], fetched_at=NOW),
                call.save_cards(CardGame.POKEMON, [_card("c")], fetched_at=NOW),
                call.mark_catalog_synced(CardGame.POKEMON, "en", 3, synced_at=NOW),
                call.save_cards(
                    CardGame.POKEMON, [_card("a", "pt"), _card("b", "pt")], fetched_at=NOW
                ),
                call.mark_catalog_synced(CardGame.POKEMON, "pt", 2, synced_at=NOW),
            ],
        )

    def test_the_lock_is_taken_first_and_released_last(self, unused_now):
        """Around everything, so no other run starts in the middle"""
        self.sut.sync()

        names = [m[0] for m in self.repo.method_calls]
        self.assertEqual(names[0], "try_lock_catalog")
        self.assertEqual(names[-1], "unlock_catalog")
        self.assertEqual(names.count("unlock_catalog"), 1)

    def test_a_card_with_no_picture_is_stored_like_any_other(self, unused_now):
        """An empty address goes to the table in both languages, and counts"""
        blank = _card("blank").model_copy(update={"image_url": ""})
        blank_pt = _card("blank", "pt").model_copy(update={"image_url": ""})
        self.client.pages = [[_card("a"), blank]]
        self.client.portuguese = [blank_pt]

        self.sut.sync()

        stored = [c for call_ in self.repo.save_cards.call_args_list for c in call_.args[1]]
        self.assertEqual(
            [(c.api_id, c.lang, c.image_url) for c in stored if c.api_id == "blank"],
            [("blank", "en", ""), ("blank", "pt", "")],
        )
        self.assertEqual(
            self.repo.mark_catalog_synced.call_args_list[0],
            call(CardGame.POKEMON, "en", 2, synced_at=NOW),
        )

    def test_a_page_is_stored_in_lots_of_1000(self, unused_now):
        """Each lot is a commit of its own, so a failure loses at most one lot"""
        self.client.pages = [[_card(f"c{index}") for index in range(2 * LOT_SIZE + 1)]]

        self.sut.sync()

        sizes = [len(c.args[1]) for c in self.repo.save_cards.call_args_list]
        self.assertEqual(sizes, [LOT_SIZE, LOT_SIZE, 1, 2])
        self.assertEqual(
            self.repo.mark_catalog_synced.call_args_list[0],
            call(CardGame.POKEMON, "en", 2 * LOT_SIZE + 1, synced_at=NOW),
        )

    def test_a_second_run_that_finds_the_lock_taken_does_nothing(self, unused_now):
        """Leaves at once: no read, no request, no write, and no unlock of a lock
        that is not its own"""
        self.repo.try_lock_catalog.return_value = False

        self.assertEqual(self.sut.sync(force=True), CatalogSyncOutcome.BUSY)

        self.assertEqual([m[0] for m in self.repo.method_calls], ["try_lock_catalog"])
        self.assertEqual(self.client.asked, [])

    def test_a_catalog_of_the_last_days_is_left_alone(self, unused_now):
        """Both languages synchronized less than 15 days ago: nothing to do, and the
        lock is released"""
        self.repo.get_catalog.return_value = {
            "en": NOW - CATALOG_MAX_AGE + timedelta(seconds=1),
            "pt": NOW - timedelta(days=1),
        }

        self.assertEqual(self.sut.sync(), CatalogSyncOutcome.UP_TO_DATE)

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

                self.assertEqual(self.sut.sync(), CatalogSyncOutcome.SYNCED)
                self.assertTrue(self.client.asked)

    def test_a_language_never_synchronized_is_due(self, unused_now):
        """One language recorded and the other missing: a failed run is done again"""
        self.repo.get_catalog.return_value = {"en": NOW - timedelta(days=1)}

        self.assertEqual(self.sut.sync(), CatalogSyncOutcome.SYNCED)

    def test_force_ignores_the_15_days(self, unused_now):
        """--force downloads a catalog that is a day old, and does not even read it"""
        self.repo.get_catalog.return_value = {
            "en": NOW - timedelta(days=1),
            "pt": NOW - timedelta(days=1),
        }

        self.assertEqual(self.sut.sync(force=True), CatalogSyncOutcome.SYNCED)
        self.assertTrue(self.client.asked)

    def test_a_failure_halfway_does_not_record_the_language(self, unused_now):
        """English fails on page 2: page 1 stays stored, nothing is recorded as
        complete, the error reaches the caller and the lock is released"""
        self.client.fail_on_page = 2

        with self.assertRaises(requests.ConnectionError):
            self.sut.sync()

        self.assertEqual(self.repo.save_cards.call_count, 1)
        self.repo.mark_catalog_synced.assert_not_called()
        self.repo.unlock_catalog.assert_called_once()

    def test_a_failure_in_portuguese_leaves_english_recorded_and_portuguese_not(
        self, unused_now
    ):
        """The catalog is complete in no language the search needs until the next run"""
        self.client.fail_in_portuguese = True

        with self.assertRaises(requests.HTTPError):
            self.sut.sync()

        self.assertEqual(
            self.repo.mark_catalog_synced.call_args_list,
            [call(CardGame.POKEMON, "en", 3, synced_at=NOW)],
        )
        self.repo.unlock_catalog.assert_called_once()

    def test_a_database_failure_reaches_the_caller_and_releases_the_lock(self, unused_now):
        """A write that fails stops the run"""
        self.repo.save_cards.side_effect = RepositoryException("boom")

        with self.assertRaises(RepositoryException):
            self.sut.sync()

        self.repo.mark_catalog_synced.assert_not_called()
        self.repo.unlock_catalog.assert_called_once()

    def test_the_run_is_logged(self, unused_now):
        """Start, progress, and the total by language at the end; an error with its trace"""
        with self.assertLogs("application.services.card_catalog_service", "INFO") as logs:
            self.sut.sync()

        text = "\n".join(logs.output)
        self.assertIn("synchronization started", text)
        self.assertIn("(en): 3 cards stored", text)
        self.assertIn("finished", text)
        self.assertIn("5 cards (en 3, pt 2)", text)

        self.client.fail_on_page = 2
        with self.assertLogs("application.services.card_catalog_service", "ERROR") as logs:
            with self.assertRaises(requests.ConnectionError):
                self.sut.sync()

        self.assertIn("failed", logs.output[0])
        self.assertIn("ConnectionError", logs.output[0])

    def test_a_language_that_comes_empty_is_not_recorded(self, unused_now):
        """TCGdex answering 200 and no card is no catalog: the error reaches the
        caller (exit 1), nothing is recorded, and the lock is released"""
        for pages, portuguese, lang in (([[]], None, "en"), (None, [], "pt")):
            with self.subTest(lang=lang):
                self.repo.reset_mock()
                self.repo.try_lock_catalog.return_value = True
                self.repo.get_catalog_sizes.return_value = {}
                self.client = _FakeTcgdex(pages=pages, portuguese=portuguese)
                self.sut = CardCatalogService(repo=self.repo, client=self.client)

                with self.assertRaises(CatalogTooSmallError):
                    self.sut.sync()

                recorded = [c.args[1] for c in self.repo.mark_catalog_synced.call_args_list]
                self.assertEqual(recorded, [] if lang == "en" else ["en"])
                self.repo.unlock_catalog.assert_called_once()

    def test_a_language_cut_to_less_than_half_is_not_recorded(self, unused_now):
        """3 cards against 20000 stored before: the old record stands; 10000 of
        20000, which is half, is recorded"""
        self.repo.get_catalog_sizes.return_value = {"en": 20000, "pt": 2}
        self.client.pages = [[_card("a"), _card("b"), _card("c")]]

        with self.assertRaises(CatalogTooSmallError):
            self.sut.sync()

        self.repo.mark_catalog_synced.assert_not_called()

        self.repo.get_catalog_sizes.return_value = {"en": 6, "pt": 4}
        self.assertEqual(self.sut.sync(), CatalogSyncOutcome.SYNCED)
        self.assertEqual(self.repo.mark_catalog_synced.call_count, 2)

    def test_the_line_is_half_and_not_a_third(self, unused_now):
        """4 cards against 10 stored before is under half and refused (the line is not
        a third); against 8, exactly half, and against 7, it is recorded"""
        self.client.pages = [[_card("a"), _card("b"), _card("c"), _card("d")]]

        for before, refused in ((10, True), (8, False), (7, False)):
            with self.subTest(before=before):
                self.repo.reset_mock()
                self.repo.try_lock_catalog.return_value = True
                self.repo.get_catalog.return_value = {}
                self.repo.get_catalog_sizes.return_value = {"en": before, "pt": 1}

                if refused:
                    with self.assertRaises(CatalogTooSmallError):
                        self.sut.sync()
                else:
                    self.sut.sync()

                self.assertEqual(
                    [c.args[1] for c in self.repo.mark_catalog_synced.call_args_list],
                    [] if refused else ["en", "pt"],
                )

    def test_the_catalog_read_is_the_one_of_pokemon(self, unused_now):
        """What was stored before, and when, are asked of this game"""
        self.sut.sync()

        self.repo.get_catalog.assert_called_with(CardGame.POKEMON)
        self.repo.get_catalog_sizes.assert_called_with(CardGame.POKEMON)

    def test_a_lot_is_a_thousand_cards(self, unused_now):
        """A commit holds a thousand cards, so a failure loses little and no
        transaction grows with the catalog"""
        self.assertEqual(LOT_SIZE, 1000)

    def test_the_busy_run_is_logged(self, unused_now):
        """It says why it left"""
        self.repo.try_lock_catalog.return_value = False

        with self.assertLogs("application.services.card_catalog_service", "INFO") as logs:
            self.sut.sync()

        self.assertIn("Another catalog synchronization is running", logs.output[0])


@patch("application.services.card_catalog_service.datetime_utils.now", return_value=NOW)
class TestCatalogFloor(TestCase):
    """The fewest cards a language may come with, first load or not"""

    def setUp(self):
        self.repo = MagicMock()
        self.repo.try_lock_catalog.return_value = True
        self.repo.get_catalog.return_value = {}
        self.repo.get_catalog_sizes.return_value = {}

    def _sync(self, english: int, portuguese: int) -> CardCatalogService:
        """A run whose TCGdex has these many cards in each language."""
        client = _FakeTcgdex(
            pages=[[_card(f"e{i}") for i in range(english)]],
            portuguese=[_card(f"p{i}", "pt") for i in range(portuguese)],
        )

        return CardCatalogService(repo=self.repo, client=client).sync()

    def _recorded(self) -> list:
        """The languages recorded as complete, in order."""
        return [c.args[1] for c in self.repo.mark_catalog_synced.call_args_list]

    def test_the_floors_are_the_numbers_of_the_contract(self, unused_now):
        """10000 in English and 5000 in Portuguese, under the 21256 and 13907 of the real one"""
        self.assertEqual(CATALOG_MIN_SIZE, {"en": 10_000, "pt": 5_000})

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

    def test_exactly_the_floor_passes_and_one_under_does_not(self, unused_now):
        """In each language, with the floors made small"""
        with patch.dict(CATALOG_MIN_SIZE, {"en": 4, "pt": 2}):
            self.assertEqual(self._sync(4, 2), CatalogSyncOutcome.SYNCED)
            self.assertEqual(self._recorded(), ["en", "pt"])

            for english, portuguese, recorded in ((3, 2, []), (4, 1, ["en"])):
                with self.subTest(english=english, portuguese=portuguese):
                    self.repo.reset_mock()
                    self.repo.try_lock_catalog.return_value = True
                    self.repo.get_catalog.return_value = {}
                    self.repo.get_catalog_sizes.return_value = {}

                    with self.assertRaises(CatalogTooSmallError):
                        self._sync(english, portuguese)

                    self.assertEqual(self._recorded(), recorded)

    def test_each_language_is_held_to_the_size_it_had_before(self, unused_now):
        """English 4 of 6 stored before is fine; Portuguese 4 of 20 is over the floor (2) and
        under half of what it was: only English is recorded, with the total it came with"""
        with patch.dict(CATALOG_MIN_SIZE, {"en": 2, "pt": 2}):
            self.repo.get_catalog_sizes.return_value = {"en": 6, "pt": 20}

            with self.assertRaises(CatalogTooSmallError):
                self._sync(4, 4)

        self.assertEqual(
            self.repo.mark_catalog_synced.call_args_list,
            [call(CardGame.POKEMON, "en", 4, synced_at=NOW)],
        )

    def test_the_line_is_the_greater_of_the_floor_and_half_of_before(self, unused_now):
        """Floor 4: 4 of 6 stored before passes (half is 3); 4 of 10 does not (half is 5)"""
        with patch.dict(CATALOG_MIN_SIZE, {"en": 4, "pt": 1}):
            self.repo.get_catalog_sizes.return_value = {"en": 6}
            self.assertEqual(self._sync(4, 2), CatalogSyncOutcome.SYNCED)

            self.repo.get_catalog_sizes.return_value = {"en": 10}
            with self.assertRaises(CatalogTooSmallError):
                self._sync(4, 2)
