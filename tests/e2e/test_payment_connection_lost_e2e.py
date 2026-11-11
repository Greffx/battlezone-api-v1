"""
@module e2e.test_payment_connection_lost_e2e

BP-71, end to end: a store whose Mercado Pago connection fell is marked, the organizer is told once,
the account is not used any more, the player reads that the payment is unavailable, the queue
stays open, and connecting again brings everything back.

Real app, real database; the only fake is the Mercado Pago gateway. Skips when there is no
Postgres.
"""

import threading
import unittest
from datetime import timedelta
from unittest.mock import patch

import requests

from application.domain.models.payment_account import PaymentAccount
from infrastructure.clients.mercado_pago_client import MercadoPagoClient
from infrastructure.clients.resend_client import ResendClient
from infrastructure.repositories.company_payment_accounts_repository import (
    CompanyPaymentAccountsRepository,
)
from tests.e2e.e2e_support import (
    E2E_MP_USER_ID,
    PLAYER_EMAIL,
    E2ETestCase,
    database_available,
    tournament_payload,
)
from tests.e2e.test_payment_decklist_e2e import ENTRY_FEE, _run
from utils import datetime_utils

HAS_DATABASE = database_available()

PLAYER_MESSAGE = (
    "O pagamento online desta loja está indisponível no momento. "
    "Tente mais tarde ou fale com o organizador."
)
ORGANIZER_MESSAGE = "A conexão da loja com o Mercado Pago caiu. Reconecte em Minhas lojas."
LOST = "payment_account_disconnected"


def _refusal(status: int) -> requests.HTTPError:
    """An HTTPError the way raise_for_status builds it, with the answer of the gateway."""
    response = requests.Response()
    response.status_code = status

    return requests.HTTPError(f"{status} Client Error", response=response)


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestPaymentConnectionLostE2E(E2ETestCase):
    """A lost connection from the mark to the reconnection"""

    def setUp(self):
        super().setUp()
        patcher = patch.object(
            ResendClient, "send_payment_connection_lost_email", return_value="e2e-mail"
        )
        self.mail = patcher.start()
        self.addCleanup(patcher.stop)
        last = _run("SELECT COALESCE(MAX(id), 0) AS id FROM notification", {}, fetch=True)
        self.addCleanup(self._purge_notices, last[0]["id"])
        self.addCleanup(self._clear_mark)

    @staticmethod
    def _purge_notices(after: int) -> None:
        """Delete the lost-connection notices this test caused."""
        _run(
            "DELETE FROM notification WHERE type = 'payment_connection_lost' AND id > %(id)s",
            {"id": after},
        )

    def _clear_mark(self) -> None:
        """Leave the seeded store with a good connection, as the other suites expect it."""
        _run(
            "UPDATE company_payment_account SET reconnect_required_at = NULL "
            "WHERE company_id = %(id)s",
            {"id": self.company_id},
        )

    def _mark(self) -> None:
        """Turn the connection of the seeded store down, the way a refusal does."""
        _run(
            "UPDATE company_payment_account SET reconnect_required_at = LOCALTIMESTAMP "
            "WHERE company_id = %(id)s",
            {"id": self.company_id},
        )

    def _reconnect(self) -> None:
        """Connect the store again the way the OAuth callback does: the repository replaces
        the row."""
        moment = datetime_utils.now()
        CompanyPaymentAccountsRepository().save(
            PaymentAccount(
                company_id=self.company_id,
                mp_user_id=E2E_MP_USER_ID,
                access_token="E2E-access-token-again",
                refresh_token="E2E-refresh-token-again",
                expires_at=moment + timedelta(days=180),
                created_at=moment,
                updated_at=moment,
            )
        )

    def _status(self) -> dict:
        """What the organizer reads of the connection of the store."""
        answer = self.client.get(
            f"/organizers/me/companies/{self.company_id}/mercado-pago", headers=self.organizer
        )
        self.assertEqual(answer.status_code, 200, answer.text)

        return answer.json()

    def _notices(self) -> list[dict]:
        """The lost-connection notices of the organizer of the store, oldest first."""
        return _run(
            """
            SELECT n.title, n.body, n.link
            FROM notification n
            JOIN organizer o ON o.user_id = n.user_id
            JOIN company c ON c.organizer_id = o.id
            WHERE c.id = %(company_id)s
              AND n.type = 'payment_connection_lost'
            ORDER BY n.id
            """,
            {"company_id": self.company_id},
            fetch=True,
        )

    def _fill(self, tournament_id: int, players: int) -> None:
        """Seat other players, through SQL, never the one the test drives."""
        _run(
            """
            INSERT INTO registration (player_id, tournament_id, status, registered_at)
            SELECT p.id, %(tournament_id)s, 'confirmed', LOCALTIMESTAMP
            FROM player p
            WHERE p.user_id <> (SELECT id FROM users WHERE email = %(email)s)
            ORDER BY p.id
            LIMIT %(players)s
            """,
            {"tournament_id": tournament_id, "players": players, "email": PLAYER_EMAIL},
        )

    def _register(self, **body):
        """The seeded player signs up for the tournament of the test."""
        return self.client.post(
            f"/tournaments/{self.tournament_id}/registrations", json=body or None,
            headers=self.player,
        )

    def _checkout(self):
        """The seeded player opens the checkout of the seat."""
        return self.client.post(
            f"/tournaments/{self.tournament_id}/registrations/me/checkout", headers=self.player
        )

    def test_a_marked_store_blocks_payment_and_connecting_again_brings_it_back(self):
        """GET says needsReconnect, the checkout and the paid sign-up answer 409 with the new
        reason and the player sentence, the queue answers 201, and the new connection pays"""
        self.tournament_id = self.open_tournament(entryFee=ENTRY_FEE, maxPlayers=2)
        self.assertEqual(
            self._status()["needsReconnect"], False, "a good connection starts unmarked"
        )
        seat = self._register()
        self.assertEqual(seat.status_code, 201, seat.text)
        self.assertEqual(seat.json()["status"], "awaiting_payment")

        self._mark()

        status = self._status()
        self.assertEqual((status["connected"], status["needsReconnect"]), (True, True))

        checkout = self._checkout()
        self.assertEqual(checkout.status_code, 409, checkout.text)
        self.assertEqual(checkout.json()["resultData"]["reason"], LOST)
        self.assertEqual(checkout.json()["resultData"]["description"], PLAYER_MESSAGE)
        self.assertEqual(self.gateway.preferences, [])

        # Another tournament of the same store: the paid sign-up is refused, the queue is not.
        self.client.delete(
            f"/tournaments/{self.tournament_id}/registrations/me", headers=self.player
        )
        self._fill(self.tournament_id, 2)
        queued = self._register(acceptWaitlistRules=True)
        self.assertEqual(queued.status_code, 201, queued.text)
        self.assertEqual(queued.json()["status"], "waitlisted")
        self.client.delete(
            f"/tournaments/{self.tournament_id}/registrations/me", headers=self.player
        )
        _run("DELETE FROM registration WHERE tournament_id = %(id)s",
             {"id": self.tournament_id})

        refused = self._register()
        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertEqual(refused.json()["resultData"]["reason"], LOST)
        self.assertEqual(refused.json()["resultData"]["description"], PLAYER_MESSAGE)

        self._reconnect()

        self.assertEqual(self._status()["needsReconnect"], False)
        again = self._register()
        self.assertEqual(again.status_code, 201, again.text)
        paid = self.pay()
        self.assertEqual(paid.status_code, 200, paid.text)
        self.assertEqual(paid.json()["status"], "confirmed")

    def test_the_organizer_cannot_create_or_publish_a_paid_tournament_while_it_is_down(self):
        """Create and publish answer 409 with the organizer sentence; a free one still goes"""
        draft = self.client.post(
            "/organizers/me/tournaments",
            json=tournament_payload(self.company_id, entryFee=ENTRY_FEE),
            headers=self.organizer,
        )
        self.assertEqual(draft.status_code, 201, draft.text)
        self.tournament_id = draft.json()["id"]

        self._mark()

        published = self.client.post(
            f"/organizers/me/tournaments/{self.tournament_id}/publish", headers=self.organizer
        )
        self.assertEqual(published.status_code, 409, published.text)
        self.assertEqual(published.json()["resultData"]["reason"], LOST)
        self.assertEqual(published.json()["resultData"]["description"], ORGANIZER_MESSAGE)

        created = self.client.post(
            "/organizers/me/tournaments",
            json=tournament_payload(self.company_id, entryFee=ENTRY_FEE),
            headers=self.organizer,
        )
        self.assertEqual(created.status_code, 409, created.text)
        self.assertEqual(created.json()["resultData"]["description"], ORGANIZER_MESSAGE)

    def test_a_refused_token_on_the_checkout_marks_once_tells_once_and_stops_asking(self):
        """The first 401 answers 409 and marks; the organizer gets one bell and one email; the
        next checkout never reaches the gateway; a 500 marks nothing"""
        self.tournament_id = self.open_tournament(entryFee=ENTRY_FEE)
        self.assertEqual(self._register().status_code, 201)

        with patch.object(
            MercadoPagoClient, "create_registration_preference", side_effect=_refusal(500)
        ):
            unavailable = self._checkout()

        self.assertEqual(unavailable.status_code, 503, unavailable.text)
        self.assertEqual(self._status()["needsReconnect"], False)

        with patch.object(
            MercadoPagoClient, "create_registration_preference", side_effect=_refusal(401)
        ) as gateway:
            first = self._checkout()
            second = self._checkout()

        self.assertEqual(first.status_code, 409, first.text)
        self.assertEqual(first.json()["resultData"]["reason"], LOST)
        self.assertEqual(first.json()["resultData"]["description"], PLAYER_MESSAGE)
        self.assertEqual(second.status_code, 409, second.text)
        self.assertEqual(gateway.call_count, 1, "a marked account never reaches the gateway")
        self.assertEqual(self._status()["needsReconnect"], True)
        [notice] = self._notices()
        self.assertEqual(notice["link"], "/organizador/lojas")
        self.assertIn("com o Mercado Pago caiu. Os jogadores não conseguem pagar", notice["body"])
        self.mail.assert_called_once()

    def test_a_refund_the_gateway_refuses_with_403_marks_the_store(self):
        """Giving a paid seat back while the token was taken: the refund failed as before, and
        now the connection is marked and the organizer told"""
        self.tournament_id = self.open_tournament(entryFee=ENTRY_FEE)
        self.assertEqual(self._register().status_code, 201)
        paid = self.pay()
        self.assertEqual(paid.status_code, 200, paid.text)
        self.gateway.refund_error = _refusal(403)

        gave_back = self.client.delete(
            f"/tournaments/{self.tournament_id}/registrations/me", headers=self.player
        )

        self.assertEqual(gave_back.status_code, 204, gave_back.text)
        stored = _run(
            "SELECT refund_status FROM registration WHERE tournament_id = %(id)s",
            {"id": self.tournament_id},
            fetch=True,
        )
        self.assertEqual(stored[0]["refund_status"], "failed")
        self.assertEqual(self._status()["needsReconnect"], True)
        self.assertEqual(len(self._notices()), 1)

    def _marked_at(self):
        """When the connection of the seeded store was marked, None when it is good."""
        return _run(
            "SELECT reconnect_required_at FROM company_payment_account "
            "WHERE company_id = %(id)s",
            {"id": self.company_id},
            fetch=True,
        )[0]["reconnect_required_at"]

    def test_two_checkouts_renewing_at_once_do_not_mark_a_good_connection(self):
        """The refresh token is single use: one renewal wins, the other is refused with the
        token already spent. The loser reads the account again and pays with the new token"""
        self.tournament_id = self.open_tournament(entryFee=ENTRY_FEE)
        self.assertEqual(self._register().status_code, 201)
        self.addCleanup(
            _run,
            "UPDATE company_payment_account SET expires_at = now() + interval '180 days' "
            "WHERE company_id = %(id)s",
            {"id": self.company_id},
        )
        _run(
            "UPDATE company_payment_account SET expires_at = now() + interval '1 day' "
            "WHERE company_id = %(id)s",
            {"id": self.company_id},
        )
        both_in = threading.Barrier(2, timeout=20)
        calls = []
        lock = threading.Lock()

        def renew(unused_client, *, refresh_token):
            with lock:
                calls.append(refresh_token)
                first = len(calls) == 1
            both_in.wait()

            if first:
                return {
                    "access_token": "E2E-renewed-access", "refresh_token": "E2E-renewed-refresh",
                    "expires_in": 15552000, "user_id": E2E_MP_USER_ID,
                }

            raise _refusal(400)

        statuses = []

        def checkout():
            statuses.append(self._checkout().status_code)

        with patch.object(MercadoPagoClient, "refresh_token", renew):
            threads = [threading.Thread(target=checkout) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

        self.assertEqual(len(calls), 2, "both requests renewed with the same refresh token")
        self.assertEqual(sorted(statuses), [200, 200])
        self.assertIsNone(self._marked_at())
        self.assertEqual(self._notices(), [])
        self.mail.assert_not_called()

    def test_a_late_refusal_of_the_old_token_does_not_mark_the_new_connection(self):
        """The organizer connects again while a checkout with the old token is on its way;
        the 401 of the old token leaves the new connection good and tells nobody"""
        self.tournament_id = self.open_tournament(entryFee=ENTRY_FEE)
        self.assertEqual(self._register().status_code, 201)

        def reconnect_then_refuse(unused_client, **_):
            moment = datetime_utils.now()
            CompanyPaymentAccountsRepository().save(
                PaymentAccount(
                    company_id=self.company_id,
                    mp_user_id=E2E_MP_USER_ID,
                    access_token="E2E-brand-new-access",
                    refresh_token="E2E-brand-new-refresh",
                    expires_at=moment + timedelta(days=180),
                    created_at=moment,
                    updated_at=moment,
                )
            )
            raise _refusal(401)

        with patch.object(
            MercadoPagoClient, "create_registration_preference", reconnect_then_refuse
        ):
            refused = self._checkout()

        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertEqual(refused.json()["resultData"]["reason"], LOST)
        self.assertIsNone(self._marked_at())
        self.assertEqual(self._status()["needsReconnect"], False)
        self.assertEqual(self._notices(), [])
        self.mail.assert_not_called()
