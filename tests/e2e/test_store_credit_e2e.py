"""
@module e2e.test_store_credit_e2e

End-to-end of store credit: the real app, the real database, no mocks.

Two skips guard this module, and they are different questions. The first is
the one every e2e suite here asks — is there a Postgres to talk to — and the
pipeline runner answers no. The second is new: `store_credit_entry` arrives in
changeSet 034, and the development database is not migrated by the suite, so
until somebody runs the migration the table is simply not there. That is a
state of the environment and not a broken expectation, so the suite skips
instead of failing, and it skips without breaking collection: both answers are
computed once, at import, and a missing table makes `table_exists` answer
False rather than raise.

What is pinned here is the half of the design that unit tests cannot reach:
that the balance really is a SUM over the movements, read back through the API
by the player and by the counter; that the statement guarding it refuses to go
below zero against the real database; and that closing a tournament twice
credits the cashback once.

Every movement the suite writes is deleted again, by id or by tournament, so a
run leaves the development database as it found it. Nothing is deleted by
player: the statement of a store is not this suite's to wipe.
"""

import unittest
from datetime import timedelta
from unittest import TestCase

from fastapi.testclient import TestClient
from httpx import Response

from main import app
from tests.e2e.e2e_support import (
    ORGANIZER_EMAIL,
    PLAYER_EMAIL,
    STRANGER_EMAIL,
    active_company_id,
    auth_header,
    create_stranger_organizer,
    database_available,
    delete_stranger_organizer,
    player_totals,
    purge_store_credit,
    purge_tournament,
    put_under_way,
    restore_player_totals,
    seed_active_registrations,
    shift_tournament_dates,
    snapshot_player_totals,
    store_credit_balance,
    table_exists,
    tournament_payload,
)
from utils import datetime_utils

HAS_DATABASE = database_available()
HAS_STORE_CREDIT = table_exists("store_credit_entry")

# Naive local time, which is what the tournament date columns hold.
STAMP = "%Y-%m-%dT%H:%M:%S"

# What the tournament of the closing suite advertises back, in cents, and what
# it pays its champion as credit. Written out rather than derived, so a change
# to either fails here instead of travelling through unnoticed.
CASHBACK_CENTS = 1000
FIRST_PLACE_CREDIT_CENTS = 30000

# A cup pays no points below five players. It has nothing to do with the
# credit — that is the point of one of the tests — but the field is seeded
# anyway so the close is the ordinary one and not an edge case.
CUP_FLOOR = 5

RUNS_CREDIT = HAS_DATABASE and HAS_STORE_CREDIT
WHY_SKIPPED = "needs a live database with changeSet 034 applied"


@unittest.skipUnless(RUNS_CREDIT, WHY_SKIPPED)
class TestStoreCreditCounterE2E(TestCase):
    """The counter: granting credit, spending it, and the floor at zero"""

    def setUp(self):
        self.client = TestClient(app)
        self.organizer = auth_header(ORGANIZER_EMAIL)
        self.player = auth_header(PLAYER_EMAIL)
        self.written: list[int] = []

        self.company_id = active_company_id()
        if self.company_id is None:
            raise unittest.SkipTest("the seeded organizer has no active company")

        totals = player_totals(PLAYER_EMAIL)
        if totals is None:
            raise unittest.SkipTest("the seeded player has no player profile")

        self.player_id = totals["id"]
        self.player_name = self._player_name()
        # Whatever the store already owes this player. Every assertion is a
        # delta on it, because the development database is shared.
        self.before = store_credit_balance(self.company_id, self.player_id)

    def tearDown(self):
        purge_store_credit(entry_ids=self.written)

    def _player_name(self) -> str:
        """Name of the seeded player, as the search box would be typing it."""
        response = self.client.get("/players/me", headers=self.player)
        self.assertEqual(response.status_code, 200, response.text)

        return response.json()["name"]

    def _organizer_name(self) -> str:
        """Name of the organizer profile, as the whole interface shows it."""
        response = self.client.get("/organizers/me", headers=self.organizer)
        self.assertEqual(response.status_code, 200, response.text)

        return response.json()["name"]

    def _entries_url(self) -> str:
        """The counter route for the player this suite drives."""
        return (
            f"/organizers/me/companies/{self.company_id}"
            f"/credits/{self.player_id}/entries"
        )

    def _record(self, **body) -> Response:
        """Key a movement in at the counter, remembering it for the cleanup."""
        response = self.client.post(
            self._entries_url(), json=body, headers=self.organizer
        )

        if response.status_code == 201:
            self.written.append(response.json()["entry"]["id"])

        return response

    def _grant(self, amount_cents: int = 5000) -> Response:
        """Hand the player credit over the counter."""
        return self._record(
            amountCents=amount_cents, reason="manual", note="Troca de carta avulsa"
        )

    def test_a_manual_grant_is_the_balance_the_player_reads_back(self):
        """The whole round trip: keyed in at the counter, read in the wallet"""
        granted = self._grant(5000)

        self.assertEqual(granted.status_code, 201, granted.text)
        self.assertEqual(granted.json()["balanceCents"], self.before + 5000)

        wallet = self.client.get("/players/me/credits", headers=self.player)

        self.assertEqual(wallet.status_code, 200, wallet.text)
        mine = [
            row for row in wallet.json() if row["companyId"] == self.company_id
        ]
        self.assertEqual(len(mine), 1, wallet.text)
        self.assertEqual(mine[0]["balanceCents"], self.before + 5000)
        # The wallet is drawn from this row alone: the store, where it is,
        # and whether there is a picture to show next to it.
        self.assertIn("address", mine[0])
        self.assertIn("city", mine[0]["address"])
        self.assertIn("hasImage", mine[0])

    def test_the_balance_is_the_sum_of_the_movements_and_not_a_column(self):
        """Three movements, one balance, and nothing stored that could drift"""
        self._grant(5000)
        self._record(amountCents=-2000, reason="redemption", note="Booster")
        last = self._record(amountCents=-500, reason="redemption", note="Sleeve")

        self.assertEqual(last.status_code, 201, last.text)
        self.assertEqual(last.json()["balanceCents"], self.before + 2500)
        self.assertEqual(
            store_credit_balance(self.company_id, self.player_id),
            self.before + 2500,
        )

    def test_the_statement_reads_newest_first(self):
        """It is a statement: what just happened is the first line"""
        self._grant(5000)
        self._record(amountCents=-2000, reason="redemption", note="Booster")

        statement = self.client.get(
            f"/players/me/credits/{self.company_id}/entries", headers=self.player
        )

        self.assertEqual(statement.status_code, 200, statement.text)
        mine = [row for row in statement.json() if row["id"] in self.written]
        self.assertEqual([row["id"] for row in mine], sorted(self.written, reverse=True))
        self.assertEqual(mine[0]["amountCents"], -2000)
        self.assertEqual(mine[0]["note"], "Booster")

    def test_the_player_is_never_told_who_keyed_a_movement_in(self):
        """Whoever was behind the counter is somebody else's name"""
        self._grant(5000)

        statement = self.client.get(
            f"/players/me/credits/{self.company_id}/entries", headers=self.player
        )

        self.assertNotIn("createdByName", statement.json()[0])

    def test_the_counter_is_told_who_keyed_a_movement_in(self):
        """Behind the counter the question is often exactly that"""
        self._grant(5000)

        statement = self.client.get(self._entries_url(), headers=self.organizer)

        self.assertEqual(statement.status_code, 200, statement.text)
        mine = [row for row in statement.json() if row["id"] in self.written]
        self.assertIsNotNone(mine[0]["createdByName"])

    def test_the_movement_is_credited_to_the_profile_and_not_the_account(self):
        """The name on the movement is the name the rest of the screen shows.

        The account and the organizer profile keep separate names, and they
        are routinely different: the seeded organizer signs in as an account
        called "teste" and appears as "Matheus" everywhere in the interface.
        A statement that credited the movement to "teste" would be naming
        somebody the reader of the screen has never seen.
        """
        self._grant(5000)
        profile_name = self._organizer_name()

        statement = self.client.get(self._entries_url(), headers=self.organizer)

        self.assertEqual(statement.status_code, 200, statement.text)
        mine = [row for row in statement.json() if row["id"] in self.written]
        self.assertEqual(mine[0]["createdByName"], profile_name)

    def test_the_organizer_finds_the_player_by_a_piece_of_the_name(self):
        """Typed with the player standing at the counter, case and all"""
        self._grant(5000)
        fragment = self.player_name[:4].upper()

        found = self.client.get(
            f"/organizers/me/companies/{self.company_id}/credits",
            params={"search": fragment},
            headers=self.organizer,
        )

        self.assertEqual(found.status_code, 200, found.text)
        self.assertIn(
            self.player_id, [row["playerId"] for row in found.json()], found.text
        )

    def test_a_name_nobody_has_finds_nobody(self):
        """An empty list, which is the answer the dropdown prints"""
        found = self.client.get(
            f"/organizers/me/companies/{self.company_id}/credits",
            params={"search": "zzzzzznobody"},
            headers=self.organizer,
        )

        self.assertEqual(found.status_code, 200, found.text)
        self.assertEqual(found.json(), [])

    def test_spending_more_than_the_balance_is_refused(self):
        """A negative balance would be the shop asking a player for money"""
        self._grant(2000)

        refused = self._record(
            amountCents=-(self.before + 2500), reason="redemption", note="Booster box"
        )

        self.assertEqual(refused.status_code, 400, refused.text)
        self.assertEqual(
            refused.json()["resultData"]["details"],
            {"balanceCents": self.before + 2000},
        )
        # And the refusal really wrote nothing.
        self.assertEqual(
            store_credit_balance(self.company_id, self.player_id), self.before + 2000
        )

    def test_spending_the_balance_down_to_zero_is_allowed(self):
        """Zero is not negative: the player spent exactly what they had"""
        self._grant(2000)

        spent = self._record(
            amountCents=-(self.before + 2000), reason="redemption", note="Booster box"
        )

        self.assertEqual(spent.status_code, 201, spent.text)
        self.assertEqual(spent.json()["balanceCents"], 0)

    def test_a_tournament_reason_cannot_be_keyed_in_at_the_counter(self):
        """The close of a tournament writes those, and it writes them once"""
        for reason in ("tournament_cashback", "tournament_prize"):
            with self.subTest(reason=reason):
                refused = self._record(
                    amountCents=1000, reason=reason, note="de onde?"
                )

                self.assertEqual(refused.status_code, 400, refused.text)

    def test_a_manual_grant_without_a_note_is_refused(self):
        """Credit appearing for no stated reason is what nobody can audit"""
        refused = self._record(amountCents=1000, reason="manual")

        self.assertEqual(refused.status_code, 400, refused.text)

    def test_a_movement_of_zero_is_refused(self):
        """It would be a line in the statement that moves nothing"""
        refused = self._record(amountCents=0, reason="manual", note="nada")

        self.assertEqual(refused.status_code, 400, refused.text)

    def test_a_player_cannot_reach_the_counter(self):
        """Spending is done by the organizer: the player only ever reads"""
        refused = self.client.post(
            self._entries_url(),
            json={"amountCents": 100000, "reason": "manual", "note": "para mim"},
            headers=self.player,
        )

        self.assertEqual(refused.status_code, 403, refused.text)

    def test_the_counter_needs_a_token(self):
        """401 before anything else is considered"""
        anonymous = self.client.get(
            f"/organizers/me/companies/{self.company_id}/credits"
        )

        self.assertEqual(anonymous.status_code, 401, anonymous.text)


@unittest.skipUnless(RUNS_CREDIT, WHY_SKIPPED)
class TestStoreCreditOfAnotherStoreE2E(TestCase):
    """What an organizer sees of a store that is not theirs: a refusal"""

    def setUp(self):
        self.client = TestClient(app)
        create_stranger_organizer()
        self.stranger = auth_header(STRANGER_EMAIL)

        self.company_id = active_company_id()
        if self.company_id is None:
            raise unittest.SkipTest("the seeded organizer has no active company")

        totals = player_totals(PLAYER_EMAIL)
        if totals is None:
            raise unittest.SkipTest("the seeded player has no player profile")

        self.player_id = totals["id"]

    def tearDown(self):
        delete_stranger_organizer()

    def test_reading_the_credit_of_another_store_is_refused(self):
        """403 and not 404: a company id is not a secret worth hiding"""
        refused = self.client.get(
            f"/organizers/me/companies/{self.company_id}/credits",
            headers=self.stranger,
        )

        self.assertEqual(refused.status_code, 403, refused.text)

    def test_crediting_at_another_store_is_refused(self):
        """The one that matters: nobody spends somebody else's credit"""
        before = store_credit_balance(self.company_id, self.player_id)

        refused = self.client.post(
            f"/organizers/me/companies/{self.company_id}"
            f"/credits/{self.player_id}/entries",
            json={"amountCents": 100000, "reason": "manual", "note": "nao e minha"},
            headers=self.stranger,
        )

        self.assertEqual(refused.status_code, 403, refused.text)
        self.assertEqual(
            store_credit_balance(self.company_id, self.player_id), before
        )

    def test_uploading_a_picture_of_another_store_is_refused(self):
        """This route keeps the 404 the rest of the companies routes answer"""
        refused = self.client.put(
            f"/organizers/me/companies/{self.company_id}/image",
            files={"file": ("loja.png", b"\x89PNG\r\n\x1a\n", "image/png")},
            headers=self.stranger,
        )

        self.assertEqual(refused.status_code, 404, refused.text)


@unittest.skipUnless(RUNS_CREDIT, WHY_SKIPPED)
class TestStoreCreditFromTournamentE2E(TestCase):
    """What closing a tournament credits, and that it credits it once"""

    def setUp(self):
        self.client = TestClient(app)
        self.organizer = auth_header(ORGANIZER_EMAIL)
        self.player = auth_header(PLAYER_EMAIL)
        self.tournament_id = None
        self.totals_before = snapshot_player_totals()

        self.company_id = active_company_id()
        if self.company_id is None:
            raise unittest.SkipTest("the seeded organizer has no active company")

        totals = player_totals(PLAYER_EMAIL)
        if totals is None:
            raise unittest.SkipTest("the seeded player has no player profile")

        self.player_id = totals["id"]
        self.before = store_credit_balance(self.company_id, self.player_id)

        created = self.client.post(
            "/organizers/me/tournaments",
            json=tournament_payload(
                self.company_id,
                cashback=CASHBACK_CENTS,
                prizes=[
                    {
                        "placement": 1,
                        "kind": "credit",
                        "amountCents": FIRST_PLACE_CREDIT_CENTS,
                    }
                ],
            ),
            headers=self.organizer,
        )
        self.assertEqual(created.status_code, 201, created.text)
        self.tournament_id = created.json()["id"]

        published = self.client.post(
            f"/organizers/me/tournaments/{self.tournament_id}/publish",
            headers=self.organizer,
        )
        self.assertEqual(published.status_code, 200, published.text)

        registered = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations", headers=self.player
        )
        self.assertIn(registered.status_code, (200, 201), registered.text)
        self.registration_id = registered.json()["id"]

        # A field over the floor of a cup, so the close is the ordinary one.
        if len(seed_active_registrations(self.tournament_id, CUP_FLOOR)) < CUP_FLOOR:
            raise unittest.SkipTest("not enough seeded players to fill the field")

    def tearDown(self):
        restore_player_totals(self.totals_before)

        if self.tournament_id:
            # purge_tournament removes the movements first: they point at the
            # tournament, and a cashback row would hold the delete.
            purge_tournament(self.tournament_id)

    def _play_it(self) -> None:
        """Put the afternoon behind the tournament and start it.

        The dates alone never closed anything: `in_progress` is written by the
        start route, so the standings of a tournament nobody started cannot be
        typed whatever the clock says. What this suite measures is the credit
        a closing tournament hands out, not the boundary, so it walks the two
        calls the organizer makes on the day — tick the whole field, press
        start — before closing it.
        """
        now = datetime_utils.now()
        shift_tournament_dates(
            self.tournament_id,
            (now - timedelta(days=2)).strftime(STAMP),
            (now - timedelta(days=2) + timedelta(hours=6)).strftime(STAMP),
            (now - timedelta(days=3)).strftime(STAMP),
        )

        started = put_under_way(self.client, self.organizer, self.tournament_id)
        self.assertEqual(started.status_code, 200, started.text)

    def _win_it(self) -> Response:
        """Close the tournament with the driven player in first place."""
        return self.client.post(
            f"/organizers/me/tournaments/{self.tournament_id}/finish",
            json={
                "placements": [
                    {"registrationId": self.registration_id, "placement": 1}
                ]
            },
            headers=self.organizer,
        )

    def test_closing_credits_the_cashback_and_the_prize(self):
        """Both promises land as movements at the store that hosted it"""
        self._play_it()

        closed = self._win_it()

        self.assertEqual(closed.status_code, 200, closed.text)
        self.assertEqual(
            store_credit_balance(self.company_id, self.player_id),
            self.before + CASHBACK_CENTS + FIRST_PLACE_CREDIT_CENTS,
        )

    def test_the_statement_names_the_tournament_each_movement_came_from(self):
        """"Cashback do Cup do Bairro", not an amount with no story"""
        self._play_it()
        self._win_it()

        statement = self.client.get(
            f"/players/me/credits/{self.company_id}/entries", headers=self.player
        )

        self.assertEqual(statement.status_code, 200, statement.text)
        mine = [
            row for row in statement.json() if row["tournamentId"] == self.tournament_id
        ]
        self.assertEqual(
            sorted(row["reason"] for row in mine),
            ["tournament_cashback", "tournament_prize"],
        )
        for row in mine:
            self.assertIsNotNone(row["tournamentName"])
            # Nobody keyed these in: the closing transaction wrote them.
            self.assertIsNone(row["note"])

    def test_closing_twice_credits_the_cashback_once(self):
        """A double click cannot hand the same afternoon over twice"""
        self._play_it()

        first = self._win_it()
        again = self._win_it()

        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(again.status_code, 409, again.text)
        self.assertEqual(
            store_credit_balance(self.company_id, self.player_id),
            self.before + CASHBACK_CENTS + FIRST_PLACE_CREDIT_CENTS,
        )

    def test_the_store_shows_up_in_the_wallet_of_the_player(self):
        """The credit is read where it will be spent, with the address"""
        self._play_it()
        self._win_it()

        wallet = self.client.get("/players/me/credits", headers=self.player)

        self.assertEqual(wallet.status_code, 200, wallet.text)
        mine = [row for row in wallet.json() if row["companyId"] == self.company_id]
        self.assertEqual(len(mine), 1, wallet.text)
        self.assertEqual(
            mine[0]["balanceCents"],
            self.before + CASHBACK_CENTS + FIRST_PLACE_CREDIT_CENTS,
        )

    def test_the_organizer_who_ran_it_is_credited_nothing(self):
        """A store owner must not be able to pay themselves by closing events"""
        self._play_it()

        self._win_it()

        # The account has no `player` row at all, so there is nobody for the
        # close to credit, and nothing in it may bring one into existence.
        self.assertIsNone(player_totals(ORGANIZER_EMAIL))
