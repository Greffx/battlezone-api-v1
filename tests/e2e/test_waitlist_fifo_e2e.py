"""
@module e2e.test_waitlist_fifo_e2e

End-to-end of the waitlist (BP-64): the seat that opens is offered to the first of
the queue only, for thirty minutes; the player accepts, pays or declines, and the
job passes on the offers that ran out. The real app and the real database; the
mail provider and the payment gateway are mocked, so nothing here leaves the
machine. Skips when there is no Postgres.

The players are seeded straight through SQL with the prefix `bp64b-` (a literal
prefix, listed before it is deleted), because signing up sends an email and the
subject here is the queue, not onboarding.
"""

import gc
import threading
import unittest
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

import requests
from fastapi.testclient import TestClient

from application.domain.enums.notification_type import NotificationType
from application.domain.enums.registration_status import RegistrationStatus
from application.domain.models.payment_check import PaymentCheckList
from application.services.notifications_service import NotificationsService
from application.services.payment_reconciliation_service import PaymentReconciliationService
from application.services.registrations_service import RegistrationsService
from application.services.tournaments_service import TournamentsService
from infrastructure.clients.mercado_pago_client import MercadoPagoClient
from infrastructure.clients.resend_client import ResendClient
from infrastructure.repositories.company_payment_accounts_repository import (
    CompanyPaymentAccountsRepository,
)
from infrastructure.repositories.registrations_repository import RegistrationsRepository
from infrastructure.repositories.tournaments_repository import TournamentsRepository
from jobs import advance_waitlists, reconcile_payments
from main import app
from tests.e2e.e2e_support import (
    E2ETestCase,
    auth_header,
    database_available,
    gateway_stamp,
    notify_payment,
    purge_tournament,
)
from utils import datetime_utils
from utils.sql_db_utils import DbUtils

HAS_DATABASE = database_available()
PREFIX = "bp64b-"
MAX_PLAYERS = 8


def _execute(sql: str, params: dict = None) -> list:
    """Run one statement on a connection of its own and answer its rows."""
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(sql, params or {})
            rows = cur.fetchall() if cur.description else []
            connection.commit()

            return rows
    finally:
        connection.close()


def _seed_players(names: list[str]) -> dict:
    """Create the players of the suite: an account and a profile each."""
    seeded = {}

    for name in names:
        email = f"{PREFIX}{name}@example.com"
        [user] = _execute(
            """
            INSERT INTO users (name, email, phone, status, password)
            VALUES (%(name)s, %(email)s, '11999990000', TRUE, 'not-a-usable-hash')
            RETURNING id
            """,
            {"name": f"BP64 {name}", "email": email},
        )
        [player] = _execute(
            """
            INSERT INTO player (user_id, name, email)
            VALUES (%(user_id)s, %(name)s, %(email)s)
            RETURNING id
            """,
            {"user_id": user["id"], "name": f"BP64 {name}", "email": email},
        )
        seeded[name] = {
            "email": email,
            "user_id": user["id"],
            "player_id": player["id"],
            "headers": auth_header(email),
        }

    return seeded


def _purge_players() -> None:
    """Delete the players of the suite, by the literal prefix, printing them first."""
    found = _execute(
        "SELECT id, email FROM users WHERE left(email, %(n)s) = %(prefix)s ORDER BY id",
        {"prefix": PREFIX, "n": len(PREFIX)},
    )
    emails = [row["email"] for row in found]
    print(f"\n[bp64b] deleting {len(found)} account(s): {emails}")
    ids = [row["id"] for row in found]

    if not ids:
        return

    _execute("DELETE FROM notification WHERE user_id = ANY(%(ids)s)", {"ids": ids})
    _execute(
        "DELETE FROM registration WHERE player_id IN "
        "(SELECT id FROM player WHERE user_id = ANY(%(ids)s))",
        {"ids": ids},
    )
    _execute("DELETE FROM player WHERE user_id = ANY(%(ids)s)", {"ids": ids})
    _execute("DELETE FROM users WHERE id = ANY(%(ids)s)", {"ids": ids})


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestWaitlistFifoE2E(E2ETestCase):
    """The queue, the offer, the answer and the job"""

    @classmethod
    def setUpClass(cls):
        _purge_players()
        seated = [f"s{n}" for n in range(1, MAX_PLAYERS + 1)]
        cls.people = _seed_players(seated + ["q1", "q2", "q3"])

    @classmethod
    def tearDownClass(cls):
        _purge_players()

    def setUp(self):
        super().setUp()
        self.addCleanup(gc.collect)
        self.offer_email = self._mock_mail("send_waitlist_offer_email")
        self.lost_email = self._mock_mail("send_waitlist_expired_email")
        patcher = patch.object(advance_waitlists.logging, "basicConfig")
        patcher.start()
        self.addCleanup(patcher.stop)
        # The suite does not depend on the hour it runs: the night and its pause are
        # switched off here, and the tests of the night set the clock themselves.
        self.quiet_patch = patch(
            "application.services.registrations_service.in_quiet_hours", return_value=False
        )
        self.deadline_patch = patch(
            "application.services.registrations_service.offer_deadline",
            side_effect=lambda start: start + timedelta(minutes=30),
        )
        self.quiet_patch.start()
        self.deadline_patch.start()
        self.addCleanup(self.quiet_patch.stop)
        self.addCleanup(self.deadline_patch.stop)

    def _mock_mail(self, name: str) -> MagicMock:
        """Replace one email of the provider by a mock, for the whole test."""
        patcher = patch.object(ResendClient, name, return_value=f"e2e-{name}")
        mocked = patcher.start()
        self.addCleanup(patcher.stop)

        return mocked

    def _seat_everybody(self) -> None:
        """Take every seat of the tournament with the seated players, straight through SQL."""
        self._seat_players(MAX_PLAYERS)

    def _seat_players(self, count: int) -> None:
        """Confirm the first `count` seated players of the suite in the tournament, through SQL."""
        for name in (f"s{n}" for n in range(1, count + 1)):
            _execute(
                """
                INSERT INTO registration (player_id, tournament_id, status, registered_at)
                VALUES (%(player)s, %(tournament)s, 'confirmed', LOCALTIMESTAMP)
                """,
                {"player": self.people[name]["player_id"], "tournament": self.tournament_id},
            )

    def _full_queue(self, *, queued=("q1", "q2", "q3"), **overrides) -> int:
        """A tournament of eight seats, all taken, with these players queued through the API."""
        self.tournament_id = self.open_tournament(maxPlayers=MAX_PLAYERS, **overrides)

        self._seat_everybody()

        for position, name in enumerate(queued, start=1):
            joined = self.client.post(
                f"/tournaments/{self.tournament_id}/registrations",
                headers=self.people[name]["headers"],
                json={"acceptWaitlistRules": True},
            )
            self.assertEqual(joined.status_code, 201, joined.text)
            self.assertEqual(joined.json()["status"], "waitlisted")
            self.assertEqual(joined.json()["waitlistPosition"], position)
            gc.collect()

        return self.tournament_id

    def _row(self, name: str) -> dict:
        """The stored registration of a player in this tournament."""
        [row] = _execute(
            """
            SELECT status, held_until, waitlist_notified_at
            FROM registration
            WHERE tournament_id = %(tournament)s AND player_id = %(player)s
            """,
            {"tournament": self.tournament_id, "player": self.people[name]["player_id"]},
        )

        return row

    def _row_id(self, name: str) -> int:
        """Id of the registration of a player in this tournament."""
        [row] = _execute(
            "SELECT id FROM registration WHERE tournament_id = %(t)s AND player_id = %(p)s",
            {"t": self.tournament_id, "p": self.people[name]["player_id"]},
        )

        return row["id"]

    def _status(self, name: str) -> str:
        return self._row(name)["status"]

    def _bell(self, name: str, link: str = None) -> list[dict]:
        """The notifications of a player about this tournament (or at this link), oldest first.

        About this tournament is its page and its payment page: the offer of a paid seat opens
        the payment.
        """
        page = f"/campeonatos/{self.tournament_id}"

        return _execute(
            """
            SELECT type, title, body, link
            FROM notification
            WHERE user_id = %(user)s AND link = ANY(%(links)s)
            ORDER BY id
            """,
            {
                "user": self.people[name]["user_id"],
                "links": [link] if link else [page, f"{page}/pagamento"],
            },
        )

    def _free_a_seat_silently(self, name: str = "s1") -> None:
        """Cancel a seat straight in the table, as if nobody had been told."""
        _execute(
            "UPDATE registration SET status = 'cancelled' "
            "WHERE tournament_id = %(tournament)s AND player_id = %(player)s",
            {"tournament": self.tournament_id, "player": self.people[name]["player_id"]},
        )

    def _expire_the_offer(self, name: str, *, seconds: int = 360) -> None:
        """Move the deadline of an offer to the past: six minutes, which is beyond the grace
        the job gives a checkout (five), unless the test says otherwise."""
        _execute(
            "UPDATE registration SET held_until = LOCALTIMESTAMP - %(late)s * INTERVAL '1 second' "
            "WHERE tournament_id = %(tournament)s AND player_id = %(player)s",
            {
                "tournament": self.tournament_id,
                "player": self.people[name]["player_id"],
                "late": seconds,
            },
        )

    def _cancel_own(self, name: str):
        return self.client.delete(
            f"/tournaments/{self.tournament_id}/registrations/me",
            headers=self.people[name]["headers"],
        )

    def _job(self) -> int:
        """Run the command of the job, as cron does, on its own connection."""
        return advance_waitlists.main([])

    # -- 1: only the first of the queue is offered the seat ------------------

    def test_a_cancellation_offers_the_seat_to_the_first_of_the_queue_only(self):
        """Three queued, one seat opens: the first is held 30 minutes and told, the rest wait"""
        self._full_queue()

        cancelled = self._cancel_own("s1")

        self.assertEqual(cancelled.status_code, 204)
        first = self._row("q1")
        self.assertEqual(first["status"], "held")
        left = first["held_until"] - datetime_utils.now()
        self.assertTrue(timedelta(minutes=29) < left <= timedelta(minutes=30), left)
        self.assertEqual((self._status("q2"), self._status("q3")), ("waitlisted", "waitlisted"))
        # Bell: only the first, with the new text and, the seat being paid, the payment page.
        [notice] = self._bell("q1")
        self.assertEqual(notice["type"], NotificationType.WAITLIST_SEAT_OPEN.value)
        self.assertEqual(notice["link"], f"/campeonatos/{self.tournament_id}/pagamento")
        self.assertIn("é sua por 30 minutos", notice["body"])
        self.assertEqual(self._bell("q2") + self._bell("q3"), [])
        # Email: once, to the first, with the button of a paid tournament.
        self.offer_email.assert_called_once()
        sent = self.offer_email.call_args.kwargs
        self.assertEqual(sent["email"], self.people["q1"]["email"])
        self.assertTrue(sent["paid"])
        self.assertEqual(sent["held_until"], first["held_until"])
        # What the screen reads: the offer, and the new place in the queue.
        mine = self.client.get(
            f"/tournaments/{self.tournament_id}/registrations/me",
            headers=self.people["q1"]["headers"],
        ).json()
        self.assertEqual(mine["status"], "held")
        self.assertIsNotNone(mine["heldUntil"])
        self.assertIsNone(mine["waitlistPosition"])
        second = self.client.get(
            f"/tournaments/{self.tournament_id}/registrations/me",
            headers=self.people["q2"]["headers"],
        ).json()
        self.assertEqual(second["waitlistPosition"], 1)

    def test_the_organizer_removing_a_player_offers_the_seat_the_same_way(self):
        """The other door that frees a seat"""
        self._full_queue()
        [registration] = _execute(
            "SELECT id FROM registration WHERE tournament_id = %(t)s AND player_id = %(p)s",
            {"t": self.tournament_id, "p": self.people["s2"]["player_id"]},
        )

        url = (
            f"/organizers/me/tournaments/{self.tournament_id}"
            f"/registrations/{registration["id"]}"
        )
        removed = self.client.patch(
            url,
            json={"status": "cancelled"},
            headers=self.organizer,
        )

        self.assertEqual(removed.status_code, 200, removed.text)
        self.assertEqual(self._status("q1"), "held")
        self.assertEqual(self._status("q2"), "waitlisted")

    def test_two_free_seats_go_to_the_first_two(self):
        """Never more offers than seats, in the order of the queue"""
        self._full_queue()

        self.assertEqual(self._cancel_own("s1").status_code, 204)
        self.assertEqual(self._cancel_own("s2").status_code, 204)

        self.assertEqual(
            [self._status(name) for name in ("q1", "q2", "q3")], ["held", "held", "waitlisted"]
        )
        self.assertEqual(self.offer_email.call_count, 2)

    def test_two_seats_freed_at_once_are_handed_out_by_one_pass_of_the_job(self):
        """The job counts the seats and offers exactly that many"""
        self._full_queue()
        self._free_a_seat_silently("s1")
        self._free_a_seat_silently("s2")

        self.assertEqual(self._job(), 0)

        self.assertEqual(
            [self._status(name) for name in ("q1", "q2", "q3")], ["held", "held", "waitlisted"]
        )
        self.assertEqual(self._job(), 0)
        self.assertEqual(
            [self._status(name) for name in ("q1", "q2", "q3")], ["held", "held", "waitlisted"]
        )
        self.assertEqual(self.offer_email.call_count, 2)

    def test_a_newcomer_does_not_take_the_seat_promised_to_the_queue(self):
        """A free seat with somebody queued: whoever signs up now queues behind"""
        self._full_queue(queued=("q1",))
        self._free_a_seat_silently("s1")

        joined = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations",
            headers=self.people["q2"]["headers"],
            json={"acceptWaitlistRules": True},
        )

        self.assertEqual(joined.status_code, 201, joined.text)
        self.assertEqual(joined.json()["status"], "waitlisted")
        self.assertEqual(joined.json()["waitlistPosition"], 2)

    # -- 2: accept (free) and pay (paid) -------------------------------------

    def test_the_first_accepts_in_a_free_tournament_and_is_confirmed(self):
        """Accept: held becomes confirmed and the deadline is gone"""
        self.require_free_tournament_slot()
        self._full_queue(entryFee=0)
        self._cancel_own("s1")

        accepted = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations/me/accept",
            headers=self.people["q1"]["headers"],
        )

        self.assertEqual(accepted.status_code, 200, accepted.text)
        self.assertEqual(accepted.json()["status"], "confirmed")
        self.assertIsNone(accepted.json()["heldUntil"])
        self.assertEqual(self._status("q1"), "confirmed")
        self.assertFalse(self.offer_email.call_args.kwargs["paid"])

    def test_accepting_is_not_possible_in_a_paid_tournament(self):
        """Paid: the seat is confirmed by the payment"""
        self._full_queue()
        self._cancel_own("s1")

        refused = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations/me/accept",
            headers=self.people["q1"]["headers"],
        )

        self.assertEqual(refused.status_code, 409)
        self.assertEqual(
            refused.json()["resultData"]["description"],
            "Neste torneio, a vaga é confirmada com o pagamento.",
        )
        self.assertEqual(self._status("q1"), "held")

    def test_the_first_pays_inside_the_deadline_and_is_confirmed(self):
        """Paid: the checkout of the held seat, the webhook confirms it"""
        self._full_queue()
        self._cancel_own("s1")

        paid = self.pay(headers=self.people["q1"]["headers"])

        self.assertEqual(paid.status_code, 200, paid.text)
        self.assertEqual(paid.json()["status"], "confirmed")
        self.assertIsNone(paid.json()["heldUntil"])

    def test_accepting_without_an_offer_is_refused(self):
        """Anybody who is not holding an offer gets 409"""
        self._full_queue()

        for name in ("q1", "s3"):
            with self.subTest(player=name):
                refused = self.client.post(
                    f"/tournaments/{self.tournament_id}/registrations/me/accept",
                    headers=self.people[name]["headers"],
                )

                self.assertEqual(refused.status_code, 409)

    # -- 3: decline ----------------------------------------------------------

    def test_declining_leaves_the_queue_and_the_next_gets_the_offer_at_once(self):
        """Cancelled, no email to the decliner, the second one is offered on the spot"""
        self._full_queue()
        self._cancel_own("s1")
        self.offer_email.reset_mock()

        declined = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations/me/decline",
            headers=self.people["q1"]["headers"],
        )

        self.assertEqual(declined.status_code, 204)
        self.assertEqual(self._status("q1"), "cancelled")
        self.assertEqual(self._status("q2"), "held")
        self.assertEqual(self._status("q3"), "waitlisted")
        self.lost_email.assert_not_called()
        self.offer_email.assert_called_once()
        self.assertEqual(
            self.offer_email.call_args.kwargs["email"], self.people["q2"]["email"]
        )
        kinds = [notice["type"] for notice in self._bell("q1")]
        self.assertNotIn(NotificationType.WAITLIST_OFFER_EXPIRED.value, kinds)

    def test_declining_without_an_offer_is_refused(self):
        """Only a held registration declines"""
        self._full_queue()

        refused = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations/me/decline",
            headers=self.people["q1"]["headers"],
        )

        self.assertEqual(refused.status_code, 409)
        self.assertEqual(self._status("q1"), "waitlisted")

    def test_declining_or_accepting_a_seat_already_given_up_says_the_way_back(self):
        """Cancelled (declined or run out): the 409 explains it without claiming which"""
        self._full_queue()
        self._cancel_own("s1")
        self.client.post(
            f"/tournaments/{self.tournament_id}/registrations/me/decline",
            headers=self.people["q1"]["headers"],
        )

        for route in ("decline", "accept"):
            with self.subTest(route=route):
                again = self.client.post(
                    f"/tournaments/{self.tournament_id}/registrations/me/{route}",
                    headers=self.people["q1"]["headers"],
                )

                self.assertEqual(again.status_code, 409)
                self.assertEqual(
                    again.json()["resultData"]["description"],
                    "Esta vaga não está mais reservada para você: o prazo de 30 minutos "
                    "terminou ou ela foi recusada. Se ainda quiser jogar, entre na fila de novo.",
                )

    def test_whoever_left_the_queue_can_come_back_at_the_end(self):
        """A declined registration signs up again and goes to the end of the line"""
        self._full_queue()
        self._cancel_own("s1")
        self.client.post(
            f"/tournaments/{self.tournament_id}/registrations/me/decline",
            headers=self.people["q1"]["headers"],
        )

        again = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations",
            headers=self.people["q1"]["headers"],
            json={"acceptWaitlistRules": True},
        )

        self.assertEqual(again.status_code, 201, again.text)
        self.assertEqual(again.json()["status"], "waitlisted")
        self.assertEqual(again.json()["waitlistPosition"], 2)

    def test_the_old_claim_route_is_gone(self):
        """Nobody takes a seat by themselves any more"""
        self._full_queue()

        response = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations/me/claim",
            headers=self.people["q1"]["headers"],
        )

        self.assertIn(response.status_code, (404, 405))

    # -- 4: the offer that ran out -------------------------------------------

    def test_the_job_cancels_the_offer_that_ran_out_and_offers_the_next(self):
        """Lost turn: cancelled, told with the short email and the bell; the second is offered"""
        self._full_queue()
        self._cancel_own("s1")
        self.offer_email.reset_mock()
        self._expire_the_offer("q1")

        self.assertEqual(self._job(), 0)

        self.assertEqual(self._status("q1"), "cancelled")
        self.assertEqual(self._status("q2"), "held")
        self.assertEqual(self._status("q3"), "waitlisted")
        self.lost_email.assert_called_once()
        self.assertEqual(
            self.lost_email.call_args.kwargs["email"], self.people["q1"]["email"]
        )
        self.assertEqual(
            [notice["type"] for notice in self._bell("q1")],
            [
                NotificationType.WAITLIST_SEAT_OPEN.value,
                NotificationType.WAITLIST_OFFER_EXPIRED.value,
            ],
        )
        self.assertEqual(self.offer_email.call_args.kwargs["email"], self.people["q2"]["email"])

        # Run again: nothing left to do, nobody is told twice.
        self.assertEqual(self._job(), 0)
        self.assertEqual(self.lost_email.call_count, 1)
        self.assertEqual(self.offer_email.call_count, 1)

    def test_accepting_or_paying_after_the_deadline_is_refused_and_cancels(self):
        """Late: the contract's sentence, 409, and the registration left the queue"""
        self.require_free_tournament_slot()
        self._full_queue(entryFee=0)
        self._cancel_own("s1")
        self._expire_the_offer("q1")

        late = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations/me/accept",
            headers=self.people["q1"]["headers"],
        )

        self.assertEqual(late.status_code, 409)
        self.assertEqual(
            late.json()["resultData"]["description"],
            "O prazo para aceitar a vaga terminou e você saiu da fila.",
        )
        self.assertEqual(self._status("q1"), "cancelled")

    def test_paying_after_the_deadline_is_refused_and_cancels(self):
        """Paid tournament: the checkout of an offer that ran out answers the same sentence"""
        self._full_queue()
        self._cancel_own("s1")
        self._expire_the_offer("q1")

        late = self.pay(headers=self.people["q1"]["headers"])

        self.assertEqual(late.status_code, 409)
        self.assertEqual(
            late.json()["resultData"]["description"],
            "O prazo para aceitar a vaga terminou e você saiu da fila.",
        )
        self.assertEqual(self._status("q1"), "cancelled")

    def test_a_job_that_finds_the_lock_taken_does_nothing(self):
        """One run at a time: with the lock held elsewhere the pass leaves and offers nothing"""
        self._full_queue()
        self._free_a_seat_silently("s1")
        holder = DbUtils.connect()

        try:
            with holder.cursor() as cur:
                cur.execute("SELECT pg_try_advisory_lock(640001) AS locked")
                self.assertTrue(cur.fetchone()["locked"])

            self.assertEqual(self._job(), 0)

            self.assertEqual(self._status("q1"), "waitlisted")
            self.offer_email.assert_not_called()
        finally:
            holder.close()

        self.assertEqual(self._job(), 0)
        self.assertEqual(self._status("q1"), "held")

    # -- 6: a payment that ran out frees the seat ----------------------------

    def test_a_payment_that_ran_out_frees_a_seat_the_job_offers(self):
        """awaiting_payment past its deadline: nobody touched it, the job finds the free seat"""
        self._full_queue()
        _execute(
            """
            UPDATE registration
            SET status = 'awaiting_payment', held_until = LOCALTIMESTAMP + INTERVAL '10 minutes'
            WHERE tournament_id = %(t)s AND player_id = %(p)s
            """,
            {"t": self.tournament_id, "p": self.people["s1"]["player_id"]},
        )
        self.assertEqual(self._job(), 0)
        self.assertEqual(self._status("q1"), "waitlisted")
        self._expire_the_offer("s1")

        self.assertEqual(self._job(), 0)

        self.assertEqual(self._status("q1"), "held")
        self.assertEqual(self._status("q2"), "waitlisted")

    # -- 7: nothing is offered ----------------------------------------------

    def test_nothing_is_offered_when_the_tournament_started_was_cancelled_or_closed_its_list(self):
        """Started, cancelled, decklist deadline: the seat is free and nobody gets it"""
        for case in ("started", "cancelled", "decklist"):
            with self.subTest(case=case):
                self._full_queue(requiresDecklist=case == "decklist")
                self._free_a_seat_silently("s1")

                if case == "started":
                    _execute(
                        "UPDATE tournament SET status = 'in_progress' WHERE id = %(id)s",
                        {"id": self.tournament_id},
                    )
                elif case == "cancelled":
                    cancelled = self.client.delete(
                        f"/organizers/me/tournaments/{self.tournament_id}",
                        headers=self.organizer,
                    )
                    self.assertEqual(cancelled.status_code, 204, cancelled.text)
                else:
                    now = datetime_utils.now()
                    _execute(
                        "UPDATE tournament SET starts_at = %(s)s, ends_at = %(e)s, "
                        "registration_closes_at = %(c)s WHERE id = %(id)s",
                        {
                            "s": now + timedelta(minutes=5),
                            "e": now + timedelta(hours=5),
                            "c": now + timedelta(minutes=2),
                            "id": self.tournament_id,
                        },
                    )

                self.assertEqual(self._job(), 0)

                self.assertEqual(
                    [self._status(name) for name in ("q1", "q2", "q3")], ["waitlisted"] * 3
                )
                self.offer_email.assert_not_called()
                self.assertEqual(self._bell("q1"), [])
                # The next case starts from a clean tournament.
                purge_tournament(self.tournament_id)
                self.tournament_id = None

    # -- payments in review hold the seat -------------------------------------

    def _checkout_and_overdue(self, name: str = "q1", *, seconds: int = 360) -> tuple:
        """The first of the queue is offered the seat, opens the checkout, lets the deadline pass.

        Returns:
            tuple: the payment reference of the checkout and the deadline, already past
        """
        self._cancel_own("s1")
        opened = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations/me/checkout",
            headers=self.people[name]["headers"],
        )
        self.assertEqual(opened.status_code, 200, opened.text)
        reference = self.gateway.preferences[-1]["external_reference"]
        self._expire_the_offer(name, seconds=seconds)
        [row] = _execute(
            "SELECT held_until FROM registration WHERE tournament_id = %(t)s AND player_id = %(p)s",
            {"t": self.tournament_id, "p": self.people[name]["player_id"]},
        )

        return reference, row["held_until"]

    def test_a_payment_in_review_inside_the_deadline_holds_the_seat_and_confirms_later(self):
        """19:19:50 for a deadline of 19:20:00, approved at 19:23: confirmed, never refunded,
        and the next one in the queue is offered nothing"""
        self._full_queue()
        reference, deadline = self._checkout_and_overdue()
        created = deadline - timedelta(seconds=10)
        self.gateway.put_payment(reference, "in_process", created)
        self.offer_email.reset_mock()

        self.assertEqual(self._job(), 0)
        self.assertEqual(self._job(), 0)

        self.assertEqual(self._status("q1"), "held")
        self.assertEqual(self._status("q2"), "waitlisted")
        self.offer_email.assert_not_called()
        self.lost_email.assert_not_called()
        # The approval arrives after the deadline.
        notified = notify_payment(
            self.client,
            company_id=self.company_id,
            payment_id=self.gateway.pay_last_checkout(created=created),
        )

        self.assertEqual(notified.status_code, 200, notified.text)
        self.assertEqual(self._status("q1"), "confirmed")
        self.assertEqual(self.gateway.refunds, [])
        self.assertEqual(self._status("q2"), "waitlisted")
        # The queue only moves with a seat that is really free.
        self.assertEqual(self._job(), 0)
        self.assertEqual(self._status("q2"), "waitlisted")

    def test_a_payment_that_was_refused_after_the_deadline_frees_the_seat_for_the_next(self):
        """In review at first (held), rejected later: the next pass lets it go, offers the seat"""
        self._full_queue()
        reference, deadline = self._checkout_and_overdue()
        self.gateway.put_payment(reference, "in_process", deadline - timedelta(seconds=10))
        self.assertEqual(self._job(), 0)
        self.assertEqual(self._status("q1"), "held")
        self.gateway.searchable[reference][0]["status"] = "rejected"

        self.assertEqual(self._job(), 0)

        self.assertEqual(self._status("q1"), "cancelled")
        self.assertEqual(self._status("q2"), "held")

    def test_a_payment_created_after_the_deadline_does_not_hold_the_seat_and_is_refunded(self):
        """The hour of the payment is what counts: late is late"""
        self._full_queue()
        reference, deadline = self._checkout_and_overdue()
        created = deadline + timedelta(seconds=30)
        self.gateway.put_payment(reference, "approved", created)

        self.assertEqual(self._job(), 0)

        self.assertEqual(self._status("q1"), "cancelled")
        self.assertEqual(self._status("q2"), "held")
        notified = notify_payment(
            self.client,
            company_id=self.company_id,
            payment_id=self.gateway.pay_last_checkout(created=created),
        )
        self.assertEqual(notified.status_code, 200, notified.text)
        self.assertEqual(self._status("q1"), "cancelled")
        self.assertEqual(len(self.gateway.refunds), 1)

    def test_a_gateway_that_does_not_answer_does_not_take_the_seat_away(self):
        """The search fails: nobody is expired now; when it answers again the rules apply"""
        self._full_queue()
        self._checkout_and_overdue()
        self.gateway.search_error = requests.ConnectionError("down")

        self.assertEqual(self._job(), 0)

        self.assertEqual(self._status("q1"), "held")
        self.assertEqual(self._status("q2"), "waitlisted")
        self.gateway.search_error = None

        self.assertEqual(self._job(), 0)

        self.assertEqual(self._status("q1"), "cancelled")
        self.assertEqual(self._status("q2"), "held")

    def test_a_direct_payment_in_review_past_its_deadline_is_not_revived_by_signing_up_again(self):
        """awaiting_payment with a live payment: the seat is still the player's"""
        self.tournament_id = self.open_tournament(maxPlayers=MAX_PLAYERS)
        headers = self.people["q1"]["headers"]
        url = f"/tournaments/{self.tournament_id}/registrations"
        signed = self.client.post(url, headers=headers)
        self.assertEqual(signed.json()["status"], "awaiting_payment")
        self.client.post(
            f"/tournaments/{self.tournament_id}/registrations/me/checkout", headers=headers
        )
        reference = self.gateway.preferences[-1]["external_reference"]
        self._expire_the_offer("q1")
        self.gateway.put_payment(reference, "pending", datetime_utils.now() - timedelta(minutes=2))

        again = self.client.post(url, headers=headers)

        self.assertEqual(again.status_code, 409)
        self.assertEqual(again.json()["resultData"]["reason"], "already_registered")
        self.assertEqual(self._status("q1"), "awaiting_payment")

    def _refused_sign_up(self, name: str, reason: str, sentence: str) -> None:
        """The sign-up of a player answers 409 with this reason and sentence, and stores nothing."""
        url = f"/tournaments/{self.tournament_id}/registrations"
        headers = self.people[name]["headers"]

        refused = self.client.post(url, headers=headers, json={"acceptWaitlistRules": True})

        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertEqual(refused.json()["resultData"]["reason"], reason)
        self.assertEqual(refused.json()["resultData"]["description"], sentence)
        gc.collect()
        self.assertEqual(self.client.get(url + "/me", headers=headers).status_code, 404)
        gc.collect()

    def test_a_full_tournament_without_a_waitlist_refuses_with_tournament_full(self):
        """Every seat taken and no queue: `tournament_full`"""
        self.tournament_id = self.open_tournament(maxPlayers=MAX_PLAYERS, allowsWaitlist=False)
        self._seat_everybody()

        self._refused_sign_up("q1", "tournament_full", "O torneio lotou e não tem fila de espera.")

    def test_a_full_tournament_with_a_full_waitlist_refuses_with_waitlist_full(self):
        """Six seats taken and the queue at its limit of three: `waitlist_full`"""
        self.tournament_id = self.open_tournament(maxPlayers=6)
        self._seat_players(6)
        for name in ("q1", "q2", "q3"):
            joined = self.client.post(
                f"/tournaments/{self.tournament_id}/registrations",
                headers=self.people[name]["headers"],
                json={"acceptWaitlistRules": True},
            )
            self.assertEqual(joined.json()["status"], "waitlisted", joined.text)
            gc.collect()

        self._refused_sign_up("s7", "waitlist_full", "O torneio e a fila de espera estão lotados.")

    # -- the rules of the queue ---------------------------------------------

    def test_entering_the_queue_without_accepting_the_rules_is_refused(self):
        """409 with the sentence, nothing stored; with the acceptance, the moment is stored"""
        self.tournament_id = self.open_tournament(maxPlayers=MAX_PLAYERS)
        self._seat_everybody()
        url = f"/tournaments/{self.tournament_id}/registrations"
        headers = self.people["q1"]["headers"]

        for body in (None, {}, {"acceptWaitlistRules": False}):
            with self.subTest(body=body):
                refused = self.client.post(url, headers=headers, json=body)

                self.assertEqual(refused.status_code, 409)
                self.assertEqual(
                    refused.json()["resultData"]["description"],
                    "Para entrar na fila de espera, leia e aceite as regras da fila.",
                )
                self.assertEqual(
                    refused.json()["resultData"]["reason"], "waitlist_rules_required"
                )
                gc.collect()
                self.assertEqual(
                    self.client.get(url + "/me", headers=headers).status_code, 404
                )
                gc.collect()

        accepted = self.client.post(url, headers=headers, json={"acceptWaitlistRules": True})

        self.assertEqual(accepted.status_code, 201, accepted.text)
        self.assertEqual(accepted.json()["status"], "waitlisted")
        [row] = _execute(
            "SELECT waitlist_rules_accepted_at FROM registration "
            "WHERE tournament_id = %(t)s AND player_id = %(p)s",
            {"t": self.tournament_id, "p": self.people["q1"]["player_id"]},
        )
        self.assertIsNotNone(row["waitlist_rules_accepted_at"])

    def test_coming_back_to_the_queue_stores_the_acceptance_again(self):
        """Whoever left the queue and enters again has to accept again, and the moment is
        written on the revived row (the acceptance of the first time is wiped to prove it)"""
        self.tournament_id = self.open_tournament(maxPlayers=MAX_PLAYERS)
        self._seat_everybody()
        url = f"/tournaments/{self.tournament_id}/registrations"
        headers = self.people["q1"]["headers"]
        self.client.post(url, headers=headers, json={"acceptWaitlistRules": True})
        self.assertEqual(self._cancel_own("q1").status_code, 204)
        _execute(
            "UPDATE registration SET waitlist_rules_accepted_at = NULL "
            "WHERE tournament_id = %(t)s AND player_id = %(p)s",
            {"t": self.tournament_id, "p": self.people["q1"]["player_id"]},
        )

        refused = self.client.post(url, headers=headers)
        again = self.client.post(url, headers=headers, json={"acceptWaitlistRules": True})

        self.assertEqual(refused.status_code, 409)
        self.assertEqual(refused.json()["resultData"]["reason"], "waitlist_rules_required")
        self.assertEqual(again.status_code, 201, again.text)
        self.assertEqual(again.json()["status"], "waitlisted")
        [row] = _execute(
            "SELECT waitlist_rules_accepted_at, registered_at FROM registration "
            "WHERE tournament_id = %(t)s AND player_id = %(p)s",
            {"t": self.tournament_id, "p": self.people["q1"]["player_id"]},
        )
        self.assertEqual(row["waitlist_rules_accepted_at"], row["registered_at"])

    def test_taking_a_seat_directly_needs_no_acceptance_and_stores_none(self):
        """The rules are for the queue"""
        self.tournament_id = self.open_tournament(maxPlayers=MAX_PLAYERS)

        signed = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations",
            headers=self.people["q1"]["headers"],
        )

        self.assertEqual(signed.status_code, 201, signed.text)
        self.assertEqual(signed.json()["status"], "awaiting_payment")
        [row] = _execute(
            "SELECT waitlist_rules_accepted_at FROM registration "
            "WHERE tournament_id = %(t)s AND player_id = %(p)s",
            {"t": self.tournament_id, "p": self.people["q1"]["player_id"]},
        )
        self.assertIsNone(row["waitlist_rules_accepted_at"])

    # -- no offers at night --------------------------------------------------

    def _the_clock_says(self, moment: datetime) -> None:
        """Run the service as if it were this moment, with the real rules of the night."""
        self.quiet_patch.stop()
        self.deadline_patch.stop()
        patcher = patch("application.services.registrations_service.now", return_value=moment)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_seat_that_opens_at_23h_is_offered_at_8h_with_30_minutes(self):
        """Night: the job offers nothing; the first pass of the morning offers, until 08:30"""
        self._full_queue()
        tomorrow = _tomorrow()
        self._free_a_seat_silently("s1")
        self._the_clock_says(tomorrow.replace(hour=23))

        self.assertEqual(self._job(), 0)

        self.assertEqual(self._status("q1"), "waitlisted")
        self.offer_email.assert_not_called()
        self.assertEqual(self._bell("q1"), [])
        self._the_clock_says(tomorrow + timedelta(days=1, hours=8))

        self.assertEqual(self._job(), 0)

        first = self._row("q1")
        self.assertEqual(first["status"], "held")
        self.assertEqual(first["held_until"], tomorrow + timedelta(days=1, hours=8, minutes=30))
        self.assertEqual(self._status("q2"), "waitlisted")

    def test_an_offer_at_21h50_runs_out_at_8h20_of_the_next_day(self):
        """The deadline is paused through the night; the email and the bell say the real one"""
        self._full_queue()
        tomorrow = _tomorrow()
        self._free_a_seat_silently("s1")
        self._the_clock_says(tomorrow.replace(hour=21, minute=50))

        self.assertEqual(self._job(), 0)

        deadline = tomorrow + timedelta(days=1, hours=8, minutes=20)
        self.assertEqual(self._row("q1")["held_until"], deadline)
        self.assertEqual(self.offer_email.call_args.kwargs["held_until"], deadline)
        [notice] = self._bell("q1")
        self.assertIn(f"até 08:20 de {deadline:%d/%m}", notice["body"])
        # Through the night nothing expires; at 08:21 the offer runs out, the next is offered.
        self._the_clock_says(tomorrow.replace(hour=23, minute=30))
        self.assertEqual(self._job(), 0)
        self.assertEqual(self._status("q1"), "held")
        self._the_clock_says(tomorrow + timedelta(days=1, hours=8, minutes=21))

        self.assertEqual(self._job(), 0)

        self.assertEqual(self._status("q1"), "cancelled")
        self.assertEqual(self._status("q2"), "held")
        self.assertEqual(
            self._row("q2")["held_until"], tomorrow + timedelta(days=1, hours=8, minutes=51)
        )

    # -- the checkout past its deadline keeps its seat until the job decides ---

    def _insert_registration(
        self,
        tournament_id: int,
        name: str,
        status: str,
        *,
        held_until=None,
        reference=None,
        registered_at=None,
    ) -> None:
        """Put a registration of one of the suite players in a tournament, straight through SQL."""
        _execute(
            """
            INSERT INTO registration
                (player_id, tournament_id, status, registered_at, held_until, payment_reference)
            VALUES
                (%(player)s, %(tournament)s, %(status)s,
                 COALESCE(%(registered_at)s, LOCALTIMESTAMP), %(held_until)s, %(reference)s)
            """,
            {
                "player": self.people[name]["player_id"],
                "tournament": tournament_id,
                "status": status,
                "held_until": held_until,
                "reference": reference,
                "registered_at": registered_at,
            },
        )

    def _status_in(self, tournament_id: int, name: str) -> str:
        """The stored status of a player in any tournament."""
        [row] = _execute(
            "SELECT status FROM registration WHERE tournament_id = %(t)s AND player_id = %(p)s",
            {"t": tournament_id, "p": self.people[name]["player_id"]},
        )

        return row["status"]

    def _another_tournament(self) -> int:
        """Open one more tournament of the same store, purged with the test."""
        tournament_id = self.open_tournament(maxPlayers=MAX_PLAYERS)
        self.addCleanup(purge_tournament, tournament_id)

        return tournament_id

    def test_the_last_seat_held_by_a_late_payment_is_not_sold_twice(self):
        """Eight seats, seven confirmed, the last awaiting payment past its deadline with a
        Pix created inside it. The newcomer is queued (the 409 of the rules without the
        acceptance), the late approval confirms, and the tournament ends with eight
        confirmed, never nine. The gateway is not asked on any of those requests"""
        self.tournament_id = self.open_tournament(maxPlayers=MAX_PLAYERS)
        self._seat_players(MAX_PLAYERS - 1)
        url = f"/tournaments/{self.tournament_id}/registrations"
        first = self.people["q1"]["headers"]
        newcomer = self.people["q2"]["headers"]
        self.assertEqual(self.client.post(url, headers=first).json()["status"], "awaiting_payment")
        self.assertEqual(
            self.client.post(url + "/me/checkout", headers=first).status_code, 200
        )
        reference = self.gateway.preferences[-1]["external_reference"]
        self._expire_the_offer("q1")
        [row] = _execute(
            "SELECT held_until FROM registration WHERE tournament_id = %(t)s AND player_id = %(p)s",
            {"t": self.tournament_id, "p": self.people["q1"]["player_id"]},
        )
        created = row["held_until"] - timedelta(seconds=10)
        self.gateway.put_payment(reference, "pending", created)
        self.gateway.searches = 0

        refused = self.client.post(url, headers=newcomer)
        queued = self.client.post(url, headers=newcomer, json={"acceptWaitlistRules": True})
        cannot_pay = self.client.post(url + "/me/checkout", headers=newcomer)

        self.assertEqual(refused.status_code, 409)
        self.assertEqual(refused.json()["resultData"]["reason"], "waitlist_rules_required")
        self.assertEqual(queued.status_code, 201, queued.text)
        self.assertEqual(queued.json()["status"], "waitlisted")
        self.assertEqual(cannot_pay.status_code, 409)
        self.assertEqual(self.gateway.searches, 0)
        # The job asks the gateway, finds the Pix, and the seat it holds is not free.
        self.assertEqual(self._job(), 0)
        self.assertEqual(self.gateway.searches, 1)
        self.assertEqual(self._status("q1"), "awaiting_payment")
        self.assertEqual(self._status("q2"), "waitlisted")
        # The Pix is approved after the deadline: the seat was the payer's.
        notified = notify_payment(
            self.client,
            company_id=self.company_id,
            payment_id=self.gateway.pay_last_checkout(created=created),
        )

        self.assertEqual(notified.status_code, 200, notified.text)
        self.assertEqual(self.gateway.refunds, [])
        self.assertEqual(self._job(), 0)
        self.assertEqual(self._status("q2"), "waitlisted")
        [total] = _execute(
            "SELECT COUNT(*) AS n FROM registration WHERE tournament_id = %(t)s "
            "AND status = 'confirmed'",
            {"t": self.tournament_id},
        )
        self.assertEqual(total["n"], MAX_PLAYERS)

    def test_giving_a_seat_back_never_asks_the_gateway_about_an_overdue_checkout(self):
        """With a Pix pending past its deadline, cancelling, declining and the organizer
        removing a player keep that seat and ask the gateway nothing"""
        self._full_queue()
        reference, deadline = self._checkout_and_overdue()
        self.gateway.put_payment(reference, "pending", deadline - timedelta(seconds=10))
        self.gateway.searches = 0

        self.assertEqual(self._cancel_own("s2").status_code, 204)
        # Seven seats are taken (the overdue checkout is one), one is free: q2 got it.
        self.assertEqual(self._status("q2"), "held")
        declined = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations/me/decline",
            headers=self.people["q2"]["headers"],
        )
        self.assertEqual(declined.status_code, 204, declined.text)
        removed_id = self._row_id("s3")
        removed = self.client.patch(
            f"/organizers/me/tournaments/{self.tournament_id}/registrations/{removed_id}",
            json={"status": "cancelled"},
            headers=self.organizer,
        )
        self.assertEqual(removed.status_code, 200, removed.text)

        self.assertEqual(self.gateway.searches, 0)
        self.assertEqual(self._status("q1"), "held")
        self.assertEqual(self._status("q3"), "held")

    def test_a_seat_held_by_a_payment_costs_one_seat_and_only_in_its_own_tournament(self):
        """Eight seats, six confirmed, one held by a Pix in review: one seat is free and the
        first of the queue gets it, though another tournament has an overdue registration of
        its own that nobody resolved"""
        self.tournament_id = self.open_tournament(maxPlayers=MAX_PLAYERS)
        elsewhere = self._another_tournament()
        self._seat_players(MAX_PLAYERS - 2)
        url = f"/tournaments/{self.tournament_id}/registrations"
        payer = self.people["q1"]["headers"]
        self.client.post(url, headers=payer)
        self.client.post(url + "/me/checkout", headers=payer)
        reference = self.gateway.preferences[-1]["external_reference"]
        self._expire_the_offer("q1")
        [row] = _execute(
            "SELECT held_until FROM registration WHERE tournament_id = %(t)s AND player_id = %(p)s",
            {"t": self.tournament_id, "p": self.people["q1"]["player_id"]},
        )
        self.gateway.put_payment(reference, "in_process", row["held_until"] - timedelta(seconds=5))
        self._insert_registration(
            self.tournament_id, "q2", "waitlisted"
        )
        self._insert_registration(
            elsewhere,
            "q3",
            "awaiting_payment",
            held_until=datetime_utils.now() - timedelta(minutes=5),
        )

        self.assertEqual(self._job(), 0)

        self.assertEqual(self._status("q1"), "awaiting_payment")
        self.assertEqual(self._status("q2"), "held")

    def test_a_checkout_nobody_paid_is_let_go_for_good_and_asked_about_once(self):
        """awaiting_payment past its deadline, no payment at the gateway, nobody queued: the
        job finds the tournament anyway, cancels it with no mail, asks the gateway once, and
        the seat is free for a newcomer"""
        self.tournament_id = self.open_tournament(maxPlayers=MAX_PLAYERS)
        self._seat_players(MAX_PLAYERS - 1)
        url = f"/tournaments/{self.tournament_id}/registrations"
        abandoned = self.people["q1"]["headers"]
        self.client.post(url, headers=abandoned)
        self.client.post(url + "/me/checkout", headers=abandoned)
        self._expire_the_offer("q1")
        self.gateway.searches = 0

        self.assertEqual(self._job(), 0)
        self.assertEqual(self._job(), 0)

        self.assertEqual(self._status("q1"), "cancelled")
        self.assertEqual(self.gateway.searches, 1)
        self.lost_email.assert_not_called()
        self.assertEqual(self._bell("q1"), [])
        taken = self.client.post(url, headers=self.people["q2"]["headers"])
        self.assertEqual(taken.json()["status"], "awaiting_payment")

    def test_a_pass_and_the_requests_touch_only_their_own_tournament(self):
        """Three tournaments: a pass over the first leaves the expired offer of the second and
        the abandoned checkout of the third alone, and asks the gateway nothing about them; the
        job then visits all three, the one with only an expired offer and the one with only an
        abandoned checkout included, and tells only the player who lost an offer"""
        first = self._full_queue()
        second = self._another_tournament()
        third = self._another_tournament()
        self._free_a_seat_silently("s1")
        past = datetime_utils.now() - timedelta(minutes=2)
        self._insert_registration(second, "q1", "held", held_until=past)
        # Somebody who has been waiting in the second tournament longer than anybody in the first.
        self._insert_registration(
            second, "q3", "waitlisted", registered_at=past - timedelta(days=1)
        )
        self._insert_registration(
            third,
            "q2",
            "awaiting_payment",
            held_until=past - timedelta(minutes=4),
            reference="bp64e3-abandoned",
        )
        self.gateway.searches = 0

        done = _worker_service()._offer_free_seats(  # pylint: disable=protected-access
            tournament_id=first, tasks=None, ask_gateway=True
        )

        self.assertEqual((done.offered, done.expired, done.abandoned), (1, 0, 0))
        self.assertEqual(self._status("q1"), "held")
        self.assertEqual(self._status_in(second, "q1"), "held")
        self.assertEqual(self._status_in(third, "q2"), "awaiting_payment")
        self.assertEqual(self.gateway.searches, 0)
        # The place in the queue counts the queue of its own tournament only.
        mine = self.client.get(
            f"/tournaments/{first}/registrations/me", headers=self.people["q2"]["headers"]
        )
        self.assertEqual(mine.json()["waitlistPosition"], 1)

        self.assertEqual(self._job(), 0)

        self.assertEqual(self._status_in(second, "q1"), "cancelled")
        self.assertEqual(self._status_in(third, "q2"), "cancelled")
        [lost] = _execute(
            "SELECT held_until FROM registration WHERE tournament_id = %(t)s AND player_id = %(p)s",
            {"t": second, "p": self.people["q1"]["player_id"]},
        )
        # The job keeps the deadline it cancelled for (a late payment revives with it).
        self.assertIsNotNone(lost["held_until"])
        self.assertEqual(self.gateway.searches, 1)
        self.lost_email.assert_called_once()
        self.assertEqual(
            self.lost_email.call_args.kwargs["email"], self.people["q1"]["email"]
        )
        # The seat that offer left goes to the one who waited in that tournament.
        self.assertEqual(self._status_in(second, "q3"), "held")
        # The first tournament was not disturbed by the others.
        self.assertEqual(self._status("q1"), "held")
        self.assertEqual(self._status("q2"), "waitlisted")

    def test_the_overdue_checkouts_of_one_tournament_do_not_fill_another(self):
        """Eight overdue checkouts in one tournament, none of its seats counted in the other:
        a newcomer takes a seat of the empty one directly, and the payment that follows
        confirms"""
        busy = self._another_tournament()
        past = datetime_utils.now() - timedelta(minutes=2)

        for n in range(1, MAX_PLAYERS + 1):
            self._insert_registration(
                busy, f"s{n}", "awaiting_payment", held_until=past, reference=f"bp64e3-late-{n}"
            )

        self.tournament_id = self.open_tournament(maxPlayers=MAX_PLAYERS)

        signed = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations",
            headers=self.people["q1"]["headers"],
        )

        self.assertEqual(signed.json()["status"], "awaiting_payment")
        paid = self.pay(headers=self.people["q1"]["headers"])
        self.assertEqual(paid.json()["status"], "confirmed", paid.text)
        self.assertEqual(self.gateway.refunds, [])

    # -- the payment due that never opened a checkout (BP-64, amendment 5) -------

    @staticmethod
    def _tournaments_of_the_job() -> list:
        """The ids of the tournaments the job would walk through now."""
        with DbUtils.shared():
            return RegistrationsRepository().list_tournament_ids_with_waitlist(
                now=datetime_utils.now()
            )

    def test_a_payment_due_that_never_opened_a_checkout_is_let_go_by_the_job_with_no_call(self):
        """awaiting_payment past its deadline, no reference: the player who never clicked 'Pagar'.
        The job lists the tournament and cancels the row for good (no deadline, no mail) without
        asking the gateway; the second pass has nothing to list; the registration still in time,
        the confirmed ones and the one of another tournament stay as they were; and the player
        can sign up again"""
        self.tournament_id = self.open_tournament(maxPlayers=MAX_PLAYERS)
        elsewhere = self._another_tournament()
        self._seat_players(MAX_PLAYERS - 2)
        url = f"/tournaments/{self.tournament_id}/registrations"
        abandoned = self.people["q1"]["headers"]
        signed = self.client.post(url, headers=abandoned)
        self.assertEqual(signed.json()["status"], "awaiting_payment")
        in_time = self.client.post(url, headers=self.people["q2"]["headers"])
        self.assertEqual(in_time.json()["status"], "awaiting_payment")
        self._expire_the_offer("q1")
        self._insert_registration(
            elsewhere,
            "q1",
            "awaiting_payment",
            held_until=datetime_utils.now() - timedelta(minutes=5),
        )
        self.assertIn(self.tournament_id, self._tournaments_of_the_job())
        self.gateway.searches = 0

        done = _worker_service()._offer_free_seats(  # pylint: disable=protected-access
            tournament_id=self.tournament_id, tasks=None, ask_gateway=True
        )

        self.assertEqual((done.abandoned, done.expired, done.offered), (1, 0, 0))
        self.assertEqual(self._status("q1"), "cancelled")
        self.assertIsNotNone(self._row("q1")["held_until"])
        self.assertEqual(self._status("q2"), "awaiting_payment")
        self.assertIsNotNone(self._row("q2")["held_until"])
        self.assertEqual(
            [self._status(f"s{n}") for n in range(1, MAX_PLAYERS - 1)],
            ["confirmed"] * (MAX_PLAYERS - 2),
        )
        self.assertEqual(self._status_in(elsewhere, "q1"), "awaiting_payment")
        listed = self._tournaments_of_the_job()
        self.assertNotIn(self.tournament_id, listed)
        self.assertIn(elsewhere, listed)

        self.assertEqual(self._job(), 0)

        self.assertEqual(self._status_in(elsewhere, "q1"), "cancelled")
        self.assertNotIn(elsewhere, self._tournaments_of_the_job())
        self.assertEqual(self._status("q2"), "awaiting_payment")
        self.assertEqual(self.gateway.searches, 0)
        self.assertEqual((self.gateway.preferences, self.gateway.refunds), ([], []))
        self.lost_email.assert_not_called()
        self.assertEqual(self._bell("q1"), [])
        again = self.client.post(url, headers=abandoned)
        self.assertEqual(again.status_code, 201, again.text)
        self.assertEqual(again.json()["status"], "awaiting_payment")

    # -- how a seat is counted ------------------------------------------------

    def test_a_checkout_past_its_deadline_counts_as_one_seat_whether_held_or_awaiting_payment(self):
        """Seven confirmed and one overdue checkout: no seat left, so the newcomer is queued
        (the rules first); six confirmed and one overdue checkout: one seat left, taken
        directly. Counted once, in both kinds of checkout"""
        past = datetime_utils.now() - timedelta(minutes=5)

        for kind in ("held", "awaiting_payment"):
            for confirmed in (MAX_PLAYERS - 1, MAX_PLAYERS - 2):
                with self.subTest(overdue=kind, confirmed=confirmed):
                    self.tournament_id = self.open_tournament(maxPlayers=MAX_PLAYERS)
                    self._seat_players(confirmed)
                    self._insert_registration(
                        self.tournament_id, "q1", kind, held_until=past, reference="bp64e5-overdue"
                    )
                    url = f"/tournaments/{self.tournament_id}/registrations"
                    newcomer = self.people["q2"]["headers"]

                    answer = self.client.post(url, headers=newcomer)

                    if confirmed == MAX_PLAYERS - 1:
                        self.assertEqual(answer.status_code, 409, answer.text)
                        self.assertEqual(
                            answer.json()["resultData"]["reason"], "waitlist_rules_required"
                        )
                    else:
                        self.assertEqual(answer.status_code, 201, answer.text)
                        self.assertEqual(answer.json()["status"], "awaiting_payment")

                    purge_tournament(self.tournament_id)
                    self.tournament_id = None

    def test_a_payment_never_confirms_beyond_the_seats_whatever_the_others_hold(self):
        """The others are confirmed, or held past their deadline, or awaiting payment past it:
        with all the seats taken the payment is refunded and the log says ERROR; with one seat
        left it confirms"""
        past = datetime_utils.now() - timedelta(minutes=5)

        for kind in ("confirmed", "held", "awaiting_payment"):
            for full in (True, False):
                with self.subTest(others=kind, full=full):
                    self.gateway.refunds.clear()
                    self.tournament_id = self.open_tournament(maxPlayers=MAX_PLAYERS)
                    payer = self.people["q1"]["headers"]
                    url = f"/tournaments/{self.tournament_id}/registrations"
                    self.assertEqual(self.client.post(url, headers=payer).status_code, 201)
                    opened = self.client.post(url + "/me/checkout", headers=payer)
                    self.assertEqual(opened.status_code, 200, opened.text)

                    for n in range(1, (MAX_PLAYERS if full else MAX_PLAYERS - 1) + 1):
                        if kind == "confirmed":
                            self._insert_registration(self.tournament_id, f"s{n}", kind)
                        else:
                            self._insert_registration(
                                self.tournament_id,
                                f"s{n}",
                                kind,
                                held_until=past,
                                reference=f"bp64e5-{kind}-{n}",
                            )

                    if full:
                        with self.assertLogs(
                            "application.services.registrations_service", "ERROR"
                        ) as logs:
                            notified = notify_payment(
                                self.client,
                                company_id=self.company_id,
                                payment_id=self.gateway.pay_last_checkout(),
                            )

                        self.assertIn("would exceed", logs.output[0])
                        self.assertEqual(len(self.gateway.refunds), 1)
                        self.assertEqual(self._status("q1"), "awaiting_payment")
                    else:
                        notified = notify_payment(
                            self.client,
                            company_id=self.company_id,
                            payment_id=self.gateway.pay_last_checkout(),
                        )

                        self.assertEqual(self.gateway.refunds, [])
                        self.assertEqual(self._status("q1"), "confirmed")

                    self.assertEqual(notified.status_code, 200, notified.text)
                    purge_tournament(self.tournament_id)
                    self.tournament_id = None

    def test_a_checkout_whose_deadline_is_exactly_now_is_already_overdue(self):
        """The counts, asked of the database with a clock of the test: a deadline equal to now
        is past (it holds the seat on the overdue side, no longer on the valid-hold one), a
        second before it is not; no reference, no count; the registration asking is left out"""
        self.tournament_id = self.open_tournament(maxPlayers=MAX_PLAYERS)
        moment = datetime_utils.now().replace(microsecond=0)
        self._insert_registration(
            self.tournament_id, "s1", "held", held_until=moment, reference="bp64e5-a"
        )
        self._insert_registration(
            self.tournament_id, "s2", "awaiting_payment", held_until=moment, reference="bp64e5-b"
        )
        self._insert_registration(self.tournament_id, "s3", "awaiting_payment", held_until=moment)
        self._insert_registration(self.tournament_id, "s4", "waitlisted")
        self._insert_registration(self.tournament_id, "s5", "confirmed")
        asking = self._row_id("s1")

        with DbUtils.shared():
            repository = RegistrationsRepository()

            self.assertEqual(
                repository.count_overdue_checkouts(tournament_id=self.tournament_id, now=moment), 2
            )
            self.assertEqual(
                repository.count_overdue_checkouts(
                    tournament_id=self.tournament_id, now=moment - timedelta(seconds=1)
                ),
                0,
            )
            self.assertEqual(
                repository.count_seats_taken_by_others(
                    tournament_id=self.tournament_id,
                    registration_id=asking,
                    now=moment,
                ),
                2,
            )

    # -- payment at the last second: the grace of the job and the revival ------------------

    def _direct_checkout(self, name: str = "q1") -> str:
        """A paid tournament with one seat left, taken by this player, who opens the checkout.

        Returns:
            str: the reference of the checkout
        """
        self.tournament_id = self.open_tournament(maxPlayers=MAX_PLAYERS)
        self._seat_players(MAX_PLAYERS - 1)
        url = f"/tournaments/{self.tournament_id}/registrations"
        headers = self.people[name]["headers"]
        signed = self.client.post(url, headers=headers)
        self.assertEqual(signed.json()["status"], "awaiting_payment")
        self.assertEqual(self.client.post(url + "/me/checkout", headers=headers).status_code, 200)

        return self.gateway.preferences[-1]["external_reference"]

    def _confirmed(self) -> int:
        """How many registrations of the tournament are confirmed."""
        [total] = _execute(
            "SELECT COUNT(*) AS n FROM registration WHERE tournament_id = %(t)s "
            "AND status = 'confirmed'",
            {"t": self.tournament_id},
        )

        return total["n"]

    def _refund_status(self, name: str):
        """The refund stored on the registration of a player."""
        [row] = _execute(
            "SELECT refund_status FROM registration WHERE tournament_id = %(t)s "
            "AND player_id = %(p)s",
            {"t": self.tournament_id, "p": self.people[name]["player_id"]},
        )

        return row["refund_status"]

    def _notify_late_payment(self, created: datetime):
        """The webhook of the last checkout, paid at this moment of the gateway."""
        return notify_payment(
            self.client,
            company_id=self.company_id,
            payment_id=self.gateway.pay_last_checkout(created=created),
        )

    def test_a_payment_made_5_seconds_before_the_deadline_survives_a_job_3_seconds_after(self):
        """The hacker's case: the gateway does not show the payment to the search yet when the
        job passes. The grace leaves the registration alone, the job does not even ask, and
        the webhook confirms it with no refund"""
        self._direct_checkout()
        self._expire_the_offer("q1", seconds=3)
        deadline = self._row("q1")["held_until"]
        self.gateway.searches = 0

        self.assertEqual(self._job(), 0)

        self.assertEqual(self._status("q1"), "awaiting_payment")
        self.assertEqual(self.gateway.searches, 0)
        notified = self._notify_late_payment(deadline - timedelta(seconds=5))

        self.assertEqual(notified.status_code, 200, notified.text)
        self.assertEqual(self._status("q1"), "confirmed")
        self.assertEqual(self.gateway.refunds, [])
        self.assertEqual(self._confirmed(), MAX_PLAYERS)

    def test_the_grace_also_holds_the_offer_from_the_next_one_in_the_queue(self):
        """An offer with a checkout, three seconds late: the seat is not offered on, nobody is
        told they lost the turn, and the late approval confirms the player"""
        self._full_queue()
        _, deadline = self._checkout_and_overdue(seconds=3)
        self.offer_email.reset_mock()

        self.assertEqual(self._job(), 0)

        self.assertEqual(self._status("q1"), "held")
        self.assertEqual(self._status("q2"), "waitlisted")
        self.offer_email.assert_not_called()
        self.lost_email.assert_not_called()
        notified = self._notify_late_payment(deadline - timedelta(seconds=5))

        self.assertEqual(notified.status_code, 200, notified.text)
        self.assertEqual(self._status("q1"), "confirmed")
        self.assertEqual(self.gateway.refunds, [])
        self.assertEqual(self._status("q2"), "waitlisted")

    def test_the_job_past_the_grace_cancels_and_a_free_seat_lets_the_late_payment_revive_it(self):
        """Six minutes late and the search still shows nothing: cancelled, with the deadline kept
        (the API does not publish it). The webhook then revives and confirms it, no refund"""
        self._direct_checkout()
        self._expire_the_offer("q1")
        deadline = self._row("q1")["held_until"]

        self.assertEqual(self._job(), 0)

        self.assertEqual(self._status("q1"), "cancelled")
        self.assertEqual(self._row("q1")["held_until"], deadline)
        mine = self.client.get(
            f"/tournaments/{self.tournament_id}/registrations/me",
            headers=self.people["q1"]["headers"],
        )
        self.assertEqual(mine.json()["status"], "cancelled")
        self.assertIsNone(mine.json()["heldUntil"])
        notified = self._notify_late_payment(deadline - timedelta(seconds=5))

        self.assertEqual(notified.status_code, 200, notified.text)
        self.assertEqual(self._status("q1"), "confirmed")
        self.assertIsNone(self._row("q1")["held_until"])
        self.assertEqual(self.gateway.refunds, [])
        self.assertEqual(self._confirmed(), MAX_PLAYERS)

    def test_a_late_payment_finds_the_seat_taken_by_the_next_one_and_is_refunded(self):
        """The job cancelled the offer past the grace and the next one paid for the seat: the
        late payment of the first goes back, an ERROR is logged, the tournament is not over"""
        self._full_queue()
        _, deadline = self._checkout_and_overdue()
        first_payment = self.gateway.pay_last_checkout(created=deadline - timedelta(seconds=5))

        self.assertEqual(self._job(), 0)

        self.assertEqual(self._status("q1"), "cancelled")
        self.assertEqual(self._status("q2"), "held")
        paid = self.pay(headers=self.people["q2"]["headers"])
        self.assertEqual(paid.json()["status"], "confirmed")
        self.assertEqual(self.gateway.refunds, [])

        with self.assertLogs("application.services.registrations_service", "ERROR"):
            notified = notify_payment(
                self.client, company_id=self.company_id, payment_id=first_payment
            )

        self.assertEqual(notified.status_code, 200, notified.text)
        self.assertEqual(self._status("q1"), "cancelled")
        self.assertEqual(len(self.gateway.refunds), 1)
        self.assertEqual(self._refund_status("q1"), "refunded")
        self.assertEqual(self._confirmed(), MAX_PLAYERS)

    def test_a_payment_made_after_the_deadline_is_not_revived_even_when_the_job_cancelled(self):
        """Created a second after the deadline: refunded, as before"""
        self._direct_checkout()
        self._expire_the_offer("q1")
        deadline = self._row("q1")["held_until"]
        self.assertEqual(self._job(), 0)

        notified = self._notify_late_payment(deadline + timedelta(seconds=1))

        self.assertEqual(notified.status_code, 200, notified.text)
        self.assertEqual(self._status("q1"), "cancelled")
        self.assertEqual(len(self.gateway.refunds), 1)

    def test_declining_or_giving_the_seat_back_is_not_revived_by_a_payment_made_before(self):
        """Neither leaves the deadline on the row, so the payment of a checkout the player
        walked away from is refunded"""
        for leave in ("decline", "delete"):
            with self.subTest(leave=leave):
                self._full_queue()
                self._cancel_own("s1")
                url = f"/tournaments/{self.tournament_id}/registrations/me"
                headers = self.people["q1"]["headers"]
                opened = self.client.post(url + "/checkout", headers=headers)
                self.assertEqual(opened.status_code, 200)
                payment = self.gateway.pay_last_checkout(
                    created=self._row("q1")["held_until"] - timedelta(minutes=15)
                )

                if leave == "decline":
                    left = self.client.post(url + "/decline", headers=headers)
                else:
                    left = self._cancel_own("q1")

                self.assertEqual(left.status_code, 204, left.text)
                self.assertEqual(self._status("q1"), "cancelled")
                self.assertIsNone(self._row("q1")["held_until"])
                self.gateway.refunds.clear()
                notified = notify_payment(
                    self.client, company_id=self.company_id, payment_id=payment
                )

                self.assertEqual(notified.status_code, 200, notified.text)
                self.assertEqual(self._status("q1"), "cancelled")
                self.assertEqual(len(self.gateway.refunds), 1)
                if leave == "decline":
                    # What the front tells the player who declines with a payment in progress.
                    self.assertEqual(
                        self._what_the_return_reads(),
                        ("cancelled", "refunded", "registration_closed"),
                    )
                purge_tournament(self.tournament_id)
                self.tournament_id = None

    def test_the_grace_is_only_for_a_checkout_and_the_statements_of_the_job_agree(self):
        """Three minutes past the deadline: the registration with a checkout stays (and the
        job does not ask the gateway), the offer with one stays, the payment due with none is
        let go; a tournament with only a checkout in its grace is not walked, and is at six"""
        self.tournament_id = self.open_tournament(maxPlayers=MAX_PLAYERS)
        elsewhere = self._another_tournament()
        late = datetime_utils.now() - timedelta(minutes=3)
        self._insert_registration(
            self.tournament_id, "q1", "awaiting_payment", held_until=late, reference="bp64e6-a"
        )
        self._insert_registration(self.tournament_id, "q2", "awaiting_payment", held_until=late)
        self._insert_registration(
            self.tournament_id, "q3", "held", held_until=late, reference="bp64e6-b"
        )
        self._insert_registration(
            elsewhere, "q1", "awaiting_payment", held_until=late, reference="bp64e6-c"
        )
        listed = self._tournaments_of_the_job()
        self.assertIn(self.tournament_id, listed)
        self.assertNotIn(elsewhere, listed)
        self.gateway.searches = 0

        self.assertEqual(self._job(), 0)

        self.assertEqual(self._status("q1"), "awaiting_payment")
        self.assertEqual(self._status("q2"), "cancelled")
        self.assertEqual(self._status("q3"), "held")
        self.assertEqual(self._status_in(elsewhere, "q1"), "awaiting_payment")
        self.assertEqual(self.gateway.searches, 0)
        _execute(
            "UPDATE registration SET held_until = LOCALTIMESTAMP - INTERVAL '6 minutes' "
            "WHERE tournament_id = %(t)s",
            {"t": elsewhere},
        )

        self.assertIn(elsewhere, self._tournaments_of_the_job())

    def test_cancelling_a_paid_tournament_marks_the_refund_that_failed_and_refunds_the_rest(self):
        """The read of the account fails once, with a real database error, in the middle of the
        refunds of three paid seats. The failure does not abort the transaction of the next
        write: the first is marked failed, the other two are refunded and marked"""
        self.tournament_id = self.open_tournament(maxPlayers=MAX_PLAYERS)
        url = f"/tournaments/{self.tournament_id}/registrations"

        for name in ("q1", "q2", "q3"):
            headers = self.people[name]["headers"]
            self.assertEqual(self.client.post(url, headers=headers).status_code, 201)
            self.assertEqual(self.pay(headers=headers).json()["status"], "confirmed")

        real = CompanyPaymentAccountsRepository.get_by_company_id
        asked = []

        def fail_the_first_read(repository, company_id):
            asked.append(company_id)

            if len(asked) > 1:
                return real(repository, company_id)

            with patch(
                "infrastructure.repositories.company_payment_accounts_repository."
                "GET_COMPANY_PAYMENT_ACCOUNT_BY_COMPANY_ID",
                "SELECT 1 / 0",
            ):
                return real(repository, company_id)

        with patch.object(
            CompanyPaymentAccountsRepository, "get_by_company_id", fail_the_first_read
        ):
            cancelled = self.client.delete(
                f"/organizers/me/tournaments/{self.tournament_id}", headers=self.organizer
            )

        self.assertEqual(cancelled.status_code, 204, cancelled.text)
        self.assertEqual(
            [self._refund_status(name) for name in ("q1", "q2", "q3")],
            ["failed", "refunded", "refunded"],
        )
        self.assertEqual(len(self.gateway.refunds), 2)

    # -- Emenda 7: payment in progress, refund notice, daily reconciliation -------------------

    def _pix_in_progress(self, name: str = "q1") -> str:
        """A direct sign-up that opened its checkout, whose Pix the webhook reports pending.

        Returns:
            str: the id of the payment
        """
        self._direct_checkout(name)
        payment_id = self.gateway.pay_last_checkout()
        self.gateway.overrides[payment_id] = {
            "status": "pending",
            "date_of_expiration": gateway_stamp(datetime_utils.now() + timedelta(minutes=30)),
        }
        notified = notify_payment(self.client, company_id=self.company_id, payment_id=payment_id)
        self.assertEqual(notified.status_code, 200, notified.text)

        return payment_id

    def _my_registration(self, name: str = "q1"):
        return self.client.get(
            f"/tournaments/{self.tournament_id}/registrations/me",
            headers=self.people[name]["headers"],
        )

    def _pay_again(self, name: str = "q1"):
        return self.client.post(
            f"/tournaments/{self.tournament_id}/registrations/me/checkout",
            headers=self.people[name]["headers"],
        )

    def test_a_pix_waiting_blocks_the_second_pay_and_costs_the_gateway_no_call(self):
        """The webhook says pending: paymentInProgress is true, the second 'Pagar' is a 409
        payment_in_progress with the hour of the Pix, no preference is made, no search is asked"""
        payment_id = self._pix_in_progress()
        preferences = len(self.gateway.preferences)
        self.gateway.searches = 0

        mine = self._my_registration().json()
        again = self._pay_again()

        self.assertTrue(mine["paymentInProgress"])
        self.assertEqual(again.status_code, 409, again.text)
        self.assertEqual(again.json()["resultData"]["reason"], "payment_in_progress")
        self.assertRegex(
            again.json()["resultData"]["description"],
            r"^Você já gerou um PIX para esta inscrição\. Pague pelo código que recebeu; "
            r"ele vale até \d\d:\d\d\.$",
        )
        self.assertEqual(len(self.gateway.preferences), preferences)
        self.assertEqual(self.gateway.searches, 0)
        self.assertEqual(self._row("q1")["status"], "awaiting_payment")
        [stored] = _execute(
            "SELECT last_payment_status, last_payment_id FROM registration "
            "WHERE tournament_id = %(t)s AND player_id = %(p)s",
            {"t": self.tournament_id, "p": self.people["q1"]["player_id"]},
        )
        self.assertEqual(
            (stored["last_payment_status"], stored["last_payment_id"]), ("pending", payment_id)
        )

    def test_a_card_in_analysis_blocks_the_second_pay_with_its_own_message(self):
        """in_process: the 409 says to wait, not to pay again"""
        self._direct_checkout()
        payment_id = self.gateway.pay_last_checkout()
        self.gateway.overrides[payment_id] = {"status": "in_process"}
        notify_payment(self.client, company_id=self.company_id, payment_id=payment_id)

        again = self._pay_again()

        self.assertEqual(again.status_code, 409, again.text)
        self.assertEqual(again.json()["resultData"]["reason"], "payment_in_progress")
        self.assertEqual(
            again.json()["resultData"]["description"],
            "Seu pagamento está em análise no Mercado Pago. Aguarde a confirmação; "
            "não é preciso pagar de novo.",
        )

    def test_an_expired_pix_gives_the_pay_button_back(self):
        """The webhook of the expiry (and, by the hour, the Pix that ran out alone): the next
        'Pagar' opens a checkout again, on the same reference"""
        payment_id = self._pix_in_progress()
        reference = self.gateway.preferences[-1]["external_reference"]
        self.assertEqual(self._pay_again().status_code, 409)

        self.gateway.overrides[payment_id] = {"status": "expired"}
        notified = notify_payment(self.client, company_id=self.company_id, payment_id=payment_id)

        self.assertEqual(notified.status_code, 200, notified.text)
        self.assertFalse(self._my_registration().json()["paymentInProgress"])
        reopened = self._pay_again()
        self.assertEqual(reopened.status_code, 200, reopened.text)
        self.assertEqual(self.gateway.preferences[-1]["external_reference"], reference)
        # And a Pix whose hour passed with no word from the gateway frees it too.
        self.gateway.overrides[payment_id] = {"status": "pending"}
        notify_payment(self.client, company_id=self.company_id, payment_id=payment_id)
        self.assertEqual(self._pay_again().status_code, 409)
        _execute(
            "UPDATE registration "
            "SET last_payment_expires_at = LOCALTIMESTAMP - INTERVAL '1 minute' "
            "WHERE tournament_id = %(t)s",
            {"t": self.tournament_id},
        )

        self.assertFalse(self._my_registration().json()["paymentInProgress"])
        self.assertEqual(self._pay_again().status_code, 200)

    def test_a_rejected_payment_gives_the_pay_button_back(self):
        """The webhook says rejected after in_process"""
        self._direct_checkout()
        payment_id = self.gateway.pay_last_checkout()
        self.gateway.overrides[payment_id] = {"status": "in_process"}
        notify_payment(self.client, company_id=self.company_id, payment_id=payment_id)
        self.assertEqual(self._pay_again().status_code, 409)

        self.gateway.overrides[payment_id] = {"status": "rejected"}
        notify_payment(self.client, company_id=self.company_id, payment_id=payment_id)

        self.assertEqual(self._pay_again().status_code, 200)

    def _three_paid(self) -> list:
        """A paid tournament with q1, q2 and q3 confirmed through the checkout and the webhook."""
        self.tournament_id = self.open_tournament(maxPlayers=MAX_PLAYERS)
        url = f"/tournaments/{self.tournament_id}/registrations"
        names = ("q1", "q2", "q3")

        for name in names:
            headers = self.people[name]["headers"]
            self.assertEqual(self.client.post(url, headers=headers).status_code, 201)
            self.assertEqual(self.pay(headers=headers).json()["status"], "confirmed")

        return list(names)

    def test_cancelling_a_paid_tournament_tells_the_three_players_in_the_bell_and_by_email(self):
        """Each refunded player gets 'Seu pagamento foi devolvido' with the reason and the
        timing, the reason is stored, and the type of the notification is payment_refunded"""
        mail = self._mock_mail("send_payment_refunded_email")
        names = self._three_paid()

        cancelled = self.client.delete(
            f"/organizers/me/tournaments/{self.tournament_id}", headers=self.organizer
        )

        self.assertEqual(cancelled.status_code, 204, cancelled.text)
        self.assertEqual(len(self.gateway.refunds), 3)
        text = "O organizador cancelou o torneio."
        when = "No PIX, o valor volta em instantes. No cartão, aparece conforme a sua fatura."
        for name in names:
            with self.subTest(player=name):
                # The tournament is cancelled: the link opens the registrations of the player.
                [notice] = [
                    n
                    for n in self._bell(name, "/minhas-inscricoes")
                    if n["type"] == "payment_refunded"
                ]
                self.assertEqual(notice["title"], "Seu pagamento foi devolvido")
                self.assertEqual(
                    notice["body"],
                    f"Seu pagamento em E2E - torneio de teste foi devolvido. {text} {when}",
                )
                self.assertEqual(
                    [n for n in self._bell(name) if n["type"] == "payment_refunded"], []
                )
                self.assertEqual(self._refund_status(name), "refunded")
                [row] = _execute(
                    "SELECT refund_reason FROM registration WHERE tournament_id = %(t)s "
                    "AND player_id = %(p)s",
                    {"t": self.tournament_id, "p": self.people[name]["player_id"]},
                )
                self.assertEqual(row["refund_reason"], "tournament_cancelled")
        self.assertEqual(
            sorted(call.kwargs["email"] for call in mail.call_args_list),
            sorted(self.people[name]["email"] for name in names),
        )
        self.assertEqual({call.kwargs["reason_text"] for call in mail.call_args_list}, {text})

    def test_a_refund_that_the_gateway_refuses_is_not_announced(self):
        """Cancelling with a gateway that refuses: marked failed, nobody told it was returned"""
        mail = self._mock_mail("send_payment_refunded_email")
        names = self._three_paid()
        self.gateway.refund_error = requests.ConnectionError("down")

        self.client.delete(
            f"/organizers/me/tournaments/{self.tournament_id}", headers=self.organizer
        )

        for name in names:
            self.assertEqual(self._refund_status(name), "failed")
            self.assertEqual([n for n in self._bell(name) if n["type"] == "payment_refunded"], [])
        mail.assert_not_called()

    def test_a_late_payment_refunded_by_the_webhook_tells_the_player_why(self):
        """The payment made after the deadline: refunded and told, with the stored reason"""
        mail = self._mock_mail("send_payment_refunded_email")
        self._direct_checkout()
        self._expire_the_offer("q1")
        deadline = self._row("q1")["held_until"]
        self.assertEqual(self._job(), 0)

        self._notify_late_payment(deadline + timedelta(seconds=1))

        [notice] = [n for n in self._bell("q1") if n["type"] == "payment_refunded"]
        self.assertEqual(
            notice["body"],
            "Seu pagamento em E2E - torneio de teste foi devolvido. O pagamento foi feito "
            "depois do prazo da inscrição. No PIX, o valor volta em instantes. No cartão, "
            "aparece conforme a sua fatura.",
        )
        mail.assert_called_once()
        self.assertEqual(
            mail.call_args.kwargs["link_path"], f"/campeonatos/{self.tournament_id}"
        )

    def test_the_daily_reconciliation_lists_one_of_each_kind_and_exits_1(self):
        """Against the fake gateway: (a) an approved payment on a cancelled registration with no
        refund, (b) a refund marked failed, (c) a confirmed seat whose payment was refunded.
        Three ERROR lines, no token in the log, exit code 1, and nothing is changed"""
        self.tournament_id = self.open_tournament(maxPlayers=MAX_PLAYERS)
        self._insert_registration(
            self.tournament_id, "q1", "cancelled", reference="bp64e7-approved"
        )
        self.gateway.put_payment(
            "bp64e7-approved", "approved", datetime_utils.now() - timedelta(minutes=3)
        )
        self._insert_registration(self.tournament_id, "q2", "cancelled", reference="bp64e7-failed")
        _execute(
            "UPDATE registration SET payment_id = '555', refund_status = 'failed' "
            "WHERE tournament_id = %(t)s AND player_id = %(p)s",
            {"t": self.tournament_id, "p": self.people["q2"]["player_id"]},
        )
        self._insert_registration(self.tournament_id, "q3", "confirmed", reference="bp64e7-gone")
        _execute(
            "UPDATE registration SET payment_id = '9100001' "
            "WHERE tournament_id = %(t)s AND player_id = %(p)s",
            {"t": self.tournament_id, "p": self.people["q3"]["player_id"]},
        )
        self.gateway.know_payment("9100001", "refunded")
        before = _execute(
            "SELECT id, status, refund_status, payment_id FROM registration "
            "WHERE tournament_id = %(t)s ORDER BY id",
            {"t": self.tournament_id},
        )
        patcher = patch.object(reconcile_payments.logging, "basicConfig")
        patcher.start()
        self.addCleanup(patcher.stop)

        with self.assertLogs(
            "application.services.payment_reconciliation_service", "ERROR"
        ) as logs:
            code = reconcile_payments.main([])

        ours = [line for line in logs.output if f"tournament={self.tournament_id} " in line]
        for kind, name in (
            ("approved_payment_on_cancelled", "q1"),
            ("refund_failed", "q2"),
            ("payment_not_approved", "q3"),
        ):
            self.assertTrue(
                any(
                    f"type={kind} registration={self._row_id(name)} " in line for line in ours
                ),
                (kind, ours),
            )
        print("\n[reconciliation e2e] exit code:", code)
        print("\n".join(ours))
        self.assertEqual(len(ours), 3)
        self.assertEqual(code, 1)
        self.assertNotIn("TOKEN", "\n".join(logs.output).upper().replace("TOKEN_KEY", ""))
        self.assertEqual(
            before,
            _execute(
                "SELECT id, status, refund_status, payment_id FROM registration "
                "WHERE tournament_id = %(t)s ORDER BY id",
                {"t": self.tournament_id},
            ),
        )
        self.assertEqual(self.gateway.refunds, [])

    # -- Emenda 8: the click inside the grace, a notification twice, the reconciliation ----------

    def _click_pay(self, name: str = "q1"):
        """The player clicks "Pagar" on the checkout of their seat."""
        return self.client.post(
            f"/tournaments/{self.tournament_id}/registrations/me/checkout",
            headers=self.people[name]["headers"],
        )

    def test_the_click_on_pay_inside_the_grace_cancels_nothing_and_the_payment_still_confirms(self):
        """A minute past the deadline, the gateway does not show the payment yet: the click is
        answered 'under review' and leaves the seat as it is, so the webhook of the payment
        created 5 seconds before the deadline confirms it, with no refund"""
        self._direct_checkout()
        self._expire_the_offer("q1", seconds=60)
        deadline = self._row("q1")["held_until"]

        clicked = self._click_pay()

        self.assertEqual(clicked.status_code, 409, clicked.text)
        self.assertEqual(clicked.json()["resultData"]["reason"], "payment_under_review")
        self.assertEqual(self._status("q1"), "awaiting_payment")
        self.assertEqual(self._row("q1")["held_until"], deadline)
        notified = self._notify_late_payment(deadline - timedelta(seconds=5))

        self.assertEqual(notified.status_code, 200, notified.text)
        self.assertEqual(self._status("q1"), "confirmed")
        self.assertIsNone(self._row("q1")["held_until"])
        self.assertEqual(self.gateway.refunds, [])
        self.assertIsNone(self._refund_status("q1"))
        self.assertEqual(self._confirmed(), MAX_PLAYERS)

    def test_the_click_on_pay_after_the_grace_cancels_the_registration(self):
        """Six minutes past the deadline, with nothing alive at the gateway: the deadline wins"""
        self._direct_checkout()
        self._expire_the_offer("q1", seconds=360)

        clicked = self._click_pay()

        self.assertEqual(clicked.status_code, 409, clicked.text)
        self.assertNotEqual(clicked.json()["resultData"].get("reason"), "payment_under_review")
        self.assertEqual(self._status("q1"), "cancelled")

    def _late_payment_of_a_cancelled_seat(self) -> str:
        """A direct checkout the job cancelled, and a payment created a second after the deadline.

        Returns:
            str: the payment id, to be notified
        """
        self._direct_checkout()
        self._expire_the_offer("q1")
        deadline = self._row("q1")["held_until"]
        self.assertEqual(self._job(), 0)

        return self.gateway.pay_last_checkout(created=deadline + timedelta(seconds=1))

    def _refund_notices(self, name: str = "q1") -> list:
        """The bell notices of a refund of a player, in this tournament."""
        return [n for n in self._bell(name) if n["type"] == "payment_refunded"]

    def test_a_notification_delivered_twice_refunds_once_and_tells_once(self):
        """The gateway refuses the second refund of the same payment; that failure does not
        overwrite the first refund and does not come with a second notice"""
        mail = self._mock_mail("send_payment_refunded_email")
        self.gateway.reject_repeated_refunds = True
        payment_id = self._late_payment_of_a_cancelled_seat()

        for _ in range(2):
            notified = notify_payment(
                self.client, company_id=self.company_id, payment_id=payment_id
            )
            self.assertEqual(notified.status_code, 200, notified.text)

        self.assertEqual(self._refund_status("q1"), "refunded")
        self.assertEqual(len(self.gateway.refunds), 1)
        self.assertEqual(len(self._refund_notices()), 1)
        mail.assert_called_once()

    def test_two_notifications_of_one_payment_at_the_same_time_end_refunded_and_told_once(self):
        """Run together, one of them may be refused by the gateway first: whichever order they
        write in, the registration ends refunded, with one notice in the bell and one email"""
        mail = self._mock_mail("send_payment_refunded_email")
        self.gateway.reject_repeated_refunds = True
        payment_id = self._late_payment_of_a_cancelled_seat()
        barrier = threading.Barrier(2)
        failures, answers = [], []
        workers = [
            threading.Thread(
                target=_the_notification,
                args=(barrier, failures, answers, self.company_id, payment_id),
            )
            for _ in range(2)
        ]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=120)

        self.assertEqual(failures, [])
        self.assertEqual(answers, [200, 200])
        self.assertEqual(self._refund_status("q1"), "refunded")
        self.assertEqual(len(self.gateway.refunds), 1)
        self.assertEqual(len(self._refund_notices()), 1)
        mail.assert_called_once()

    # -- Emenda 9: the notice of a refund that changes no row, the click far past the grace ------

    def _paid_and_confirmed(self) -> str:
        """q1 signs up for a paid tournament and pays: confirmed, holding payment A.

        Returns:
            str: the payment id of the payment that confirmed it
        """
        self.tournament_id = self.open_tournament(maxPlayers=MAX_PLAYERS)
        headers = self.people["q1"]["headers"]
        url = f"/tournaments/{self.tournament_id}/registrations"
        self.assertEqual(self.client.post(url, headers=headers).status_code, 201)
        self.assertEqual(self.pay(headers=headers).json()["status"], "confirmed")
        [row] = _execute(
            "SELECT payment_id FROM registration WHERE tournament_id = %(t)s AND player_id = %(p)s",
            {"t": self.tournament_id, "p": self.people["q1"]["player_id"]},
        )

        return row["payment_id"]

    def _stored_payment(self) -> dict:
        """What the registration of q1 keeps of its payment."""
        [row] = _execute(
            "SELECT payment_id, refund_status, refund_reason FROM registration "
            "WHERE tournament_id = %(t)s AND player_id = %(p)s",
            {"t": self.tournament_id, "p": self.people["q1"]["player_id"]},
        )

        return row

    def _assert_told_once(self, payment_id: str, text: str, mail: MagicMock) -> None:
        """The payment went back once and q1 got one notice in the bell and one email."""
        self.assertEqual([r["payment_id"] for r in self.gateway.refunds], [payment_id])
        [notice] = self._refund_notices()
        self.assertIn(text, notice["body"])
        mail.assert_called_once()
        self.assertEqual(mail.call_args.kwargs["reason_text"], text)

    def test_a_duplicate_payment_is_refunded_and_told_once_though_the_row_does_not_change(self):
        """The seat is paid by A. B arrives for the same checkout: the row keeps A, B goes back
        and the player hears of it once, however many times the gateway repeats the notice"""
        mail = self._mock_mail("send_payment_refunded_email")
        self.gateway.reject_repeated_refunds = True
        first = self._paid_and_confirmed()
        second = self.gateway.pay_last_checkout()

        for _ in range(2):
            notified = notify_payment(self.client, company_id=self.company_id, payment_id=second)
            self.assertEqual(notified.status_code, 200, notified.text)

        self._assert_told_once(
            second, "Este pagamento era repetido: a sua inscrição já estava paga.", mail
        )
        self.assertEqual(self._status("q1"), "confirmed")
        self.assertEqual(self._stored_payment()["payment_id"], first)
        self.assertIsNone(self._stored_payment()["refund_status"])

    def test_a_payment_of_the_wrong_amount_is_refunded_and_told_once_though_the_row_keeps_another(
        self,
    ):
        """B pays R$ 5,00 for a seat A already paid in full"""
        mail = self._mock_mail("send_payment_refunded_email")
        first = self._paid_and_confirmed()
        second = self.gateway.pay_last_checkout()
        self.gateway.overrides[second] = {"transaction_amount": 5.0}

        notified = notify_payment(self.client, company_id=self.company_id, payment_id=second)

        self.assertEqual(notified.status_code, 200, notified.text)
        self._assert_told_once(second, "O valor pago não era o valor da inscrição.", mail)
        self.assertEqual(self._status("q1"), "confirmed")
        self.assertEqual(self._stored_payment()["payment_id"], first)

    def test_an_old_payment_after_the_player_cancelled_the_paid_seat_is_refunded_and_told_once(
        self,
    ):
        """The player cancels the seat A paid for, and A goes back on the spot (BP-70); payment
        B of the same checkout arrives later and goes back too, each told once"""
        mail = self._mock_mail("send_payment_refunded_email")
        first = self._paid_and_confirmed()
        second = self.gateway.pay_last_checkout()
        self.assertIn(self._cancel_own("q1").status_code, (200, 204))
        self.assertEqual([r["payment_id"] for r in self.gateway.refunds], [first])

        notified = notify_payment(self.client, company_id=self.company_id, payment_id=second)

        self.assertEqual(notified.status_code, 200, notified.text)
        self.assertEqual([r["payment_id"] for r in self.gateway.refunds], [first, second])
        told = [notice["body"] for notice in self._refund_notices()]
        self.assertEqual(len(told), 2)
        self.assertIn("Você cancelou sua inscrição.", told[0])
        self.assertIn("A inscrição já não estava aberta para pagamento.", told[1])
        self.assertEqual(
            [call.kwargs["reason_text"] for call in mail.call_args_list],
            [
                "Você cancelou sua inscrição. "
                "R$ 10,70 serão devolvidos na forma de pagamento usada.",
                "A inscrição já não estava aberta para pagamento.",
            ],
        )
        self.assertEqual(self._status("q1"), "cancelled")
        stored = self._stored_payment()
        self.assertEqual(
            (stored["payment_id"], stored["refund_status"], stored["refund_reason"]),
            (first, "refunded", "player_cancelled"),
        )

    def test_two_notifications_of_one_duplicate_payment_at_the_same_time_tell_once(self):
        """The row never changes for a duplicate, so only the refund tells the two apart: the
        gateway refuses the second one, and the player gets one notice and one email"""
        mail = self._mock_mail("send_payment_refunded_email")
        self.gateway.reject_repeated_refunds = True
        self._paid_and_confirmed()
        second = self.gateway.pay_last_checkout()
        barrier = threading.Barrier(2)
        failures, answers = [], []
        workers = [
            threading.Thread(
                target=_the_notification,
                args=(barrier, failures, answers, self.company_id, second),
            )
            for _ in range(2)
        ]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=120)

        self.assertEqual(failures, [])
        self.assertEqual(answers, [200, 200])
        self._assert_told_once(
            second, "Este pagamento era repetido: a sua inscrição já estava paga.", mail
        )

    def test_a_payment_created_after_the_deadline_notified_inside_the_grace_cancels_and_refunds(
        self,
    ):
        """Created 30 s after the deadline, notified a minute past it: the grace is for a click,
        so the seat is cancelled, the payment goes back as late and the player is told once"""
        mail = self._mock_mail("send_payment_refunded_email")
        self._direct_checkout()
        self._expire_the_offer("q1", seconds=60)
        deadline = self._row("q1")["held_until"]

        notified = self._notify_late_payment(deadline + timedelta(seconds=30))

        self.assertEqual(notified.status_code, 200, notified.text)
        self.assertEqual(self._status("q1"), "cancelled")
        self.assertEqual(len(self.gateway.refunds), 1)
        stored = self._stored_payment()
        self.assertEqual(
            (stored["refund_status"], stored["refund_reason"]), ("refunded", "late_payment")
        )
        self.assertEqual(len(self._refund_notices()), 1)
        mail.assert_called_once()
        # What the return from the checkout reads: the player's own seat and list say why.
        headers = self.people["q1"]["headers"]
        mine = self.client.get(
            f"/tournaments/{self.tournament_id}/registrations/me", headers=headers
        ).json()
        [listed] = [
            item
            for item in self.client.get("/players/me/registrations", headers=headers).json()[
                "items"
            ]
            if item["tournamentId"] == self.tournament_id
        ]
        for read in (mine, listed):
            self.assertEqual(
                (read["status"], read["refundStatus"], read["refundReason"]),
                ("cancelled", "refunded", "late_payment"),
            )
        # The organizer list keeps the mark and not the reason.
        [row] = [
            r
            for r in self.client.get(
                f"/organizers/me/tournaments/{self.tournament_id}/registrations",
                headers=self.organizer,
            ).json()
            if r["playerId"] == self.people["q1"]["player_id"]
        ]
        self.assertEqual(row["refundStatus"], "refunded")
        self.assertNotIn("refundReason", row)

    def _what_the_return_reads(self) -> tuple:
        """Status, refund and reason of the player's own seat, as the return from the checkout
        reads them."""
        mine = self._my_registration()
        self.assertEqual(mine.status_code, 200, mine.text)
        read = mine.json()

        return read["status"], read["refundStatus"], read["refundReason"]

    def test_the_seat_the_job_cancelled_reads_with_no_refund_until_the_webhook_refunds_it(self):
        """Between the job and the webhook the front reads a cancelled seat with no refund and
        no reason; once the late payment is refunded it reads refunded, late payment"""
        payment_id = self._late_payment_of_a_cancelled_seat()

        self.assertEqual(self._what_the_return_reads(), ("cancelled", None, None))
        notified = notify_payment(self.client, company_id=self.company_id, payment_id=payment_id)

        self.assertEqual(notified.status_code, 200, notified.text)
        self.assertEqual(self._what_the_return_reads(), ("cancelled", "refunded", "late_payment"))

    def test_the_seat_the_webhook_expires_reads_with_no_refund_while_the_gateway_refunds(self):
        """The webhook cancels the seat before it asks for the refund: read while the gateway
        is refunding, it is cancelled with no refund and no reason; after, refunded and late"""
        self._direct_checkout()
        self._expire_the_offer("q1", seconds=60)
        deadline = self._row("q1")["held_until"]
        payment_id = self.gateway.pay_last_checkout(created=deadline + timedelta(seconds=30))
        while_refunding = []

        def refund_and_read(**refund):
            while_refunding.append(self._what_the_return_reads())
            return self.gateway.refund_payment(**refund)

        with patch.object(MercadoPagoClient, "refund_payment", side_effect=refund_and_read):
            notified = notify_payment(
                self.client, company_id=self.company_id, payment_id=payment_id
            )

        self.assertEqual(notified.status_code, 200, notified.text)
        self.assertEqual(while_refunding, [("cancelled", None, None)])
        self.assertEqual(self._what_the_return_reads(), ("cancelled", "refunded", "late_payment"))

    def test_the_click_400_seconds_past_the_deadline_with_a_live_pix_is_under_review(self):
        """Past the grace, a Pix created inside the deadline is still pending at the gateway:
        the click is answered 'under review' and the seat stays as it is"""
        reference = self._direct_checkout()
        self._expire_the_offer("q1", seconds=400)
        deadline = self._row("q1")["held_until"]
        self.gateway.put_payment(reference, "pending", deadline - timedelta(seconds=10))

        clicked = self._click_pay()

        self.assertEqual(clicked.status_code, 409, clicked.text)
        self.assertEqual(clicked.json()["resultData"]["reason"], "payment_under_review")
        self.assertEqual(self._status("q1"), "awaiting_payment")
        self.assertEqual(self._row("q1")["held_until"], deadline)

    def test_the_click_400_seconds_past_the_deadline_with_nothing_alive_cancels(self):
        """The same click when the gateway knows no payment of the checkout"""
        self._direct_checkout()
        self._expire_the_offer("q1", seconds=400)

        clicked = self._click_pay()

        self.assertEqual(clicked.status_code, 409, clicked.text)
        self.assertNotEqual(clicked.json()["resultData"].get("reason"), "payment_under_review")
        self.assertEqual(self._status("q1"), "cancelled")

    def test_the_click_on_pay_of_a_row_with_no_deadline_is_a_409_and_not_a_500(self):
        """An old or manual row: a checkout reference and no `held_until`"""
        self._direct_checkout()
        _execute(
            "UPDATE registration SET held_until = NULL WHERE tournament_id = %(t)s",
            {"t": self.tournament_id},
        )

        clicked = self._click_pay()

        self.assertEqual(clicked.status_code, 409, clicked.text)
        self.assertEqual(self._status("q1"), "cancelled")

    def test_the_webhook_of_a_payment_with_no_date_for_a_row_with_no_deadline_refunds_it(self):
        """The same row reached by the notification: 200, the money goes back, no 500"""
        self._mock_mail("send_payment_refunded_email")
        self._direct_checkout()
        _execute(
            "UPDATE registration SET held_until = NULL WHERE tournament_id = %(t)s",
            {"t": self.tournament_id},
        )
        payment_id = self.gateway.pay_last_checkout()
        self.gateway.overrides[payment_id] = {"date_created": None}

        notified = notify_payment(self.client, company_id=self.company_id, payment_id=payment_id)

        self.assertEqual(notified.status_code, 200, notified.text)
        self.assertEqual(self._status("q1"), "cancelled")
        self.assertEqual([r["payment_id"] for r in self.gateway.refunds], [payment_id])

    def test_a_refund_the_gateway_refuses_is_stored_as_failed_and_not_announced(self):
        """The webhook path: a failure with nothing refunded before it still writes `failed`"""
        mail = self._mock_mail("send_payment_refunded_email")
        self.gateway.refund_error = requests.ConnectionError("down")
        payment_id = self._late_payment_of_a_cancelled_seat()

        notified = notify_payment(self.client, company_id=self.company_id, payment_id=payment_id)

        self.assertEqual(notified.status_code, 200, notified.text)
        self.assertEqual(self._refund_status("q1"), "failed")
        self.assertEqual(self._refund_notices(), [])
        mail.assert_not_called()

    def _paid_tournament_rows(self, rows: dict, *, entry_fee: int = 1000) -> int:
        """A tournament and these registrations in it, straight through SQL.

        Args:
            rows (dict): player name -> columns of the registration (status, registered_at,
                payment_reference, payment_id, refund_status)
            entry_fee (int): the fee the tournament is left with
        Returns:
            int: the tournament id
        """
        tournament_id = self._another_tournament()
        _execute(
            "UPDATE tournament SET entry_fee = %(fee)s WHERE id = %(t)s",
            {"fee": entry_fee, "t": tournament_id},
        )
        for name, columns in rows.items():
            _execute(
                """
                INSERT INTO registration
                    (player_id, tournament_id, status, registered_at, payment_reference,
                     payment_id, refund_status)
                VALUES
                    (%(player)s, %(tournament)s, %(status)s, %(registered_at)s,
                     %(payment_reference)s, %(payment_id)s, %(refund_status)s)
                """,
                {
                    "player": self.people[name]["player_id"],
                    "tournament": tournament_id,
                    "payment_reference": None,
                    "payment_id": None,
                    "refund_status": None,
                    **columns,
                    # The reference is unique in the table.
                    **{
                        key: f"{columns[key]}-{tournament_id}-{name}"
                        for key in ("payment_reference", "payment_id")
                        if key in columns
                    },
                },
            )

        return tournament_id

    def _listed(self, which: PaymentCheckList, since: datetime, tournament_id: int, limit=500):
        """Who of this tournament one list of the reconciliation reads, newest first."""
        listed, left_out = RegistrationsRepository().list_payment_checks(
            which=which, since=since, limit=limit
        )
        by_id = {
            row["id"]: name
            for name, person in self.people.items()
            for row in _execute(
                "SELECT id FROM registration WHERE tournament_id = %(t)s AND player_id = %(p)s",
                {"t": tournament_id, "p": person["player_id"]},
            )
        }

        return (
            [by_id[c.registration_id] for c in listed if c.registration_id in by_id],
            len(left_out),
        )

    def test_the_list_of_cancelled_checkouts_reads_the_last_7_days_and_only_the_unpaid(self):
        """(a) Six days old is read, eight is not; a seat given back after paying, one with no
        checkout, one already refunded, and a seat that is not cancelled are expected states"""
        moment = datetime_utils.now()
        reference = {"payment_reference": "bp64e8-ref"}
        tournament_id = self._paid_tournament_rows(
            {
                "s1": {
                    "status": "cancelled",
                    "registered_at": moment - timedelta(days=6),
                    **reference,
                },
                "s2": {
                    "status": "cancelled",
                    "registered_at": moment - timedelta(days=8),
                    **reference,
                },
                "s3": {
                    "status": "cancelled",
                    "registered_at": moment - timedelta(days=1),
                    "payment_id": "1",
                    **reference,
                },
                "s4": {"status": "cancelled", "registered_at": moment - timedelta(days=1)},
                "s5": {
                    "status": "cancelled",
                    "registered_at": moment - timedelta(days=1),
                    "refund_status": "refunded",
                    **reference,
                },
                "s6": {"status": "held", "registered_at": moment - timedelta(days=1), **reference},
            }
        )

        listed, _ = self._listed(
            PaymentCheckList.CANCELLED, moment - timedelta(days=7), tournament_id
        )
        wider, _ = self._listed(
            PaymentCheckList.CANCELLED, moment - timedelta(days=9), tournament_id
        )

        self.assertEqual(listed, ["s1"])
        self.assertEqual(sorted(wider), ["s1", "s2"])

    def test_the_list_of_failed_refunds_reads_the_last_60_days_and_only_the_failed(self):
        """(b) A refund that failed 30 days ago is read, one 61 days old is not; a refunded one
        and a clean seat are not failures"""
        moment = datetime_utils.now()
        failed = {"status": "cancelled", "refund_status": "failed"}
        tournament_id = self._paid_tournament_rows(
            {
                "s1": {"registered_at": moment - timedelta(days=30), "payment_id": "1", **failed},
                "s2": {"registered_at": moment - timedelta(days=61), "payment_id": "2", **failed},
                "s3": {
                    "status": "cancelled",
                    "registered_at": moment - timedelta(days=1),
                    "payment_id": "3",
                    "refund_status": "refunded",
                },
                "s4": {
                    "status": "confirmed",
                    "registered_at": moment - timedelta(days=1),
                    "payment_id": "4",
                },
            }
        )

        listed, _ = self._listed(
            PaymentCheckList.FAILED_REFUND, moment - timedelta(days=60), tournament_id
        )

        self.assertEqual(listed, ["s1"])

    def test_the_list_of_seats_reads_the_paid_seats_from_the_cut_and_not_the_refunded(self):
        """(c) From the moment of the cut on (the cut itself included), and only a seat that
        holds a place: confirmed, checked in and waiting for the decklist. A refunded seat, a
        seat still waiting for payment and the queue are not listed"""
        cut = datetime_utils.now() - timedelta(days=10)
        tournament_id = self._paid_tournament_rows(
            {
                "s1": {"status": "confirmed", "registered_at": cut - timedelta(minutes=1)},
                "s2": {"status": "confirmed", "registered_at": cut},
                "s3": {"status": "checked_in", "registered_at": cut + timedelta(minutes=1)},
                "s4": {"status": "requires_decklist", "registered_at": cut + timedelta(minutes=2)},
                "s5": {
                    "status": "confirmed",
                    "registered_at": cut + timedelta(minutes=3),
                    "payment_id": "5",
                    "refund_status": "refunded",
                },
                "s6": {"status": "awaiting_payment", "registered_at": cut + timedelta(minutes=4)},
                "s7": {"status": "waitlisted", "registered_at": cut + timedelta(minutes=5)},
                "s8": {"status": "held", "registered_at": cut + timedelta(minutes=6)},
                "q1": {"status": "cancelled", "registered_at": cut + timedelta(minutes=7)},
            }
        )

        listed, _ = self._listed(PaymentCheckList.SEAT, cut, tournament_id)

        self.assertEqual(listed, ["s4", "s3", "s2"])

    def test_a_free_tournament_is_in_none_of_the_lists(self):
        """Nothing was paid, so there is nothing to compare"""
        moment = datetime_utils.now() - timedelta(hours=1)
        tournament_id = self._paid_tournament_rows(
            {
                "s1": {"status": "cancelled", "registered_at": moment, "payment_reference": "r"},
                "s2": {
                    "status": "cancelled",
                    "registered_at": moment,
                    "payment_id": "2",
                    "refund_status": "failed",
                },
                "s3": {"status": "confirmed", "registered_at": moment},
            },
            entry_fee=0,
        )
        since = moment - timedelta(days=1)

        for which in PaymentCheckList:
            with self.subTest(which=which):
                self.assertEqual(self._listed(which, since, tournament_id)[0], [])

    def test_each_list_is_cut_at_its_limit_newest_first_and_says_how_many_it_left_out(self):
        """Three of each kind with the limit at two: the two newest, and one left out"""
        first = datetime(2099, 1, 1)
        reference = {"status": "cancelled", "payment_reference": "bp64e8-ref"}
        failed = {"status": "cancelled", "payment_id": "9", "refund_status": "failed"}
        tournament_id = self._paid_tournament_rows(
            {
                "s1": {"registered_at": first + timedelta(minutes=1), **reference},
                "s2": {"registered_at": first + timedelta(minutes=2), **reference},
                "s3": {"registered_at": first + timedelta(minutes=3), **reference},
                "s4": {"registered_at": first + timedelta(minutes=4), **failed},
                "s5": {"registered_at": first + timedelta(minutes=5), **failed},
                "s6": {"registered_at": first + timedelta(minutes=6), **failed},
                "s7": {"status": "confirmed", "registered_at": first + timedelta(minutes=7)},
                "s8": {"status": "confirmed", "registered_at": first + timedelta(minutes=8)},
                "q1": {"status": "confirmed", "registered_at": first + timedelta(minutes=9)},
            }
        )
        expected = {
            PaymentCheckList.CANCELLED: ["s3", "s2"],
            PaymentCheckList.FAILED_REFUND: ["s6", "s5"],
            PaymentCheckList.SEAT: ["q1", "s8"],
        }

        for which, names in expected.items():
            with self.subTest(which=which):
                listed, left_out = self._listed(which, first, tournament_id, limit=2)

                self.assertEqual((listed, left_out), (names, 1))

    def test_the_reconciliation_reads_no_seat_from_before_the_checkout_went_live(self):
        """The cut of the seats: a confirmed seat with no payment made before it is not a
        finding, the same seat made after it is"""
        cut = datetime_utils.now() - timedelta(days=1)
        tournament_id = self._paid_tournament_rows(
            {
                "s1": {"status": "confirmed", "registered_at": cut - timedelta(hours=1)},
                "s2": {"status": "confirmed", "registered_at": cut + timedelta(hours=1)},
            }
        )
        patcher = patch.object(reconcile_payments.logging, "basicConfig")
        patcher.start()
        self.addCleanup(patcher.stop)

        with patch(
            "application.services.payment_reconciliation_service.CHECKOUT_LIVE_SINCE", cut
        ), self.assertLogs("application.services.payment_reconciliation_service", "ERROR") as logs:
            PaymentReconciliationService().reconcile()

        ours = [line for line in logs.output if f"tournament={tournament_id} " in line]
        self.assertEqual(len(ours), 1, ours)
        self.assertIn("type=confirmed_without_payment", ours[0])

    # -- the Pix lives at least 30 minutes ---------------------------------------

    def test_the_pix_of_a_seat_held_for_less_than_30_minutes_lives_30_and_holds_the_seat(self):
        """Offer of 20, of 5 minutes and of 10 hours: the preference expires 30, 30 and 600
        minutes from now. A Pix made inside the deadline, pending after it, keeps the seat from
        the next of the queue; when it is cancelled at the gateway the job lets it go"""
        self._full_queue(queued=("q1", "q2"))
        self.assertEqual(self._cancel_own("s1").status_code, 204)
        url = f"/tournaments/{self.tournament_id}/registrations/me/checkout"

        for label, left, lives in (
            ("20 minutes", timedelta(minutes=20), timedelta(minutes=30)),
            ("5 minutes", timedelta(minutes=5), timedelta(minutes=30)),
            ("10 hours", timedelta(hours=10), timedelta(hours=10)),
        ):
            with self.subTest(held_until=label):
                _execute(
                    "UPDATE registration SET held_until = %(until)s "
                    "WHERE tournament_id = %(t)s AND player_id = %(p)s",
                    {
                        "until": datetime_utils.now() + left,
                        "t": self.tournament_id,
                        "p": self.people["q1"]["player_id"],
                    },
                )

                opened = self.client.post(url, headers=self.people["q1"]["headers"])

                self.assertEqual(opened.status_code, 200, opened.text)
                expires = self.gateway.preferences[-1]["expires_at"]
                self.assertIsNotNone(expires.utcoffset())
                self.assertAlmostEqual(
                    (expires.replace(tzinfo=None) - datetime_utils.now()).total_seconds(),
                    lives.total_seconds(),
                    delta=60,
                )

        reference = self.gateway.preferences[-1]["external_reference"]
        self._expire_the_offer("q1")
        [row] = _execute(
            "SELECT held_until FROM registration WHERE tournament_id = %(t)s AND player_id = %(p)s",
            {"t": self.tournament_id, "p": self.people["q1"]["player_id"]},
        )
        self.gateway.put_payment(reference, "pending", row["held_until"] - timedelta(seconds=10))

        self.assertEqual(self._job(), 0)

        self.assertEqual(self._status("q1"), "held")
        self.assertEqual(self._status("q2"), "waitlisted")
        self.gateway.searchable[reference][0]["status"] = "cancelled"

        self.assertEqual(self._job(), 0)

        self.assertEqual(self._status("q1"), "cancelled")
        self.assertEqual(self._status("q2"), "held")

    # -- one connection per request -------------------------------------------

    @staticmethod
    def _connections() -> int:
        """How many connections the server holds for the database, this query apart."""
        [row] = _execute(
            "SELECT COUNT(*) AS n FROM pg_stat_activity "
            "WHERE datname = current_database() AND pid <> pg_backend_pid()"
        )

        return row["n"]

    def test_a_request_uses_one_connection_and_gives_it_back_even_on_a_refusal(self):
        """Register, read, cancel and the refusals of both: one connection each, and the
        number of connections of the server is the same after every one of them"""
        self._full_queue(queued=("q1",))
        url = f"/tournaments/{self.tournament_id}/registrations"
        before = self._connections()
        opened = []
        real_connect = DbUtils.open

        def counting_open():
            opened.append(1)
            return real_connect()

        with patch.object(DbUtils, "open", side_effect=counting_open):
            for label, call in (
                ("read", lambda: self.client.get(
                    url + "/me", headers=self.people["q1"]["headers"])),
                ("cancel", lambda: self._cancel_own("s1")),
                ("cancel again", lambda: self._cancel_own("s1")),
                ("register without a seat", lambda: self.client.post(
                    url, headers=self.people["q2"]["headers"])),
                ("register", lambda: self.client.post(
                    url, headers=self.people["q2"]["headers"], json={"acceptWaitlistRules": True})),
                ("unknown tournament", lambda: self.client.get(
                    "/tournaments/0/registrations/me", headers=self.people["q2"]["headers"])),
            ):
                with self.subTest(request=label):
                    opened.clear()
                    call()

                    self.assertEqual(len(opened), 1)
                    self.assertEqual(self._connections(), before)

    def test_six_cancellations_at_the_same_time_do_not_exhaust_the_database(self):
        """Six players give their seats back together: six connections, not a hundred and
        twenty, so no 'too many clients'; the three queued are offered, and when it is over the
        server holds the connections it held before"""
        self._full_queue()
        before = self._connections()
        barrier = threading.Barrier(6)
        failures = []
        peak = {"n": 0}
        stop = threading.Event()

        def watch():
            while not stop.is_set():
                peak["n"] = max(peak["n"], self._connections())

        watcher = threading.Thread(target=watch)
        watcher.start()
        workers = [
            threading.Thread(
                target=_the_cancellation,
                args=(barrier, failures, self.tournament_id, self.people[f"s{n}"]["headers"]),
            )
            for n in range(1, 7)
        ]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=120)
        stop.set()
        watcher.join(timeout=30)

        self.assertEqual(failures, [])
        self.assertEqual(
            [self._status(name) for name in ("q1", "q2", "q3")], ["held", "held", "held"]
        )
        self.assertLess(peak["n"], before + 20)
        self.assertEqual(self._connections(), before)

    # -- 5: concurrency ------------------------------------------------------

    def test_a_pass_waits_for_the_lock_of_the_tournament_and_counts_after_the_other_wrote(self):
        """The contract of the lock, deterministic: a cancellation holds the tournament row,
        a pass started meanwhile offers nothing until it commits, and then counts both seats"""
        self._full_queue()
        self._free_a_seat_silently("s1")
        holder = RegistrationsRepository()
        holder.lock_tournament(tournament_id=self.tournament_id)
        failures = []

        def the_pass():
            try:
                _worker_service().advance_waitlists()
            except Exception as exc:  # pylint: disable=broad-exception-caught
                failures.append(exc)

        worker = threading.Thread(target=the_pass)
        worker.start()
        worker.join(timeout=3)

        try:
            # Still waiting for the lock: not a single offer yet, though a seat is free.
            self.assertTrue(worker.is_alive())
            self.assertEqual(self._status("q1"), "waitlisted")
            # The cancellation in flight writes its seat and commits, which frees the lock.
            holder.update_status(
                registration_id=self._row_id("s2"), status=RegistrationStatus.CANCELLED
            )
        finally:
            holder.release()
            worker.join(timeout=60)

        self.assertEqual(failures, [])
        self.assertFalse(worker.is_alive())
        # Both seats are counted, so exactly two are offered.
        self.assertEqual(
            [self._status(name) for name in ("q1", "q2", "q3")], ["held", "held", "waitlisted"]
        )

    def test_the_job_and_a_cancellation_at_the_same_time_never_offer_more_seats_than_exist(self):
        """Many passes and a cancellation racing for the same free seats: the offers are
        exactly the seats freed, never one more (the lock of the tournament row)"""
        self._full_queue()

        for attempt in range(4):
            with self.subTest(attempt=attempt):
                # Put the world back: s1 and s2 seated, the three queued, nobody notified.
                _execute(
                    """
                    UPDATE registration r
                    SET status = CASE
                            WHEN p.email LIKE 'bp64b-s%%' THEN 'confirmed'
                            ELSE 'waitlisted'
                        END,
                        held_until = NULL
                    FROM player p
                    WHERE p.id = r.player_id AND r.tournament_id = %(t)s
                    """,
                    {"t": self.tournament_id},
                )
                self._free_a_seat_silently("s1")
                barrier = threading.Barrier(5)
                failures = []
                shared = (barrier, failures, self.tournament_id)
                workers = [
                    threading.Thread(target=_one_pass, args=shared),
                    threading.Thread(target=_one_pass, args=shared),
                    threading.Thread(target=_one_pass, args=shared),
                    threading.Thread(target=_the_job, args=shared),
                    threading.Thread(
                        target=_the_cancellation, args=(*shared, self.people["s2"]["headers"])
                    ),
                ]
                for worker in workers:
                    worker.start()
                for worker in workers:
                    worker.join(timeout=120)

                self.assertEqual(failures, [])
                # Two seats were freed (s1 and s2), so exactly two are offered, the first two.
                self.assertEqual(
                    [self._status(name) for name in ("q1", "q2", "q3")],
                    ["held", "held", "waitlisted"],
                )
                [taken] = _execute(
                    """
                    SELECT COUNT(*) AS total FROM registration
                    WHERE tournament_id = %(t)s
                      AND (status = 'confirmed'
                           OR (status = 'held' AND held_until > LOCALTIMESTAMP))
                    """,
                    {"t": self.tournament_id},
                )
                self.assertEqual(taken["total"], MAX_PLAYERS)
                gc.collect()


def _one_pass(barrier, failures, tournament_id) -> None:
    """A pass over the free seats of a tournament, started together with the others."""
    service = _worker_service()

    try:
        barrier.wait(timeout=30)
        service._offer_free_seats(  # pylint: disable=protected-access
            tournament_id=tournament_id, tasks=None, ask_gateway=True
        )
    except Exception as exc:  # pylint: disable=broad-exception-caught
        failures.append(exc)


def _the_job(barrier, failures, _) -> None:
    """The command of the job, started together with the others."""
    try:
        barrier.wait(timeout=30)
        advance_waitlists.main([])
    except Exception as exc:  # pylint: disable=broad-exception-caught
        failures.append(exc)


def _the_cancellation(barrier, failures, tournament_id, headers) -> None:
    """A player giving the seat back, started together with the others."""
    try:
        barrier.wait(timeout=30)
        cancelled = TestClient(app).delete(
            f"/tournaments/{tournament_id}/registrations/me", headers=headers
        )
        assert cancelled.status_code == 204, cancelled.text
    except Exception as exc:  # pylint: disable=broad-exception-caught
        failures.append(exc)


def _the_notification(barrier, failures, answers, company_id, payment_id) -> None:
    """The notification of a payment, delivered together with another one."""
    try:
        barrier.wait(timeout=30)
        sent = notify_payment(TestClient(app), company_id=company_id, payment_id=payment_id)
        answers.append(sent.status_code)
    except Exception as exc:  # pylint: disable=broad-exception-caught
        failures.append(exc)


def _tomorrow() -> datetime:
    """Midnight that starts tomorrow, on the clock of the platform."""
    today = datetime_utils.now().replace(hour=0, minute=0, second=0, microsecond=0)

    return today + timedelta(days=1)


def _worker_service() -> RegistrationsService:
    """A service for a worker thread: connections of its own, only the services it uses."""
    return RegistrationsService(
        repo=RegistrationsRepository(),
        tournaments_service=_light_tournaments(),
        notifications_service=NotificationsService(),
        players_repo=MagicMock(),
        organizers_service=MagicMock(),
        payment_accounts_service=MagicMock(),
        mercado_pago_client=MagicMock(),
        card_images_service=MagicMock(),
        decklist_format_service=MagicMock(),
    )


def _light_tournaments():
    """A TournamentsService for a worker thread, without the services it never uses."""
    return TournamentsService(
        repo=TournamentsRepository(),
        companies_service=MagicMock(),
        subscriptions_service=MagicMock(),
        registrations_repo=MagicMock(),
        payment_accounts_service=MagicMock(),
    )
