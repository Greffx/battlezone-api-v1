"""
@module e2e.test_payment_decklist_e2e

End-to-end of the two states between signing up and having a seat: paying
for it, and owing the decklist after paying. Real app, real database; the
only fake is the Mercado Pago gateway, behind the checkout and the webhook.
Skips when there is no Postgres.

The deadlines are moved straight in the table, because the point is that a
deadline passing frees the seat with nobody acting: the listing and the count
the sign-up makes both read the clock, and nothing rewrites the row.
"""

import unittest
from datetime import timedelta
from typing import Optional
from unittest.mock import patch

from application.domain.models.payment_check import PaymentCheckList
from application.services.payment_reconciliation_service import PaymentReconciliationService
from application.services.registrations_service import RegistrationsService
from infrastructure.clients.resend_client import ResendClient
from infrastructure.repositories.registrations_repository import RegistrationsRepository
from tests.e2e.e2e_support import (
    E2ETestCase,
    database_available,
    notify_payment,
    purge_tournament,
    put_under_way,
    reschedule,
    seed_active_registrations,
)
from utils import datetime_utils
from utils.sql_db_utils import DbUtils

HAS_DATABASE = database_available()

ENTRY_FEE = 1000


def _run(sql: str, params: dict, *, fetch: bool = False) -> Optional[list[dict]]:
    """Run one statement on its own connection, committing it.

    Args:
        sql (str): statement
        params (dict): named parameters
        fetch (bool): whether to return the rows
    Returns:
        Optional[list[dict]]: rows, when asked for
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(sql, params)
            rows = cur.fetchall() if fetch else None
            connection.commit()

            return rows
    finally:
        connection.close()


def _expire_deadline(registration_id: int) -> None:
    """Put the payment deadline of a registration one minute in the past.

    Args:
        registration_id (int): registration to expire
    """
    _run(
        "UPDATE registration SET held_until = %(at)s WHERE id = %(id)s",
        {"id": registration_id, "at": datetime_utils.now() - timedelta(minutes=1)},
    )


def _stored_status(registration_id: int) -> str:
    """The status column of a registration, read straight from the table.

    Args:
        registration_id (int): registration to read
    Returns:
        str: stored status
    """
    return _run(
        "SELECT status FROM registration WHERE id = %(id)s",
        {"id": registration_id},
        fetch=True,
    )[0]["status"]


def _payment_columns(registration_id: int) -> tuple:
    """The payment id and the refund status of a registration, from the table.

    Args:
        registration_id (int): registration to read
    Returns:
        tuple: payment_id and refund_status
    """
    row = _run(
        "SELECT payment_id, refund_status FROM registration WHERE id = %(id)s",
        {"id": registration_id},
        fetch=True,
    )[0]

    return row["payment_id"], row["refund_status"]


def _refunds(tournament_id: int) -> list[dict]:
    """The decklist refunds a tournament wrote.

    Args:
        tournament_id (int): tournament
    Returns:
        list[dict]: company, player and amount of each refund
    """
    return _run(
        """
        SELECT company_id, player_id, amount_cents
        FROM store_credit_entry
        WHERE tournament_id = %(id)s
          AND reason = 'decklist_refund'
        """,
        {"id": tournament_id},
        fetch=True,
    )


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestPaymentE2E(E2ETestCase):
    """Signing up for a paid tournament, then paying for the seat"""

    def _sign_up(self) -> dict:
        """Sign the seeded player up through the route the screen uses."""
        created = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations", headers=self.player
        )
        self.assertEqual(created.status_code, 201, created.text)

        return created.json()

    def _pay(self):
        """Open the checkout and pay it through the webhook of the fake gateway."""
        return self.pay()

    def _occupied(self) -> tuple[int, int]:
        """Seats taken according to the listing and to the sign-up count."""
        listed = self.client.get(f"/tournaments/{self.tournament_id}").json()
        counted = RegistrationsRepository().count_occupied_seats(
            tournament_id=self.tournament_id, now=datetime_utils.now()
        )

        return listed["occupiedSeats"], counted

    def test_paying_in_time_confirms_the_seat(self):
        """No decklist asked: paid is confirmed"""
        self.tournament_id = self.open_tournament(entryFee=ENTRY_FEE)
        created = self._sign_up()
        self.assertEqual(created["status"], "awaiting_payment")

        paid = self._pay()

        self.assertEqual(paid.status_code, 200, paid.text)
        self.assertEqual(paid.json()["status"], "confirmed")
        self.assertIsNone(paid.json()["heldUntil"])

    def test_paying_in_time_owes_the_decklist_when_the_tournament_asks(self):
        """A tournament that asks for the list keeps the player owing it"""
        self.tournament_id = self.open_tournament(
            entryFee=ENTRY_FEE, requiresDecklist=True
        )
        self._sign_up()

        paid = self._pay()

        self.assertEqual(paid.status_code, 200, paid.text)
        self.assertEqual(paid.json()["status"], "requires_decklist")

    def test_paying_late_cancels_the_registration(self):
        """409, and the row is cancelled, so the player can sign up again"""
        self.tournament_id = self.open_tournament(entryFee=ENTRY_FEE)
        created = self._sign_up()
        _expire_deadline(created["id"])

        late = self._pay()

        self.assertEqual(late.status_code, 409, late.text)
        self.assertIn("payment deadline", late.text)
        self.assertEqual(_stored_status(created["id"]), "cancelled")

        again = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations", headers=self.player
        )
        self.assertEqual(again.status_code, 201, again.text)
        self.assertEqual(again.json()["status"], "awaiting_payment")

    def test_signing_up_again_after_the_deadline_revives_the_row(self):
        """A payment that ran out of time does not lock the player out"""
        self.tournament_id = self.open_tournament(entryFee=ENTRY_FEE)
        created = self._sign_up()
        _expire_deadline(created["id"])

        again = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations", headers=self.player
        )

        self.assertEqual(again.status_code, 201, again.text)
        self.assertEqual(again.json()["id"], created["id"])
        self.assertEqual(again.json()["status"], "awaiting_payment")

    def test_paying_after_the_start_is_refused_and_cancels(self):
        """The refund already ran at the start, so the seat is not sold after it"""
        self.tournament_id = self.open_tournament(
            entryFee=ENTRY_FEE, requiresDecklist=True
        )
        created = self._sign_up()
        seed_active_registrations(self.tournament_id, 1)
        self.move_to_the_day()
        started = put_under_way(self.client, self.organizer, self.tournament_id)
        self.assertEqual(started.status_code, 200, started.text)

        late = self._pay()

        self.assertEqual(late.status_code, 409, late.text)
        self.assertIn("already started", late.text)
        self.assertEqual(_stored_status(created["id"]), "cancelled")
        self.assertEqual(_refunds(self.tournament_id), [])

    def test_a_payment_due_takes_a_seat_until_its_deadline(self):
        """Both counts see the seat, and both let it go when time runs out"""
        self.tournament_id = self.open_tournament(entryFee=ENTRY_FEE)
        created = self._sign_up()

        self.assertEqual(self._occupied(), (1, 1))

        _expire_deadline(created["id"])

        self.assertEqual(self._occupied(), (0, 0))
        # Nobody touched the row: the deadline passing is the whole expiry.
        self.assertEqual(_stored_status(created["id"]), "awaiting_payment")

    def test_a_decklist_owed_takes_a_seat_until_ten_minutes_before(self):
        """The seat of a list still owed is let go ten minutes before the start"""
        self.tournament_id = self.open_tournament(
            entryFee=ENTRY_FEE, requiresDecklist=True
        )
        self._sign_up()
        paid = self._pay()
        self.assertEqual(paid.status_code, 200, paid.text)
        self.assertEqual(paid.json()["status"], "requires_decklist")

        reschedule(
            self.tournament_id,
            starts_in=timedelta(minutes=11),
            ends_in=timedelta(hours=6),
            closes_in=timedelta(minutes=5),
        )
        self.assertEqual(self._occupied(), (1, 1))

        reschedule(
            self.tournament_id,
            starts_in=timedelta(minutes=9),
            ends_in=timedelta(hours=6),
            closes_in=timedelta(minutes=5),
        )
        self.assertEqual(self._occupied(), (0, 0))

    def test_paying_charges_the_store_with_the_platform_fee(self):
        """The checkout charges entry fee plus 7%, the 7% as the marketplace fee"""
        self.tournament_id = self.open_tournament(entryFee=ENTRY_FEE)
        self._sign_up()

        checkout = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations/me/checkout",
            headers=self.player,
        )

        self.assertEqual(checkout.status_code, 200, checkout.text)
        self.assertTrue(checkout.json()["checkoutUrl"])
        preference = self.gateway.preferences[-1]
        self.assertEqual(preference["unit_price"], 10.7)
        self.assertEqual(preference["marketplace_fee"], 0.7)

    def test_a_payment_after_the_deadline_is_refunded(self):
        """Paid in the checkout but notified late: the seat goes and the money comes back"""
        self.tournament_id = self.open_tournament(entryFee=ENTRY_FEE)
        created = self._sign_up()
        checkout = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations/me/checkout",
            headers=self.player,
        )
        self.assertEqual(checkout.status_code, 200, checkout.text)
        _expire_deadline(created["id"])
        payment_id = self.gateway.pay_last_checkout()

        notified = notify_payment(self.client, company_id=self.company_id, payment_id=payment_id)

        self.assertEqual(notified.status_code, 200, notified.text)
        self.assertEqual(_stored_status(created["id"]), "cancelled")
        self.assertEqual(_payment_columns(created["id"]), (payment_id, "refunded"))
        self.assertEqual(len(self.gateway.refunds), 1)

    def test_the_same_notification_twice_pays_once(self):
        """A resent notification changes nothing and refunds nothing"""
        self.tournament_id = self.open_tournament(entryFee=ENTRY_FEE)
        created = self._sign_up()
        self.assertEqual(self._pay().status_code, 200)
        payment_id = _payment_columns(created["id"])[0]

        again = notify_payment(self.client, company_id=self.company_id, payment_id=payment_id)

        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(_stored_status(created["id"]), "confirmed")
        self.assertEqual(self.gateway.refunds, [])

    def test_cancelling_the_tournament_refunds_the_paid_seat(self):
        """A cancelled tournament gives the whole payment back"""
        self.tournament_id = self.open_tournament(entryFee=ENTRY_FEE)
        created = self._sign_up()
        self.assertEqual(self._pay().status_code, 200)

        cancelled = self.client.delete(
            f"/organizers/me/tournaments/{self.tournament_id}", headers=self.organizer
        )

        self.assertEqual(cancelled.status_code, 204, cancelled.text)
        self.assertEqual(_payment_columns(created["id"])[1], "refunded")
        self.assertEqual(len(self.gateway.refunds), 1)

    def test_cancelling_the_tournament_does_not_refund_again_a_seat_the_player_gave_back(self):
        """BP-70: who cancelled their own paid seat was refunded on the spot, once, and the
        cancellation of the tournament finds nothing left to refund"""
        self.tournament_id = self.open_tournament(entryFee=ENTRY_FEE)
        created = self._sign_up()
        self.assertEqual(self._pay().status_code, 200)
        payment_id = _payment_columns(created["id"])[0]
        given_back = self.client.delete(
            f"/tournaments/{self.tournament_id}/registrations/me", headers=self.player
        )
        self.assertEqual(given_back.status_code, 204, given_back.text)
        self.assertEqual(len(self.gateway.refunds), 1)

        cancelled = self.client.delete(
            f"/organizers/me/tournaments/{self.tournament_id}", headers=self.organizer
        )

        self.assertEqual(cancelled.status_code, 204, cancelled.text)
        self.assertEqual(_payment_columns(created["id"]), (payment_id, "refunded"))
        self.assertEqual([r["payment_id"] for r in self.gateway.refunds], [payment_id])

    def test_a_free_tournament_confirms_at_once(self):
        """Nothing to pay and no list asked: the seat is confirmed on sign-up"""
        self.require_free_tournament_slot()
        self.tournament_id = self.open_tournament(entryFee=0)

        created = self._sign_up()

        self.assertEqual(created["status"], "confirmed")
        self.assertIsNone(created["heldUntil"])


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestDecklistRefundE2E(E2ETestCase):
    """Starting the tournament takes out whoever still owes the list"""

    def _owing_player(self) -> dict:
        """Sign the seeded player up and leave them owing the decklist."""
        created = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations", headers=self.player
        )
        self.assertEqual(created.status_code, 201, created.text)

        if created.json()["status"] == "awaiting_payment":
            paid = self.pay()
            self.assertEqual(paid.status_code, 200, paid.text)

        registration = self.client.get(
            f"/tournaments/{self.tournament_id}/registrations/me", headers=self.player
        ).json()
        self.assertEqual(registration["status"], "requires_decklist")

        return registration

    def _start(self):
        """Fill the field, move to the day and press start."""
        seed_active_registrations(self.tournament_id, 1)
        self.move_to_the_day()

        return put_under_way(self.client, self.organizer, self.tournament_id)

    def test_starting_cancels_and_refunds_whoever_owes_the_list(self):
        """The entry fee comes back as credit at the store of the tournament"""
        self.tournament_id = self.open_tournament(
            entryFee=ENTRY_FEE, requiresDecklist=True
        )
        owing = self._owing_player()

        started = self._start()

        self.assertEqual(started.status_code, 200, started.text)
        self.assertEqual(_stored_status(owing["id"]), "cancelled")
        self.assertEqual(
            _refunds(self.tournament_id),
            [
                {
                    "company_id": self.company_id,
                    "player_id": owing["playerId"],
                    "amount_cents": ENTRY_FEE,
                }
            ],
        )

    def test_starting_twice_refunds_once(self):
        """The second start is refused and pays nothing again"""
        self.tournament_id = self.open_tournament(
            entryFee=ENTRY_FEE, requiresDecklist=True
        )
        self._owing_player()
        self.assertEqual(self._start().status_code, 200)

        again = self.client.post(
            f"/organizers/me/tournaments/{self.tournament_id}/start",
            headers=self.organizer,
        )

        self.assertEqual(again.status_code, 409, again.text)
        self.assertEqual(len(_refunds(self.tournament_id)), 1)

    def test_the_conference_never_pays_back_in_money_a_list_refunded_as_credit(self):
        """The seat the start took back keeps its payment and no refund mark, which is what a
        seat given back without its refund looks like. The daily conference leaves it alone:
        nothing goes to the gateway, the row is not marked and the credit stays"""
        self.tournament_id = self.open_tournament(
            entryFee=ENTRY_FEE, requiresDecklist=True
        )
        owing = self._owing_player()
        self.assertEqual(self._start().status_code, 200)
        before = _payment_columns(owing["id"])
        self.assertIsNotNone(before[0])
        self.assertIsNone(before[1])

        with patch.object(ResendClient, "send_payment_refunded_email") as told:
            with DbUtils.shared():
                PaymentReconciliationService().reconcile()
                # Not only the list: the refund itself, called straight, refuses too.
                direct = RegistrationsService().refund_given_back_seat(
                    registration_id=owing["id"]
                )

        self.assertIsNone(direct)
        self.assertEqual(self.gateway.refunds, [])
        told.assert_not_called()
        self.assertEqual(_payment_columns(owing["id"]), before)
        self.assertEqual(_stored_status(owing["id"]), "cancelled")
        self.assertEqual(len(_refunds(self.tournament_id)), 1)

    def test_a_list_credit_spares_only_its_own_player_and_tournament(self):
        """The credit of the list leaves out of the seats given back only the seat it paid
        back: another player of the same tournament, and the same player in another
        tournament, are still refunded by the conference"""
        self.tournament_id = self.open_tournament(
            entryFee=ENTRY_FEE, requiresDecklist=True
        )
        owing = self._owing_player()
        self.assertEqual(self._start().status_code, 200)
        other = self.open_tournament(entryFee=ENTRY_FEE)
        self.addCleanup(purge_tournament, other)
        _run(
            """
            UPDATE registration
            SET status = 'cancelled', payment_id = '900000071'
            WHERE tournament_id = %(id)s AND id <> %(owing)s
            """,
            {"id": self.tournament_id, "owing": owing["id"]},
        )
        _run(
            """
            INSERT INTO registration (player_id, tournament_id, status, registered_at, payment_id)
            VALUES (%(player)s, %(id)s, 'cancelled', LOCALTIMESTAMP, '900000072')
            """,
            {"player": owing["playerId"], "id": other},
        )

        with DbUtils.shared():
            listed, _ = RegistrationsRepository().list_payment_checks(
                which=PaymentCheckList.GIVEN_BACK,
                since=datetime_utils.now() - timedelta(hours=1),
                limit=10_000,
            )

        ours = {
            (check.tournament_id, check.payment_id)
            for check in listed
            if check.tournament_id in (self.tournament_id, other)
        }
        self.assertEqual(
            ours, {(self.tournament_id, "900000071"), (other, "900000072")}
        )

    def test_a_free_tournament_cancels_without_a_refund(self):
        """Nobody paid, so starting takes the seat back and credits nothing"""
        self.require_free_tournament_slot()
        self.tournament_id = self.open_tournament(entryFee=0, requiresDecklist=True)
        owing = self._owing_player()

        started = self._start()

        self.assertEqual(started.status_code, 200, started.text)
        self.assertEqual(_stored_status(owing["id"]), "cancelled")
        self.assertEqual(_refunds(self.tournament_id), [])

    def test_a_confirmed_player_is_not_refunded(self):
        """Only the list still owed is refunded: the field that played keeps
        its seat and pays nothing back"""
        self.tournament_id = self.open_tournament(entryFee=ENTRY_FEE)
        self.seat_player()

        started = self._start()

        self.assertEqual(started.status_code, 200, started.text)
        self.assertEqual(_refunds(self.tournament_id), [])


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestThirdAmendmentE2E(E2ETestCase):
    """The decklist window, the locked terms, and the start clearing the unpaid"""

    def test_signing_up_inside_the_decklist_deadline_is_refused(self):
        """Ten minutes before the start, a tournament with a list sells no seat"""
        self.tournament_id = self.open_tournament(
            entryFee=ENTRY_FEE, requiresDecklist=True
        )
        reschedule(
            self.tournament_id,
            starts_in=timedelta(minutes=9),
            ends_in=timedelta(hours=6),
            closes_in=timedelta(minutes=5),
        )

        refused = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations", headers=self.player
        )

        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertEqual(refused.json()["resultData"]["reason"], "decklist_closed")
        self.assertEqual(
            refused.json()["resultData"]["description"],
            "As inscrições fecharam: o prazo da decklist já passou.",
        )

    def test_the_terms_are_locked_once_registrations_opened(self):
        """Fee and decklist refuse a change; the same value and the rest pass"""
        self.tournament_id = self.open_tournament(entryFee=ENTRY_FEE)
        url = f"/organizers/me/tournaments/{self.tournament_id}"

        for change in ({"entryFee": ENTRY_FEE + 500}, {"requiresDecklist": True}):
            with self.subTest(change=change):
                refused = self.client.put(url, json=change, headers=self.organizer)

                self.assertEqual(refused.status_code, 409, refused.text)

        same = self.client.put(
            url,
            json={"entryFee": ENTRY_FEE, "requiresDecklist": False, "name": "E2E - outro nome"},
            headers=self.organizer,
        )

        self.assertEqual(same.status_code, 200, same.text)
        self.assertEqual(same.json()["entryFee"], ENTRY_FEE)

    def test_starting_cancels_whoever_had_not_paid_with_no_credit(self):
        """A payment still due when the tournament starts is out, and gets nothing"""
        self.tournament_id = self.open_tournament(entryFee=ENTRY_FEE)
        created = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations", headers=self.player
        )
        self.assertEqual(created.json()["status"], "awaiting_payment")
        seed_active_registrations(self.tournament_id, 1)
        self.move_to_the_day()

        started = put_under_way(self.client, self.organizer, self.tournament_id)

        self.assertEqual(started.status_code, 200, started.text)
        self.assertEqual(_stored_status(created.json()["id"]), "cancelled")
        self.assertEqual(
            _run(
                "SELECT id FROM store_credit_entry WHERE tournament_id = %(id)s",
                {"id": self.tournament_id},
                fetch=True,
            ),
            [],
        )
