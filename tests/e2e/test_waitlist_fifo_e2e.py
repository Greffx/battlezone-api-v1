"""
@module e2e.test_waitlist_fifo_e2e

End-to-end of the waitlist (BP-64): the seat that opens is offered to the first of
the queue only, for twenty minutes; the player accepts, pays or declines, and the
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
from datetime import timedelta
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from application.domain.enums.notification_type import NotificationType
from application.domain.enums.registration_status import RegistrationStatus
from application.services.notifications_service import NotificationsService
from application.services.registrations_service import RegistrationsService
from application.services.tournaments_service import TournamentsService
from infrastructure.clients.resend_client import ResendClient
from infrastructure.repositories.registrations_repository import RegistrationsRepository
from infrastructure.repositories.tournaments_repository import TournamentsRepository
from jobs import advance_waitlists
from main import app
from tests.e2e.e2e_support import (
    E2ETestCase,
    auth_header,
    database_available,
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

    def _mock_mail(self, name: str) -> MagicMock:
        """Replace one email of the provider by a mock, for the whole test."""
        patcher = patch.object(ResendClient, name, return_value=f"e2e-{name}")
        mocked = patcher.start()
        self.addCleanup(patcher.stop)

        return mocked

    def _full_queue(self, *, queued=("q1", "q2", "q3"), **overrides) -> int:
        """A tournament of eight seats, all taken, with these players queued through the API."""
        self.tournament_id = self.open_tournament(maxPlayers=MAX_PLAYERS, **overrides)

        for name in (f"s{n}" for n in range(1, MAX_PLAYERS + 1)):
            _execute(
                """
                INSERT INTO registration (player_id, tournament_id, status, registered_at)
                VALUES (%(player)s, %(tournament)s, 'confirmed', LOCALTIMESTAMP)
                """,
                {"player": self.people[name]["player_id"], "tournament": self.tournament_id},
            )

        for position, name in enumerate(queued, start=1):
            joined = self.client.post(
                f"/tournaments/{self.tournament_id}/registrations",
                headers=self.people[name]["headers"],
            )
            self.assertEqual(joined.status_code, 201, joined.text)
            self.assertEqual(joined.json()["status"], "waitlisted")
            self.assertEqual(joined.json()["waitlistPosition"], position)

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

    def _bell(self, name: str) -> list[dict]:
        """The notifications of a player about this tournament, oldest first."""
        return _execute(
            """
            SELECT type, title, body, link
            FROM notification
            WHERE user_id = %(user)s AND link = %(link)s
            ORDER BY id
            """,
            {
                "user": self.people[name]["user_id"],
                "link": f"/campeonatos/{self.tournament_id}",
            },
        )

    def _free_a_seat_silently(self, name: str = "s1") -> None:
        """Cancel a seat straight in the table, as if nobody had been told."""
        _execute(
            "UPDATE registration SET status = 'cancelled' "
            "WHERE tournament_id = %(tournament)s AND player_id = %(player)s",
            {"tournament": self.tournament_id, "player": self.people[name]["player_id"]},
        )

    def _expire_the_offer(self, name: str) -> None:
        """Move the deadline of an offer to the past."""
        _execute(
            "UPDATE registration SET held_until = LOCALTIMESTAMP - INTERVAL '1 minute' "
            "WHERE tournament_id = %(tournament)s AND player_id = %(player)s",
            {"tournament": self.tournament_id, "player": self.people[name]["player_id"]},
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
        """Three queued, one seat opens: the first is held 20 minutes and told, the rest wait"""
        self._full_queue()

        cancelled = self._cancel_own("s1")

        self.assertEqual(cancelled.status_code, 204)
        first = self._row("q1")
        self.assertEqual(first["status"], "held")
        left = first["held_until"] - datetime_utils.now()
        self.assertTrue(timedelta(minutes=19) < left <= timedelta(minutes=20), left)
        self.assertEqual((self._status("q2"), self._status("q3")), ("waitlisted", "waitlisted"))
        # Bell: only the first, with the new text and the page of the tournament.
        [notice] = self._bell("q1")
        self.assertEqual(notice["type"], NotificationType.WAITLIST_SEAT_OPEN.value)
        self.assertIn("é sua por 20 minutos", notice["body"])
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
                    "Esta vaga não está mais reservada para você: o prazo de 20 minutos "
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
            tournament_id=tournament_id, tasks=None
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
