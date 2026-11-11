"""
@module: test_tournaments_repository
"""

import re
from datetime import datetime
from unittest import TestCase

import pytest

from application.domain.enums.card_format import CardFormat
from application.domain.enums.card_game import CardGame
from application.domain.enums.tournament_status import TournamentStatus
from application.domain.enums.store_credit_reason import StoreCreditReason
from application.domain.models.registration_placement import TournamentAward
from application.domain.models.store_credit import StoreCreditEntry
from application.domain.models.tournament_prize import TournamentPrize
from application.domain.enums.prize_kind import PrizeKind
from infrastructure.db.queries.player_queries import ADD_PLAYER_RESULT
from infrastructure.db.queries.registration_queries import SET_REGISTRATION_AWARD
from infrastructure.db.queries.store_credit_queries import CREATE_STORE_CREDIT_ENTRY
from infrastructure.db.queries.tournament_queries import (
    COUNT_FREE_TOURNAMENTS_BY_COMPANY_IN_MONTH,
    CREATE_TOURNAMENT,
    CREATE_TOURNAMENT_PRIZE,
    DELETE_TOURNAMENT_PRIZES,
    FINISH_TOURNAMENT,
    GET_TOURNAMENT_BY_ID,
    HAS_SUBMITTED_DECKLIST,
    LIST_OPEN_TOURNAMENTS,
    LIST_PRIZES_BY_TOURNAMENT,
    LIST_PRIZES_BY_TOURNAMENTS,
    LIST_TOURNAMENTS_BY_ORGANIZER,
    LOCK_TOURNAMENT,
    CANCEL_UNPAID_REGISTRATIONS,
    REFUND_MISSING_DECKLISTS,
    START_TOURNAMENT,
    UPDATE_TOURNAMENT,
)
from infrastructure.repositories.tournaments_repository import TournamentsRepository
from utils.exceptions.common_exceptions import RepositoryException

from tests.unit.unit_support import RepositoryTestCase


@pytest.mark.usefixtures("tournament_row")
class TestTournamentsRepository(RepositoryTestCase):
    """Tests for TournamentsRepository"""

    repository = TournamentsRepository

    def _stored(self):
        """Build the tournament the repository rebuilds from the fixture row."""
        self._cursor_mock.fetchone.return_value = self.tournament_row
        return self.sut.get_by_id(tournament_id=30)

    @staticmethod
    def _prize_row(**overrides) -> dict:
        """Build a tournament_prize row as the cursor hands it over."""
        row = {
            "id": 1,
            "tournament_id": 30,
            "placement": 1,
            "kind": "money",
            "amount_cents": 50000,
            "description": None,
        }
        row.update(overrides)
        return row

    def test_get_by_id_builds_company_and_address(self):
        """The joined columns become the nested company and address"""
        self._cursor_mock.fetchone.return_value = self.tournament_row

        result = self.sut.get_by_id(tournament_id=30)

        self.assertEqual(result.id, 30)
        self.assertEqual(result.game, CardGame.YUGIOH)
        self.assertEqual(result.status, TournamentStatus.OPEN)
        self.assertTrue(result.requires_decklist)
        self.assertEqual(result.company.id, 10)
        self.assertEqual(result.company.organizer_id, 7)
        self.assertEqual(result.company.address.city, "Porto Alegre")

    def test_decklist_sent_comes_from_the_row(self):
        """The read query's EXISTS column becomes the flag; a row without it reads as not sent"""
        self.assertFalse(self._stored().decklist_sent)

        self._cursor_mock.fetchone.return_value = {**self.tournament_row, "decklist_sent": True}

        self.assertTrue(self.sut.get_by_id(tournament_id=30).decklist_sent)

    def test_every_read_asks_whether_a_decklist_was_sent(self):
        """The shared columns carry the EXISTS over the decklists of the tournament"""
        for query in (GET_TOURNAMENT_BY_ID, LIST_OPEN_TOURNAMENTS, LIST_TOURNAMENTS_BY_ORGANIZER):
            with self.subTest(query=query[:60]):
                self.assertIn(") AS decklist_sent,", query)
                self.assertIn("sent_d.submitted_at IS NOT NULL", query)
                self.assertIn("sent_r.tournament_id = t.id", query)

    def test_a_cancelled_registration_does_not_lock_the_format_in_either_question(self):
        """C3: the column of the reads and the question under the lock count live
        registrations only, and they say it the same way, or the screen and the
        PUT would disagree"""
        for query in (GET_TOURNAMENT_BY_ID, LIST_OPEN_TOURNAMENTS, HAS_SUBMITTED_DECKLIST):
            with self.subTest(query=query[:40]):
                self.assertEqual(query.count("status <> 'cancelled'"), 1)
                self.assertLess(
                    query.index("status <> 'cancelled'"),
                    query.index("submitted_at IS NOT NULL"),
                )

    def test_the_lock_comes_before_the_question_and_stays_open(self):
        """B3: LOCK_TOURNAMENT (the lock of a send), then the question, no commit"""
        self._cursor_mock.fetchone.return_value = {"sent": True}

        answer = self.sut.lock_and_has_submitted_decklist(30)

        self.assertIs(answer, True)
        self.assertEqual(
            [call.args for call in self._cursor_mock.execute.call_args_list],
            [(LOCK_TOURNAMENT, {"id": 30}), (HAS_SUBMITTED_DECKLIST, {"id": 30})],
        )
        self._conn_mock.commit.assert_not_called()
        self._conn_mock.rollback.assert_not_called()

    def test_the_question_asks_for_a_sent_list_of_any_registration_of_the_tournament(self):
        """submitted_at filled, registration of the tournament, nothing else"""
        self.assertIn("r.tournament_id = %(id)s", HAS_SUBMITTED_DECKLIST)
        self.assertIn("d.submitted_at IS NOT NULL", HAS_SUBMITTED_DECKLIST)

    def test_no_list_sent_answers_false(self):
        """The EXISTS says no"""
        self._cursor_mock.fetchone.return_value = {"sent": False}

        self.assertIs(self.sut.lock_and_has_submitted_decklist(30), False)

    def test_a_failed_lock_rolls_back_and_is_a_repository_exception(self):
        """Nothing is left holding the row"""
        self._cursor_mock.execute.side_effect = Exception("boom")

        with self.assertRaises(RepositoryException):
            self.sut.lock_and_has_submitted_decklist(30)

        self._conn_mock.rollback.assert_called_once()

    def test_release_rolls_back(self):
        """Letting the lock go is a rollback"""
        self.sut.release()

        self._conn_mock.rollback.assert_called_once()

    def test_get_by_id_not_found(self):
        """A missing row answers None"""
        self._cursor_mock.fetchone.return_value = None

        self.assertIsNone(self.sut.get_by_id(tournament_id=404))

    def test_count_free_by_company_in_month(self):
        """The store and the moment go to the count, and the total comes back as int"""
        moment = datetime(2026, 10, 23, 15, 0)
        self._cursor_mock.fetchone.return_value = {"total": 2}

        result = self.sut.count_free_by_company_in_month(company_id=10, moment=moment)

        self.assertEqual(result, 2)
        self._cursor_mock.execute.assert_called_once_with(
            COUNT_FREE_TOURNAMENTS_BY_COMPANY_IN_MONTH, {"company_id": 10, "now": moment}
        )

    def test_count_free_by_company_in_month_error(self):
        """A database error surfaces as RepositoryException"""
        self._cursor_mock.execute.side_effect = Exception("DB error")

        with self.assertRaises(RepositoryException):
            self.sut.count_free_by_company_in_month(
                company_id=10, moment=datetime(2026, 10, 23)
            )

    def test_create_tournament_success(self):
        """Create inserts, reloads the joined row and commits"""
        tournament = self._stored()
        self._cursor_mock.reset_mock()
        self._cursor_mock.fetchone.side_effect = [{"id": 30}, self.tournament_row]

        result = self.sut.create(tournament=tournament)

        self.assertEqual(result.id, 30)
        # Insert, reload and the prize read, which a tournament with no prizes
        # still pays for: the reload has to answer the stored list either way.
        self.assertEqual(self._cursor_mock.execute.call_count, 3)
        params = self._cursor_mock.execute.call_args_list[0].args[1]
        self.assertEqual(params["company_id"], 10)
        self.assertEqual(params["game"], "yugioh")
        self.assertEqual(params["status"], "open")
        self.assertTrue(params["requires_decklist"])
        self._conn_mock.commit.assert_called_once()

    def test_the_card_format_is_read_from_the_row(self):
        """The column becomes the enum, whatever the game"""
        self.assertEqual(self._stored().card_format, CardFormat.YUGIOH_ADVANCED)

        self._cursor_mock.fetchone.return_value = {
            **self.tournament_row,
            "game": "pokemon",
            "card_format": "pokemon_expanded",
        }

        self.assertEqual(
            self.sut.get_by_id(tournament_id=30).card_format, CardFormat.POKEMON_EXPANDED
        )

    def test_create_and_update_write_the_card_format(self):
        """Both statements carry card_format as the text of the enum, and name the column"""
        tournament = self._stored().model_copy(
            update={"game": CardGame.POKEMON, "card_format": CardFormat.POKEMON_EXPANDED}
        )

        for action, query in (("create", CREATE_TOURNAMENT), ("update", UPDATE_TOURNAMENT)):
            with self.subTest(action=action):
                self._cursor_mock.reset_mock()
                self._cursor_mock.fetchone.side_effect = (
                    [{"id": 30}, self.tournament_row]
                    if action == "create"
                    else [self.tournament_row]
                )

                getattr(self.sut, action)(tournament=tournament)

                executed = self._cursor_mock.execute.call_args_list[0]
                self.assertEqual(executed.args[0], query)
                self.assertEqual(executed.args[1]["card_format"], "pokemon_expanded")
                self.assertIn("%(card_format)s", query)
                self.assertIn("card_format", query)

    def test_the_insert_has_one_value_for_each_column(self):
        """The column list and the VALUES list of CREATE_TOURNAMENT are the same length,
        and every placeholder is a parameter the repository sends"""
        columns = CREATE_TOURNAMENT.split("(", 1)[1].split(")", 1)[0].split()
        values = CREATE_TOURNAMENT.split("VALUES", 1)[1]
        placeholders = re.findall(r"%\((\w+)\)s", values)

        self.assertEqual(len(columns), len(placeholders))
        self.assertEqual([column.rstrip(",") for column in columns], placeholders[:-1] + ["status"])
        self.assertIn("card_format", placeholders)

    def test_every_read_selects_the_card_format(self):
        """The shared column list is what the listing, the detail and the organizer read"""
        for query in (GET_TOURNAMENT_BY_ID, LIST_OPEN_TOURNAMENTS, LIST_TOURNAMENTS_BY_ORGANIZER):
            with self.subTest(query=query[:60]):
                self.assertIn("t.card_format", query)

    def test_list_open_sends_filters_and_page(self):
        """Filters travel as plain values and the page becomes limit and offset"""
        now = datetime(2099, 1, 1)
        self._cursor_mock.fetchall.return_value = [self.tournament_row]

        result = self.sut.list_open(
            now=now, game=CardGame.YUGIOH, city="Porto Alegre", limit=20, offset=40
        )

        self.assertEqual(len(result), 1)
        params = self._cursor_mock.execute.call_args.args[1]
        self.assertEqual(
            params,
            {
                "now": now,
                "game": "yugioh",
                "city": "Porto Alegre",
                "latitude": None,
                "longitude": None,
                "radius_km": None,
                "limit": 20,
                "offset": 40,
            },
        )

    def test_list_open_without_filters(self):
        """Missing filters are sent as None, so the query ignores them"""
        self._cursor_mock.fetchall.return_value = []

        self.sut.list_open(now=datetime(2099, 1, 1), limit=20, offset=0)

        params = self._cursor_mock.execute.call_args.args[1]
        self.assertIsNone(params["game"])
        self.assertIsNone(params["city"])
        self.assertIsNone(params["latitude"])
        self.assertIsNone(params["longitude"])
        self.assertIsNone(params["radius_km"])

    def test_list_open_sends_the_position_and_the_radius(self):
        """The coordinates and the radius are what the distance query needs"""
        self._cursor_mock.fetchall.return_value = []

        self.sut.list_open(
            now=datetime(2099, 1, 1),
            latitude=-30.0165494,
            longitude=-51.1106630,
            radius_km=10,
            limit=20,
            offset=0,
        )

        params = self._cursor_mock.execute.call_args.args[1]
        self.assertEqual(params["latitude"], -30.0165494)
        self.assertEqual(params["longitude"], -51.1106630)
        self.assertEqual(params["radius_km"], 10)

    def test_list_open_reads_the_measured_distance(self):
        """The distance column lands on the tournament the row builds"""
        self._cursor_mock.fetchall.return_value = [
            {**self.tournament_row, "distance_km": 1.5657537966966995}
        ]

        result = self.sut.list_open(
            now=datetime(2099, 1, 1),
            latitude=-30.0165494,
            longitude=-51.1106630,
            limit=20,
            offset=0,
        )

        self.assertEqual(result[0].distance_km, 1.5657537966966995)

    def test_list_open_keeps_a_store_with_no_coordinates(self):
        """A store the geocoder never located still answers, with no distance"""
        self._cursor_mock.fetchall.return_value = [
            {**self.tournament_row, "distance_km": None}
        ]

        result = self.sut.list_open(
            now=datetime(2099, 1, 1),
            latitude=-30.0165494,
            longitude=-51.1106630,
            radius_km=10,
            limit=20,
            offset=0,
        )

        self.assertEqual(len(result), 1)
        self.assertIsNone(result[0].distance_km)

    def test_list_by_organizer_sends_filters(self):
        """The organizer filter is always present, the company one is optional"""
        self._cursor_mock.fetchall.side_effect = [[self.tournament_row], []]

        result = self.sut.list_by_organizer(organizer_id=7, company_id=10)

        self.assertEqual(len(result), 1)
        params = self._cursor_mock.execute.call_args_list[0].args[1]
        self.assertEqual(params, {"organizer_id": 7, "company_id": 10})

    def test_update_tournament_success(self):
        """Update writes the editable fields, reloads and commits"""
        tournament = self._stored().model_copy(update={"name": "Cup do Bairro - Final"})
        self._cursor_mock.reset_mock()
        self._cursor_mock.fetchone.return_value = self.tournament_row

        self.sut.update(tournament=tournament)

        params = self._cursor_mock.execute.call_args_list[0].args[1]
        self.assertEqual(params["id"], 30)
        self.assertEqual(params["name"], "Cup do Bairro - Final")
        self.assertTrue(params["requires_decklist"])
        self.assertNotIn("status", params)
        self._conn_mock.commit.assert_called_once()

    def test_update_tournament_turning_off_the_decklist(self):
        """Clearing the flag travels to the query as False, not as a missing key"""
        tournament = self._stored().model_copy(update={"requires_decklist": False})
        self._cursor_mock.reset_mock()
        self._cursor_mock.fetchone.return_value = self.tournament_row

        self.sut.update(tournament=tournament)

        params = self._cursor_mock.execute.call_args_list[0].args[1]
        self.assertIn("requires_decklist", params)
        self.assertFalse(params["requires_decklist"])

    def test_get_by_id_reads_the_cashback(self):
        """The column travels into the domain tournament like the entry fee"""
        self._cursor_mock.fetchone.return_value = self.tournament_row

        result = self.sut.get_by_id(tournament_id=30)

        self.assertEqual(result.cashback, 1000)

    def test_create_tournament_writes_the_cashback(self):
        """The announced store credit is one of the columns the insert carries"""
        tournament = self._stored()
        self._cursor_mock.reset_mock()
        self._cursor_mock.fetchone.side_effect = [{"id": 30}, self.tournament_row]

        self.sut.create(tournament=tournament)

        params = self._cursor_mock.execute.call_args_list[0].args[1]
        self.assertEqual(params["cashback"], 1000)

    def test_update_tournament_writes_the_cashback(self):
        """Withdrawing the offer travels as zero, not as a missing key"""
        tournament = self._stored().model_copy(update={"cashback": 0})
        self._cursor_mock.reset_mock()
        self._cursor_mock.fetchone.return_value = self.tournament_row

        self.sut.update(tournament=tournament)

        params = self._cursor_mock.execute.call_args_list[0].args[1]
        self.assertIn("cashback", params)
        self.assertEqual(params["cashback"], 0)

    def test_get_by_id_builds_the_prizes(self):
        """The prize rows become the prize list of the tournament"""
        self._cursor_mock.fetchone.return_value = self.tournament_row
        self._cursor_mock.fetchall.return_value = [
            self._prize_row(),
            self._prize_row(
                id=2,
                placement=2,
                kind="product",
                amount_cents=None,
                description="Booster box de Phantom Nightmare",
            ),
        ]

        result = self.sut.get_by_id(tournament_id=30)

        self.assertEqual(len(result.prizes), 2)
        self.assertEqual(result.prizes[0].kind, PrizeKind.MONEY)
        self.assertEqual(result.prizes[0].amount_cents, 50000)
        self.assertIsNone(result.prizes[0].description)
        self.assertEqual(result.prizes[1].kind, PrizeKind.PRODUCT)
        self.assertEqual(result.prizes[1].description, "Booster box de Phantom Nightmare")
        self.assertIsNone(result.prizes[1].amount_cents)
        self.assertEqual(
            self._executed(LIST_PRIZES_BY_TOURNAMENT), [{"tournament_id": 30}]
        )

    def test_get_by_id_builds_a_store_credit_prize(self):
        """A credit row comes back as credit, with the amount it was stored with"""
        self._cursor_mock.fetchone.return_value = self.tournament_row
        self._cursor_mock.fetchall.return_value = [
            self._prize_row(kind="credit", amount_cents=30000)
        ]

        result = self.sut.get_by_id(tournament_id=30)

        self.assertEqual(result.prizes[0].kind, PrizeKind.STORE_CREDIT)
        self.assertEqual(result.prizes[0].amount_cents, 30000)
        self.assertIsNone(result.prizes[0].description)

    def test_create_writes_a_store_credit_prize_with_its_amount(self):
        """The kind goes to the column as text and the amount survives the trip"""
        tournament = self._stored().model_copy(
            update={
                "prizes": [
                    TournamentPrize(
                        placement=1, kind=PrizeKind.STORE_CREDIT, amount_cents=30000
                    )
                ]
            }
        )
        self._cursor_mock.reset_mock()
        self._cursor_mock.fetchone.side_effect = [{"id": 30}, self.tournament_row]
        self._cursor_mock.fetchall.return_value = [
            self._prize_row(kind="credit", amount_cents=30000)
        ]

        result = self.sut.create(tournament=tournament)

        self.assertEqual(
            self._executed(CREATE_TOURNAMENT_PRIZE),
            [
                {
                    "tournament_id": 30,
                    "placement": 1,
                    "kind": "credit",
                    "amount_cents": 30000,
                    "description": None,
                }
            ],
        )
        self.assertEqual(result.prizes[0].kind, PrizeKind.STORE_CREDIT)
        self.assertEqual(result.prizes[0].amount_cents, 30000)

    def test_create_writes_one_row_per_prize(self):
        """Each prize of the tournament becomes a row, with the kind stored as text"""
        tournament = self._stored().model_copy(
            update={
                "prizes": [
                    TournamentPrize(placement=1, kind=PrizeKind.MONEY, amount_cents=50000),
                    TournamentPrize(
                        placement=2,
                        kind=PrizeKind.PRODUCT,
                        description="Booster box de Phantom Nightmare",
                    ),
                ]
            }
        )
        self._cursor_mock.reset_mock()
        self._cursor_mock.fetchone.side_effect = [{"id": 30}, self.tournament_row]

        self.sut.create(tournament=tournament)

        self.assertEqual(
            self._executed(CREATE_TOURNAMENT_PRIZE),
            [
                {
                    "tournament_id": 30,
                    "placement": 1,
                    "kind": "money",
                    "amount_cents": 50000,
                    "description": None,
                },
                {
                    "tournament_id": 30,
                    "placement": 2,
                    "kind": "product",
                    "amount_cents": None,
                    "description": "Booster box de Phantom Nightmare",
                },
            ],
        )
        self._conn_mock.commit.assert_called_once()

    def test_update_replaces_the_whole_prize_list(self):
        """The stored prizes are deleted before the new ones are written"""
        tournament = self._stored().model_copy(
            update={
                "prizes": [
                    TournamentPrize(placement=1, kind=PrizeKind.MONEY, amount_cents=80000)
                ]
            }
        )
        self._cursor_mock.reset_mock()
        self._cursor_mock.fetchone.return_value = self.tournament_row

        self.sut.update(tournament=tournament)

        queries = [call.args[0] for call in self._cursor_mock.execute.call_args_list]
        self.assertLess(
            queries.index(DELETE_TOURNAMENT_PRIZES), queries.index(CREATE_TOURNAMENT_PRIZE)
        )
        self.assertEqual(
            self._executed(DELETE_TOURNAMENT_PRIZES), [{"tournament_id": 30}]
        )
        self._conn_mock.commit.assert_called_once()

    def test_update_with_an_empty_prize_list_only_deletes(self):
        """Clearing the prizes writes no row back"""
        tournament = self._stored().model_copy(update={"prizes": []})
        self._cursor_mock.reset_mock()
        self._cursor_mock.fetchone.return_value = self.tournament_row

        self.sut.update(tournament=tournament)

        self.assertEqual(self._executed(DELETE_TOURNAMENT_PRIZES), [{"tournament_id": 30}])
        self.assertEqual(self._executed(CREATE_TOURNAMENT_PRIZE), [])

    def test_list_by_organizer_reads_every_prize_in_one_trip(self):
        """One query for the whole page, and each prize lands on its tournament"""
        other_row = {**self.tournament_row, "id": 31}
        self._cursor_mock.fetchall.side_effect = [
            [self.tournament_row, other_row],
            [
                self._prize_row(),
                self._prize_row(id=2, tournament_id=31, placement=1, amount_cents=10000),
                self._prize_row(
                    id=3,
                    tournament_id=31,
                    placement=2,
                    kind="product",
                    amount_cents=None,
                    description="Deck estruturado",
                ),
            ],
        ]

        result = self.sut.list_by_organizer(organizer_id=7)

        self.assertEqual(
            self._executed(LIST_PRIZES_BY_TOURNAMENTS), [{"tournament_ids": [30, 31]}]
        )
        self.assertEqual(len(result[0].prizes), 1)
        self.assertEqual(result[0].prizes[0].amount_cents, 50000)
        self.assertEqual(len(result[1].prizes), 2)
        self.assertEqual(result[1].prizes[1].description, "Deck estruturado")

    def test_list_by_organizer_with_no_tournaments_asks_for_no_prize(self):
        """An empty page has nothing to group, and no array type to send either"""
        self._cursor_mock.fetchall.side_effect = [[]]

        self.assertEqual(self.sut.list_by_organizer(organizer_id=7), [])
        self.assertEqual(self._executed(LIST_PRIZES_BY_TOURNAMENTS), [])

    def test_list_open_does_not_load_the_prizes(self):
        """The public listing pays for one query, and answers with no prize"""
        self._cursor_mock.fetchall.return_value = [self.tournament_row]

        result = self.sut.list_open(now=datetime(2099, 1, 1), limit=20, offset=0)

        self.assertEqual(result[0].prizes, [])
        self.assertEqual(self._cursor_mock.execute.call_count, 1)

    def test_update_status_success(self):
        """Status changes store the enum value"""
        self._cursor_mock.fetchone.return_value = self.tournament_row

        self.sut.update_status(tournament_id=30, status=TournamentStatus.CANCELLED)

        params = self._cursor_mock.execute.call_args_list[0].args[1]
        self.assertEqual(params, {"id": 30, "status": "cancelled"})
        self._conn_mock.commit.assert_called_once()

    def test_a_database_error_is_raised_as_a_repository_exception(self):
        """A database error surfaces as RepositoryException, and a failed write rolls back"""
        # Read off the cursor before it is told to blow up: the builder goes
        # through the repository itself.
        tournament = self._stored()

        for method, call, rolls_back in (
            ("get_by_id", lambda: self.sut.get_by_id(tournament_id=30), False),
            ("create", lambda: self.sut.create(tournament=tournament), True),
            (
                "update_status",
                lambda: self.sut.update_status(
                    tournament_id=30, status=TournamentStatus.OPEN
                ),
                True,
            ),
        ):
            with self.subTest(method=method):
                # Each round starts from a clean slate. The calls recorded by
                # the previous one would make `rollback.assert_called_once()`
                # fail from the second write on, and dropping that assertion
                # is exactly the coverage this loop cannot afford to lose.
                self._conn_mock.reset_mock()
                self._cursor_mock.reset_mock()
                self._cursor_mock.execute.side_effect = Exception("DB error")

                with self.assertRaises(RepositoryException):
                    call()

                # It gives up on the first statement.
                self._cursor_mock.execute.assert_called_once()

                if rolls_back:
                    self._conn_mock.rollback.assert_called_once()

class TestCountFreeTournamentsQuery(TestCase):
    """What the count of the free quota promises, which no mocked cursor can show"""

    def _conditions(self) -> list[str]:
        """The WHERE of the count, one condition per line."""
        where = COUNT_FREE_TOURNAMENTS_BY_COMPANY_IN_MONTH.split("WHERE", 1)[1]
        return [line.strip() for line in where.strip().splitlines()]

    def test_only_free_tournaments_of_the_store_count(self):
        """The store and the zero fee are both required"""
        conditions = self._conditions()

        self.assertIn("company_id = %(company_id)s", conditions)
        self.assertIn("AND entry_fee = 0", conditions)

    def test_cancelling_gives_the_slot_back_and_a_draft_counts(self):
        """Only cancelled is left out: no list of statuses that could skip draft"""
        status_conditions = [c for c in self._conditions() if "status" in c]

        self.assertEqual(status_conditions, ["AND status <> 'cancelled'"])

    def test_the_month_is_the_calendar_month_of_the_api_clock(self):
        """created_at and the moment passed in are cut to the same month"""
        self.assertIn(
            "AND date_trunc('month', created_at) = date_trunc('month', %(now)s::timestamp)",
            self._conditions(),
        )


class TestListOpenTournamentsQuery(TestCase):
    """What the SQL itself promises, which no mocked cursor can show"""

    def test_the_distance_is_computed_once(self):
        """A lateral, so the SELECT, the WHERE and the ORDER BY share one formula"""
        self.assertEqual(LIST_OPEN_TOURNAMENTS.count("acos("), 1)
        self.assertIn("geo.distance_km", LIST_OPEN_TOURNAMENTS)

    def test_the_cosine_is_clamped_before_acos(self):
        """A store exactly where the player is must answer 0, not a domain error"""
        self.assertIn("least(1, greatest(-1,", LIST_OPEN_TOURNAMENTS)

    def test_the_numeric_coordinates_are_cast_for_radians(self):
        """latitude and longitude are NUMERIC and radians() takes a double"""
        self.assertIn("radians(a.latitude::double precision)", LIST_OPEN_TOURNAMENTS)
        self.assertIn("radians(a.longitude::double precision)", LIST_OPEN_TOURNAMENTS)

    def test_a_store_with_no_coordinates_survives_the_radius(self):
        """Our missing geocoding must not delete the organizer's tournament"""
        self.assertIn("geo.distance_km IS NULL", LIST_OPEN_TOURNAMENTS)

    def test_the_order_puts_the_nearest_first_and_the_unknown_last(self):
        """One order serves both cases: with no position every distance is NULL"""
        self.assertIn(
            "ORDER BY geo.distance_km ASC NULLS LAST, t.starts_at, t.id",
            LIST_OPEN_TOURNAMENTS,
        )

    def test_the_other_reads_measure_no_distance(self):
        """Only the public listing takes a position, so the rest report none"""
        self.assertIn("NULL::double precision AS distance_km", GET_TOURNAMENT_BY_ID)
        self.assertNotIn("acos(", GET_TOURNAMENT_BY_ID)


@pytest.mark.usefixtures("tournament_row")
class TestFinishTournament(RepositoryTestCase):
    """The transaction that closes a tournament and pays the ranking points"""

    repository = TournamentsRepository

    def setUp(self):
        super().setUp()
        self._cursor_mock.rowcount = 1

    def _rowcount_per_query(self, **by_query) -> None:
        """Make the cursor report a row count that depends on the statement.

        The repository reads rowcount after each write to decide whether the
        row it meant to touch was really there, so a test of that decision has
        to answer per statement instead of once for the whole transaction.
        """
        counts = {
            "finish": by_query.get("finish", 1),
            "award": by_query.get("award", 1),
        }

        def execute(query, params=None):  # pylint: disable=unused-argument
            if query == FINISH_TOURNAMENT:
                self._cursor_mock.rowcount = counts["finish"]
            elif query == SET_REGISTRATION_AWARD:
                self._cursor_mock.rowcount = counts["award"]
            else:
                self._cursor_mock.rowcount = 1

        self._cursor_mock.execute.side_effect = execute

    @staticmethod
    def _award(**overrides) -> TournamentAward:
        """Build one priced award, a first place in a cup by default."""
        data = {
            "registration_id": 50,
            "player_id": 40,
            "placement": 1,
            "points": 200,
            "coins": 45,
        }
        data.update(overrides)
        return TournamentAward(**data)

    def test_finish_writes_the_awards_and_the_totals(self):
        """One award is one registration updated and one set of totals raised.

        `wins` counts tournaments won, and only one player wins one: nothing
        in the system records a match result, so a first place is the only win
        it can honestly report. Second place scores points and no win, and
        nobody takes a loss for placing.
        """
        self._cursor_mock.fetchone.return_value = self.tournament_row

        result = self.sut.finish(
            tournament_id=30,
            credit_entries=[],
            awards=[
                self._award(),
                self._award(
                    registration_id=51,
                    player_id=41,
                    placement=2,
                    points=140,
                    coins=35,
                ),
            ],
        )

        self.assertEqual(result.id, 30)
        self.assertEqual(
            self._executed(SET_REGISTRATION_AWARD),
            [
                {
                    "id": 50,
                    "tournament_id": 30,
                    "placement": 1,
                    "points": 200,
                    "coins": 45,
                },
                {
                    "id": 51,
                    "tournament_id": 30,
                    "placement": 2,
                    "points": 140,
                    "coins": 35,
                },
            ],
        )
        self.assertEqual(
            self._executed(ADD_PLAYER_RESULT),
            [
                {"id": 40, "points": 200, "wins": 1, "coins": 45},
                {"id": 41, "points": 140, "wins": 0, "coins": 35},
            ],
        )
        self._conn_mock.commit.assert_called_once()

    def test_a_player_who_played_without_placing_still_banks_coins(self):
        """Coins pay for turning up, so the whole field is written"""
        self._cursor_mock.fetchone.return_value = self.tournament_row

        self.sut.finish(
            tournament_id=30,
            credit_entries=[],
            awards=[
                self._award(
                    registration_id=52, player_id=42, placement=None, points=0, coins=20
                )
            ],
        )

        self.assertEqual(
            self._executed(SET_REGISTRATION_AWARD),
            [
                {
                    "id": 52,
                    "tournament_id": 30,
                    "placement": None,
                    "points": 0,
                    "coins": 20,
                }
            ],
        )
        self.assertEqual(
            self._executed(ADD_PLAYER_RESULT),
            [{"id": 42, "points": 0, "wins": 0, "coins": 20}],
        )

    def test_an_award_worth_nothing_does_not_touch_the_player(self):
        """Below the floor nothing is paid, so no row lock is taken either"""
        self._cursor_mock.fetchone.return_value = self.tournament_row

        self.sut.finish(
            tournament_id=30,
            credit_entries=[],
            awards=[
                self._award(
                    registration_id=53, player_id=43, placement=4, points=0, coins=0
                )
            ],
        )

        self.assertEqual(len(self._executed(SET_REGISTRATION_AWARD)), 1)
        self.assertEqual(self._executed(ADD_PLAYER_RESULT), [])

    def test_a_champion_of_a_tournament_below_the_floor_still_takes_the_win(self):
        """The player did win it: the turnout only decides what it was worth"""
        self._cursor_mock.fetchone.return_value = self.tournament_row

        self.sut.finish(
            tournament_id=30, awards=[self._award(points=0, coins=0)], credit_entries=[]
        )

        self.assertEqual(
            self._executed(ADD_PLAYER_RESULT),
            [{"id": 40, "points": 0, "wins": 1, "coins": 0}],
        )

    def test_finish_closes_the_tournament_before_paying(self):
        """The guarded update is the lock, so nothing is paid before it lands"""
        self._cursor_mock.fetchone.return_value = self.tournament_row

        self.sut.finish(
            tournament_id=30, awards=[self._award()], credit_entries=[]
        )

        queries = [call.args[0] for call in self._cursor_mock.execute.call_args_list]
        self.assertEqual(queries[0], FINISH_TOURNAMENT)
        self.assertEqual(self._executed(FINISH_TOURNAMENT), [{"id": 30}])
        self.assertLess(
            queries.index(FINISH_TOURNAMENT), queries.index(ADD_PLAYER_RESULT)
        )

    def test_finish_without_awards_only_closes_the_tournament(self):
        """A tournament nobody played still ends, and nobody gains anything"""
        self._cursor_mock.fetchone.return_value = self.tournament_row

        result = self.sut.finish(
            tournament_id=30, awards=[], credit_entries=[]
        )

        self.assertEqual(result.id, 30)
        self.assertEqual(self._executed(SET_REGISTRATION_AWARD), [])
        self.assertEqual(self._executed(ADD_PLAYER_RESULT), [])
        self._conn_mock.commit.assert_called_once()

    def test_an_already_finished_tournament_writes_nothing(self):
        """The guard matched no row: this call is not the one that closed it"""
        self._rowcount_per_query(finish=0)

        result = self.sut.finish(
            tournament_id=30, awards=[self._award()], credit_entries=[]
        )

        self.assertIsNone(result)
        self.assertEqual(self._executed(ADD_PLAYER_RESULT), [])
        self._conn_mock.rollback.assert_called_once()
        self._conn_mock.commit.assert_not_called()

    def test_an_award_that_matches_no_row_gives_up_on_everything(self):
        """Totals with no registration behind them would be unrecoverable"""
        self._rowcount_per_query(award=0)

        with self.assertRaises(RepositoryException):
            self.sut.finish(
                tournament_id=30, awards=[self._award()], credit_entries=[]
            )

        self.assertEqual(self._executed(ADD_PLAYER_RESULT), [])
        self._conn_mock.rollback.assert_called_once()
        self._conn_mock.commit.assert_not_called()

    def test_finish_exception(self):
        """A failed transaction rolls back and raises RepositoryException"""
        self._cursor_mock.execute.side_effect = Exception("DB error")

        with self.assertRaises(RepositoryException):
            self.sut.finish(
                tournament_id=30, awards=[self._award()], credit_entries=[]
            )

        self._conn_mock.rollback.assert_called_once()
        self._conn_mock.commit.assert_not_called()


class TestFinishTournamentQueries(TestCase):
    """What the statements themselves promise, which no mocked cursor shows"""

    def test_closing_a_tournament_is_guarded_by_its_status(self):
        """The WHERE is what makes a second call pay nothing"""
        self.assertIn("status = 'finished'", FINISH_TOURNAMENT)
        self.assertIn("AND status NOT IN ('finished', 'cancelled')", FINISH_TOURNAMENT)

    def test_an_award_only_lands_on_an_active_row_of_the_tournament(self):
        """Defence in depth: the service checked it, the statement checks again"""
        self.assertIn("AND tournament_id = %(tournament_id)s", SET_REGISTRATION_AWARD)
        self.assertIn(
            "AND status IN ('confirmed', 'checked_in')", SET_REGISTRATION_AWARD
        )

    def test_the_award_of_a_registration_is_written_with_its_placement(self):
        """One fact, one statement: what this registration earned"""
        self.assertIn("points_awarded = %(points)s", SET_REGISTRATION_AWARD)
        self.assertIn("coins_awarded = %(coins)s", SET_REGISTRATION_AWARD)

    def test_the_totals_are_added_by_the_database(self):
        """Reading a total into Python and writing it back would lose points"""
        self.assertIn("score = score + %(points)s", ADD_PLAYER_RESULT)
        self.assertIn("wins = wins + %(wins)s", ADD_PLAYER_RESULT)
        self.assertIn("coins = coins + %(coins)s", ADD_PLAYER_RESULT)

@pytest.mark.usefixtures("tournament_row")
class TestStartTournament(RepositoryTestCase):
    """The conditional write that puts a tournament under way exactly once"""

    repository = TournamentsRepository

    def setUp(self):
        super().setUp()
        self._cursor_mock.rowcount = 1

    def test_starting_writes_the_status_and_commits(self):
        """One statement moves the row, and the tournament is read back from
        the same cursor so the answer is what the database now holds"""
        self._cursor_mock.fetchone.return_value = self.tournament_row

        result = self.sut.start(tournament_id=30)

        self._cursor_mock.execute.assert_any_call(START_TOURNAMENT, {"id": 30})
        self._conn_mock.commit.assert_called_once()
        self.assertEqual(result.id, 30)

    def test_losing_the_race_writes_nothing_and_answers_none(self):
        """The second of two clicks arriving together. Both read `open`, so a
        check before the write would let both through: the guard is in the
        WHERE, and the row count is what says this call did nothing."""
        self._cursor_mock.rowcount = 0

        result = self.sut.start(tournament_id=30)

        self.assertIsNone(result)
        self._conn_mock.commit.assert_not_called()
        self._conn_mock.rollback.assert_called_once()
        # The start that wrote nothing refunds nothing: a second start, or
        # the loser of the race, never pays the decklist refund again.
        queries = [call.args[0] for call in self._cursor_mock.execute.call_args_list]
        self.assertNotIn(REFUND_MISSING_DECKLISTS, queries)
        self.assertNotIn(CANCEL_UNPAID_REGISTRATIONS, queries)

    def test_starting_refunds_the_missing_decklists_in_the_same_transaction(self):
        """The refund runs on the cursor of the start, after the guard and
        before the one commit, so the two cannot be stored apart"""
        self._cursor_mock.fetchone.return_value = self.tournament_row

        self.sut.start(tournament_id=30)

        calls = self._cursor_mock.execute.call_args_list
        queries = [call.args[0] for call in calls]
        self.assertEqual(
            queries[:4],
            [
                LOCK_TOURNAMENT,
                START_TOURNAMENT,
                CANCEL_UNPAID_REGISTRATIONS,
                REFUND_MISSING_DECKLISTS,
            ],
        )
        self.assertEqual(calls[2].args[1], {"id": 30})
        params = calls[3].args[1]
        self.assertEqual(params["id"], 30)
        self.assertEqual(params["reason"], StoreCreditReason.DECKLIST_REFUND.value)
        self.assertIsInstance(params["created_at"], datetime)
        self._conn_mock.commit.assert_called_once()

    def test_the_start_cancels_whoever_had_not_paid_with_no_credit(self):
        """A hold and a payment due go, inside their deadline or not, and
        the statement writes nothing to the store credit"""
        self.assertIn("SET status = 'cancelled'", CANCEL_UNPAID_REGISTRATIONS)
        self.assertIn(
            "AND status IN ('held', 'awaiting_payment')", CANCEL_UNPAID_REGISTRATIONS
        )
        self.assertNotIn("held_until >", CANCEL_UNPAID_REGISTRATIONS)
        self.assertNotIn("store_credit_entry", CANCEL_UNPAID_REGISTRATIONS)

    def test_the_refund_picks_only_who_still_owes_a_decklist(self):
        """The status in the WHERE is what keeps a cancelled row from being
        paid a second time, and the entry fee is what keeps a free tournament
        from paying at all"""
        self.assertIn("AND status = 'requires_decklist'", REFUND_MISSING_DECKLISTS)
        self.assertIn("SET status = 'cancelled'", REFUND_MISSING_DECKLISTS)
        self.assertIn("WHERE t.entry_fee > 0", REFUND_MISSING_DECKLISTS)
        self.assertIn("t.company_id", REFUND_MISSING_DECKLISTS)

    def test_a_failure_rolls_the_transaction_back(self):
        """Nothing half-written, as everywhere else in this repository"""
        self._cursor_mock.execute.side_effect = Exception("boom")

        with self.assertRaises(RepositoryException):
            self.sut.start(tournament_id=30)

        self._conn_mock.rollback.assert_called_once()

    def test_only_a_published_tournament_moves(self):
        """The statement is the whole rule: a draft, a cancelled or finished
        tournament and one already under way are all excluded by it, which is
        what makes the transition idempotent rather than merely validated."""
        self.assertIn("SET status = 'in_progress'", START_TOURNAMENT)
        self.assertIn("AND status = 'open'", START_TOURNAMENT)


@pytest.mark.usefixtures("tournament_row")
class TestFinishTournamentStoreCredit(RepositoryTestCase):
    """The store credit written by the transaction that closes a tournament"""

    repository = TournamentsRepository

    def setUp(self):
        super().setUp()
        self._cursor_mock.rowcount = 1

    @staticmethod
    def _credit(**overrides) -> StoreCreditEntry:
        """Build a movement the close hands out, a cashback by default."""
        data = {
            "company_id": 10,
            "player_id": 40,
            "amount_cents": 1000,
            "reason": StoreCreditReason.TOURNAMENT_CASHBACK,
            "tournament_id": 30,
        }
        data.update(overrides)
        return StoreCreditEntry(**data)

    def test_the_credit_is_written_on_the_cursor_that_closes_it(self):
        """One transaction, one commit: the credit cannot outlive a rollback"""
        self._cursor_mock.fetchone.return_value = self.tournament_row

        self.sut.finish(
            tournament_id=30,
            awards=[],
            credit_entries=[self._credit(), self._credit(player_id=41)],
        )

        written = self._executed(CREATE_STORE_CREDIT_ENTRY)

        self.assertEqual([params["player_id"] for params in written], [40, 41])
        self.assertEqual(
            [params["reason"] for params in written],
            ["tournament_cashback", "tournament_cashback"],
        )
        self.assertEqual({params["created_by"] for params in written}, {None})
        self.assertEqual({params["tournament_id"] for params in written}, {30})
        self._conn_mock.commit.assert_called_once()

    def test_a_tournament_with_no_credit_never_touches_the_table(self):
        """Which is what keeps the close working before the table exists"""
        self._cursor_mock.fetchone.return_value = self.tournament_row

        self.sut.finish(tournament_id=30, awards=[], credit_entries=[])

        self.assertEqual(self._executed(CREATE_STORE_CREDIT_ENTRY), [])

    def test_a_second_close_credits_nothing(self):
        """The conditional status update is what makes the close idempotent.

        It wrote no row, so this answers None before anything is paid, and the
        rollback frees the lock for whoever is waiting behind it. Encerrar
        duas vezes nao pode pagar duas vezes.
        """
        self._cursor_mock.rowcount = 0

        result = self.sut.finish(
            tournament_id=30, awards=[], credit_entries=[self._credit()]
        )

        self.assertIsNone(result)
        self.assertEqual(self._executed(CREATE_STORE_CREDIT_ENTRY), [])
        self._conn_mock.rollback.assert_called_once()
        self._conn_mock.commit.assert_not_called()

    def test_the_credit_is_written_after_the_status_change(self):
        """The guard has to run first, or a second close would pay again"""
        self._cursor_mock.fetchone.return_value = self.tournament_row

        self.sut.finish(
            tournament_id=30, awards=[], credit_entries=[self._credit()]
        )

        queries = [call.args[0] for call in self._cursor_mock.execute.call_args_list]

        self.assertLess(
            queries.index(FINISH_TOURNAMENT), queries.index(CREATE_STORE_CREDIT_ENTRY)
        )

    def test_a_failing_credit_rolls_the_whole_close_back(self):
        """A tournament closed with half the cashback paid is unrecoverable"""

        def execute(query, *_args):
            if query == CREATE_STORE_CREDIT_ENTRY:
                raise RuntimeError("boom")

        self._cursor_mock.execute.side_effect = execute

        with self.assertRaises(RepositoryException):
            self.sut.finish(
                tournament_id=30, awards=[], credit_entries=[self._credit()]
            )

        self._conn_mock.rollback.assert_called_once()
        self._conn_mock.commit.assert_not_called()
