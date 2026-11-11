"""
@module e2e.test_refund_on_the_spot_e2e

BP-70, end to end: a paid seat that is given back or taken away is refunded at once, nobody is
refunded by those routes once the tournament started, one key serves every path that refunds
a payment, and the daily conference refunds the second approved payment of a seat.

Real app, real database; the only fake is the Mercado Pago gateway. Skips when there is no
Postgres.
"""

import unittest
from datetime import timedelta
from unittest.mock import patch

from application.services.payment_reconciliation_service import (
    DUPLICATE_REFUND_FAILED,
    PaymentReconciliationService,
)
from application.services.registrations_service import RegistrationsService
from infrastructure.clients.resend_client import ResendClient
from infrastructure.repositories.registrations_repository import RegistrationsRepository
from tests.e2e.e2e_support import (
    E2ETestCase,
    database_available,
    notify_payment,
    active_registration_ids,
    put_under_way,
    seed_active_registrations,
)
from tests.e2e.test_payment_decklist_e2e import ENTRY_FEE, _run
from utils import datetime_utils
from utils.sql_db_utils import DbUtils

HAS_DATABASE = database_available()


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestRefundOnTheSpotE2E(E2ETestCase):
    """What cancelling, removing and the daily conference do with the money"""

    def setUp(self):
        super().setUp()
        self.gateway.idempotent_refunds = True
        mail = patch.object(ResendClient, "send_payment_refunded_email", return_value="e2e-mail")
        self.mail = mail.start()
        self.addCleanup(mail.stop)

    def _paid_seat(self, **tournament) -> tuple:
        """Open a paid tournament, sign the seeded player up and pay for the seat.

        Returns:
            tuple: the registration id and the payment id
        """
        self.tournament_id = self.open_tournament(entryFee=ENTRY_FEE, **tournament)
        created = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations", headers=self.player
        )
        self.assertEqual(created.status_code, 201, created.text)
        paid = self.pay()
        self.assertEqual(paid.status_code, 200, paid.text)

        return created.json()["id"], self._columns(created.json()["id"])["payment_id"]

    @staticmethod
    def _columns(registration_id: int) -> dict:
        """What a registration keeps of its status and its refund."""
        return _run(
            "SELECT status, payment_id, payment_reference, refund_status, refund_reason "
            "FROM registration WHERE id = %(id)s",
            {"id": registration_id},
            fetch=True,
        )[0]

    def _bell(self) -> list[dict]:
        """The refund notices of the seeded player about this tournament."""
        return _run(
            """
            SELECT body, link
            FROM notification
            WHERE type = 'payment_refunded'
              AND link = %(link)s
            ORDER BY id
            """,
            {"link": f"/campeonatos/{self.tournament_id}"},
            fetch=True,
        )

    def _keys(self) -> list:
        """The idempotency key of every refund the gateway got."""
        return [refund["idempotency_key"] for refund in self.gateway.refunds]

    def _give_back(self):
        """The player cancels their own registration."""
        return self.client.delete(
            f"/tournaments/{self.tournament_id}/registrations/me", headers=self.player
        )

    def _remove(self, registration_id: int):
        """The organizer takes the player out of the tournament."""
        return self.client.patch(
            f"/organizers/me/tournaments/{self.tournament_id}/registrations/{registration_id}",
            json={"status": "cancelled"},
            headers=self.organizer,
        )

    def test_the_player_who_gives_a_paid_seat_back_is_refunded_and_told_at_once(self):
        """Rule 1: 204 as before, the whole payment goes back with the key of the payment"""
        registration_id, payment_id = self._paid_seat()

        answer = self._give_back()

        self.assertEqual(answer.status_code, 204, answer.text)
        stored = self._columns(registration_id)
        self.assertEqual(
            tuple(stored[k] for k in ("status", "payment_id", "refund_status", "refund_reason")),
            ("cancelled", payment_id, "refunded", "player_cancelled"),
        )
        [refund] = self.gateway.refunds
        self.assertEqual(refund["payment_id"], payment_id)
        self.assertEqual(refund["idempotency_key"], f"refund-{payment_id}")
        [notice] = self._bell()
        self.assertIn("Você cancelou sua inscrição.", notice["body"])
        # F7: the total paid, entry fee of R$ 10,00 plus R$ 0,70 of service fee.
        self.assertEqual(
            self.mail.call_args.kwargs["reason_text"],
            "Você cancelou sua inscrição. R$ 10,70 serão devolvidos na forma de pagamento usada.",
        )
        self.assertIn("R$ 10,70 serão devolvidos na forma de pagamento usada.", notice["body"])

    def test_the_organizer_who_removes_a_paid_player_refunds_and_tells_at_once(self):
        """Rule 2: 200 with the registration, the whole payment goes back"""
        registration_id, payment_id = self._paid_seat()

        answer = self._remove(registration_id)

        self.assertEqual(answer.status_code, 200, answer.text)
        self.assertEqual(answer.json()["status"], "cancelled")
        stored = self._columns(registration_id)
        self.assertEqual(
            (stored["payment_id"], stored["refund_status"], stored["refund_reason"]),
            (payment_id, "refunded", "removed_by_organizer"),
        )
        self.assertEqual(self._keys(), [f"refund-{payment_id}"])
        [notice] = self._bell()
        self.assertIn(
            "O organizador tirou sua inscrição do torneio. "
            "R$ 10,70 serão devolvidos na forma de pagamento usada.",
            notice["body"],
        )

    def test_a_player_checked_in_before_the_start_is_refunded_too(self):
        """BP-75 made the start demand check-in; before it, check-in does not hold the money"""
        registration_id, _ = self._paid_seat()
        checked_in = self.client.patch(
            f"/organizers/me/tournaments/{self.tournament_id}/registrations/{registration_id}",
            json={"status": "checked_in"},
            headers=self.organizer,
        )
        self.assertEqual(checked_in.status_code, 200, checked_in.text)

        self.assertEqual(self._give_back().status_code, 204)

        self.assertEqual(self._columns(registration_id)["refund_status"], "refunded")
        self.assertEqual(len(self.gateway.refunds), 1)

    def test_checking_in_one_by_one_or_in_a_batch_never_moves_money(self):
        """Check-in only says the player got to the store: no call to the gateway, no refund
        mark, no notice, and the refund fields of the registration stay as they were"""
        first, _ = self._paid_seat()
        seed_active_registrations(self.tournament_id, 1)
        before = self._columns(first)
        single = self.client.patch(
            f"/organizers/me/tournaments/{self.tournament_id}/registrations/{first}",
            json={"status": "checked_in"},
            headers=self.organizer,
        )
        self.assertEqual(single.status_code, 200, single.text)
        batch = self.client.post(
            f"/organizers/me/tournaments/{self.tournament_id}/registrations/check-in",
            json={"registrationIds": active_registration_ids(self.tournament_id)},
            headers=self.organizer,
        )
        self.assertEqual(batch.status_code, 200, batch.text)

        after = self._columns(first)

        self.assertEqual(after["status"], "checked_in")
        for field in ("payment_id", "refund_status", "refund_reason"):
            self.assertEqual(after[field], before[field])
        self.assertIsNone(after["refund_status"])
        self.assertEqual(self.gateway.refunds, [])
        self.assertEqual(self.gateway.searches, 0)
        self.assertEqual(self._bell(), [])
        self.mail.assert_not_called()

    def test_the_players_screen_of_the_organizer_reads_what_goes_back(self):
        """Rule 14: `totalDue`, entry fee plus service fee in cents, on the list and on the answer
        of the status change; the batch check-in leaves it null"""
        first, _ = self._paid_seat()
        base = f"/organizers/me/tournaments/{self.tournament_id}/registrations"

        listed = self.client.get(base, headers=self.organizer)
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual([row["totalDue"] for row in listed.json()], [1070])
        batch = self.client.post(
            f"{base}/check-in", json={"registrationIds": [first]}, headers=self.organizer
        )
        self.assertEqual(batch.status_code, 200, batch.text)
        removed = self._remove(first)

        self.assertEqual(removed.status_code, 200, removed.text)
        self.assertEqual(removed.json()["totalDue"], 1070)
        self.assertEqual(self.gateway.refunds[0]["payment_id"], self._columns(first)["payment_id"])
        for row in batch.json()["checkedIn"]:
            self.assertIsNone(row["totalDue"])

    def test_a_seat_never_paid_is_cancelled_without_touching_the_gateway(self):
        """Rule 4: awaiting payment has nothing to give back"""
        self.tournament_id = self.open_tournament(entryFee=ENTRY_FEE)
        created = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations", headers=self.player
        )
        self.assertEqual(created.json()["status"], "awaiting_payment")

        self.assertEqual(self._give_back().status_code, 204)

        self.assertEqual(self._columns(created.json()["id"])["status"], "cancelled")
        self.assertEqual(self.gateway.refunds, [])
        self.assertEqual(self._bell(), [])

    def test_a_gateway_that_refuses_keeps_the_cancellation_and_marks_the_refund_failed(self):
        """Rule 7: the answer is still 204, and the daily conference lists the failure"""
        self.gateway.refund_error = RuntimeError("gateway down")
        registration_id, payment_id = self._paid_seat()

        answer = self._give_back()

        self.assertEqual(answer.status_code, 204, answer.text)
        stored = self._columns(registration_id)
        self.assertEqual(
            tuple(stored[k] for k in ("status", "payment_id", "refund_status", "refund_reason")),
            ("cancelled", payment_id, "failed", "player_cancelled"),
        )
        self.assertEqual(self._bell(), [])
        self.mail.assert_not_called()

    def test_after_the_start_both_routes_answer_409_and_nobody_is_refunded(self):
        """BP-75 cuts the routes at the start, and BP-70 keeps the money: the gateway is never
        asked and the registration does not change"""
        registration_id, _ = self._paid_seat(requiresDecklist=False)
        seed_active_registrations(self.tournament_id, 1)
        self.move_to_the_day()
        started = put_under_way(self.client, self.organizer, self.tournament_id)
        self.assertEqual(started.status_code, 200, started.text)
        before = self._columns(registration_id)

        gave_back = self._give_back()
        removed = self._remove(registration_id)

        self.assertEqual((gave_back.status_code, removed.status_code), (409, 409))
        self.assertEqual(before, self._columns(registration_id))
        self.assertEqual(before["refund_status"], None)
        self.assertEqual(self.gateway.refunds, [])
        self.assertEqual(self.gateway.searches, 0)
        self.assertEqual(self._bell(), [])

    def test_cancelling_the_tournament_refunds_a_seat_given_back_and_never_refunded(self):
        """Rule 3: a row cancelled before this deploy (no refund mark) is refunded now, with the
        same key as every other path, and a seat already refunded is left alone"""
        registration_id, payment_id = self._paid_seat()
        _run(
            "UPDATE registration SET status = 'cancelled' WHERE id = %(id)s",
            {"id": registration_id},
        )

        cancelled = self.client.delete(
            f"/organizers/me/tournaments/{self.tournament_id}", headers=self.organizer
        )

        self.assertEqual(cancelled.status_code, 204, cancelled.text)
        stored = self._columns(registration_id)
        self.assertEqual(
            (stored["status"], stored["refund_status"], stored["refund_reason"]),
            ("cancelled", "refunded", "tournament_cancelled"),
        )
        self.assertEqual(self._keys(), [f"refund-{payment_id}"])

    def test_the_cancellation_of_the_tournament_and_the_webhook_refund_one_payment_once(self):
        """Rule 6: the tournament cancels and refunds, then the gateway repeats the notice of
        the payment: two paths, one key, one refund at the gateway"""
        registration_id, payment_id = self._paid_seat()
        cancelled = self.client.delete(
            f"/organizers/me/tournaments/{self.tournament_id}", headers=self.organizer
        )
        self.assertEqual(cancelled.status_code, 204, cancelled.text)

        again = notify_payment(self.client, company_id=self.company_id, payment_id=payment_id)

        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(set(self._keys()), {f"refund-{payment_id}"})
        self.assertEqual(len(self.gateway.refunds), 1)
        self.assertEqual(self._columns(registration_id)["refund_status"], "refunded")

    def test_a_player_who_gave_the_seat_back_and_the_webhook_of_the_same_payment_refund_once(self):
        """The same, from the other side: the refund of the cancellation, then the notice again"""
        _, payment_id = self._paid_seat()
        self.assertEqual(self._give_back().status_code, 204)

        again = notify_payment(self.client, company_id=self.company_id, payment_id=payment_id)

        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual([r["payment_id"] for r in self.gateway.refunds], [payment_id])

    # -- the daily conference refunds the second approved payment ---------------------------

    def _put_a_second_payment(self, registration_id: int, payment_id: str) -> None:
        """Make the gateway find an approved payment of the reference of the registration."""
        reference = self._columns(registration_id)["payment_reference"]
        self.gateway.put_payment(
            reference, "approved", datetime_utils.now() - timedelta(minutes=5), payment_id
        )

    def _reconcile(self, registration_id: int):
        """Run the conference and give what it said about this registration."""
        with DbUtils.shared():
            run = PaymentReconciliationService().reconcile()

        return run, [f for f in run.findings if f.registration_id == registration_id]

    def test_the_conference_refunds_the_duplicate_the_webhook_missed_and_tells_the_player(self):
        """Rule 12: the held payment stays, the other approved one goes back as a duplicate with
        the key of the webhook, the registration does not change, and a second run finds the
        payment already refunded at the gateway and does nothing"""
        registration_id, payment_id = self._paid_seat()
        self._put_a_second_payment(registration_id, "700000777")
        self.gateway.put_payment(
            self._columns(registration_id)["payment_reference"],
            "approved",
            datetime_utils.now() - timedelta(minutes=9),
            payment_id,
        )
        before = self._columns(registration_id)

        run, ours = self._reconcile(registration_id)

        self.assertEqual(ours, [])
        self.assertGreaterEqual(run.refunded, 1)
        [refund] = self.gateway.refunds
        self.assertEqual(refund["payment_id"], "700000777")
        self.assertEqual(refund["idempotency_key"], "refund-700000777")
        self.assertEqual(before, self._columns(registration_id))
        [notice] = self._bell()
        self.assertIn("Este pagamento era repetido", notice["body"])
        self.assertEqual(self.mail.call_count, 1)

        for payment in self.gateway.searchable[before["payment_reference"]]:
            if payment["id"] == 700000777:
                payment["status"] = "refunded"

        self._reconcile(registration_id)

        self.assertEqual(len(self.gateway.refunds), 1)
        self.assertEqual(len(self._bell()), 1)

    def test_a_registration_with_one_approved_payment_is_left_alone(self):
        """Only the payment the registration holds is approved: nothing to refund"""
        registration_id, payment_id = self._paid_seat()
        self.gateway.put_payment(
            self._columns(registration_id)["payment_reference"],
            "approved",
            datetime_utils.now() - timedelta(minutes=9),
            payment_id,
        )

        _, ours = self._reconcile(registration_id)

        self.assertEqual(ours, [])
        self.assertEqual(self.gateway.refunds, [])

    def test_a_duplicate_the_gateway_refuses_to_refund_is_a_finding(self):
        """The job exits 1 by it, and the registration does not change"""
        registration_id, _ = self._paid_seat()
        self._put_a_second_payment(registration_id, "700000888")
        self.gateway.refund_error = RuntimeError("gateway down")
        before = self._columns(registration_id)

        _, ours = self._reconcile(registration_id)

        self.assertEqual(
            [(f.kind, f.payment_id) for f in ours], [(DUPLICATE_REFUND_FAILED, "700000888")]
        )
        self.assertEqual(before, self._columns(registration_id))
        self.assertEqual(self._bell(), [])

    # -- Emenda 1: what the first round of review found -------------------------------------

    def test_a_payment_applied_between_the_read_and_the_cancellation_is_refunded(self):
        """B2: the route read the seat before the webhook applied the payment; the refund is
        decided on the row the cancellation stored, so the payment still goes back"""
        registration_id, payment_id = self._paid_seat()
        real = RegistrationsRepository.get_by_player_and_tournament

        def read_before_the_webhook(repo, **kwargs):
            return real(repo, **kwargs).model_copy(update={"payment_id": None})

        with patch.object(
            RegistrationsRepository, "get_by_player_and_tournament", read_before_the_webhook
        ):
            answer = self._give_back()

        self.assertEqual(answer.status_code, 204, answer.text)
        self.assertEqual(self._keys(), [f"refund-{payment_id}"])
        stored = self._columns(registration_id)
        self.assertEqual(
            (stored["status"], stored["refund_status"], stored["refund_reason"]),
            ("cancelled", "refunded", "player_cancelled"),
        )

    def test_the_payment_that_pays_the_seat_is_never_refunded_as_a_duplicate(self):
        """B1: asked to refund the very payment the row holds, the service refuses before the
        gateway"""
        registration_id, payment_id = self._paid_seat()

        with DbUtils.shared():
            done = RegistrationsService().refund_duplicate_payment(
                registration_id=registration_id, payment_id=payment_id
            )

        self.assertIsNone(done)
        self.assertEqual(self.gateway.refunds, [])
        self.assertIsNone(self._columns(registration_id)["refund_status"])

    def test_the_conference_refunds_a_seat_given_back_whose_refund_never_happened(self):
        """B3: the process stopped between the cancellation and the gateway (cancelled, payment
        800000000, no refund mark). The job refunds it once, with the key of the payment, and
        the second run does not repeat it"""
        registration_id, payment_id = self._paid_seat()
        self.assertEqual(payment_id, "800000000")
        _run(
            "UPDATE registration SET status = 'cancelled' WHERE id = %(id)s",
            {"id": registration_id},
        )

        run, ours = self._reconcile(registration_id)

        self.assertEqual(ours, [])
        self.assertGreaterEqual(run.refunded, 1)
        self.assertEqual(self._keys(), ["refund-800000000"])
        stored = self._columns(registration_id)
        self.assertEqual(
            (stored["status"], stored["payment_id"], stored["refund_status"]),
            ("cancelled", "800000000", "refunded"),
        )
        self.assertEqual(stored["refund_reason"], "registration_cancelled")
        [notice] = self._bell()
        self.assertIn(
            "Sua inscrição foi cancelada. R$ 10,70 serão devolvidos na forma de pagamento usada.",
            notice["body"],
        )

        self._reconcile(registration_id)

        self.assertEqual(self._keys(), ["refund-800000000"])
        self.assertEqual(len(self._bell()), 1)

    def test_the_conference_refunds_the_duplicate_of_a_seat_given_back_and_refunded(self):
        """B3: cancelled and refunded, and a second approved payment 700000050 of the same
        reference: the job refunds the second one only"""
        registration_id, payment_id = self._paid_seat()
        self.assertEqual(self._give_back().status_code, 204)
        self._put_a_second_payment(registration_id, "700000050")
        before = self._columns(registration_id)

        _, ours = self._reconcile(registration_id)

        self.assertEqual(ours, [])
        self.assertEqual(self._keys(), [f"refund-{payment_id}", "refund-700000050"])
        self.assertEqual(before, self._columns(registration_id))
        self.assertEqual(before["refund_status"], "refunded")

    def test_signing_up_again_with_a_failed_refund_is_refused_and_the_row_kept(self):
        """B4: 409 with its sentence and reason, and the failed mark stays for the conference;
        once the refund is resolved the player signs up as before"""
        self.gateway.refund_error = RuntimeError("gateway down")
        registration_id, _ = self._paid_seat()
        self.assertEqual(self._give_back().status_code, 204)
        self.gateway.refund_error = None
        before = self._columns(registration_id)
        self.assertEqual(before["refund_status"], "failed")

        again = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations", headers=self.player
        )

        self.assertEqual(again.status_code, 409, again.text)
        self.assertEqual(again.json()["resultData"]["reason"], "refund_pending")
        self.assertEqual(
            again.json()["resultData"]["description"],
            "Seu estorno ainda não foi concluído. "
            "Fale com o organizador antes de se inscrever de novo.",
        )
        self.assertEqual(before, self._columns(registration_id))

        _run(
            "UPDATE registration SET refund_status = 'refunded' WHERE id = %(id)s",
            {"id": registration_id},
        )
        signed = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations", headers=self.player
        )

        self.assertEqual(signed.status_code, 201, signed.text)
        self.assertEqual(signed.json()["status"], "awaiting_payment")

    def test_signing_up_again_with_no_refund_mark_works_as_before(self):
        """B4: a seat given back before paying (no refund at all) signs up again"""
        self.tournament_id = self.open_tournament(entryFee=ENTRY_FEE)
        created = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations", headers=self.player
        )
        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual(self._give_back().status_code, 204)

        again = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations", headers=self.player
        )

        self.assertEqual(again.status_code, 201, again.text)
        self.assertIsNone(self._columns(created.json()["id"])["refund_status"])

    def test_the_three_reads_of_the_dialogs_say_the_refund_failed(self):
        """F6: the player's registration in the tournament, "my registrations" and the organizer
        list carry `refundStatus`, so no dialog promises the money back on `failed`"""
        self.gateway.refund_error = RuntimeError("gateway down")
        registration_id, _ = self._paid_seat()
        self.assertEqual(self._give_back().status_code, 204)

        own = self.client.get(
            f"/tournaments/{self.tournament_id}/registrations/me", headers=self.player
        )
        mine = self.client.get("/players/me/registrations", headers=self.player)
        listed = self.client.get(
            f"/organizers/me/tournaments/{self.tournament_id}/registrations",
            headers=self.organizer,
        )

        for answer in (own, mine, listed):
            self.assertEqual(answer.status_code, 200, answer.text)
        self.assertEqual(own.json()["refundStatus"], "failed")
        [row] = [r for r in mine.json()["items"] if r["id"] == registration_id]
        self.assertEqual(row["refundStatus"], "failed")
        [line] = [r for r in listed.json() if r["id"] == registration_id]
        self.assertEqual(line["refundStatus"], "failed")
        for body in (own.json(), row, line):
            self.assertNotIn("paymentId", body)
