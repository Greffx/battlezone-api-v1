"""
@module e2e.test_plan_renewal_e2e

End-to-end of paying, renewing and switching the plan of an organizer: the real app, the
real database, and a stand-in for the gateway. Skips when there is no Postgres, which is
the case on the pipeline runner.

The organizer here is an account of its own, created and removed by the suite: the plan is
the subject, and the plan of the seeded organizer is what every other suite stands on.
"""

import hashlib
import hmac
import html
import re
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from infrastructure.clients.mercado_pago_client import MercadoPagoClient
from main import app
from tests.e2e.e2e_support import (
    E2E_WEBHOOK_SECRET,
    auth_header,
    database_available,
    purge_account,
    purge_tournament,
    tournament_payload,
)
from utils import datetime_utils
from utils.config import ApiConfig
from utils.sql_db_utils import DbUtils

HAS_DATABASE = database_available()

EMAIL = "e2e-bp69-plan@example.com"
NORMAL = 2
GOLD = 3
TRIAL = 1
CHECKOUT_CHANGELOG = (
    Path(__file__).resolve().parents[2]
    / "src/infrastructure/db/migrations/changelogs/036-subscription-checkout.xml"
)
INACTIVE_MESSAGE = "Seu plano venceu. Renove para criar e editar torneios e lojas."


class FakeCheckoutGateway:
    """Opens checkouts and pays them, so no suite calls Mercado Pago."""

    def __init__(self):
        self.preferences: list[dict] = []
        self.payments: dict[str, dict] = {}

    def create_preference(self, **preference) -> dict:
        """Remember the checkout and answer its url."""
        self.preferences.append(preference)

        return {"init_point": f"https://e2e.invalid/checkout/{len(self.preferences)}"}

    def get_payment(self, payment_id: str, **_) -> dict:
        """Answer the payment the way the gateway holds it."""
        return self.payments[payment_id]

    def pay(self, checkout: int, amount: float = None, status: str = "approved") -> str:
        """Make a payment of the n-th checkout (0 is the first) and answer its id.

        Args:
            checkout (int): position of the checkout, in the order they were opened
            amount (float): what was paid, in reais; the price of the checkout when omitted
            status (str): status of the payment at the gateway
        Returns:
            str: the payment id
        """
        preference = self.preferences[checkout]
        payment_id = str(900000000 + len(self.payments))
        self.payments[payment_id] = {
            "id": int(payment_id),
            "status": status,
            "external_reference": preference["external_reference"],
            "transaction_amount": preference["unit_price"] if amount is None else amount,
        }

        return payment_id


def sql(statement: str, params: dict = None, *, fetch: str = None):
    """Run one statement on the database of the suite and commit it.

    Args:
        statement (str): SQL
        params (dict): named parameters
        fetch (str): "one" or "all" to read the result, nothing otherwise
    Returns:
        the rows asked for, or None
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(statement, params or {})
            result = {"one": cur.fetchone, "all": cur.fetchall}[fetch]() if fetch else None
            connection.commit()

            return result
    finally:
        connection.close()


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestPlanRenewalE2E(TestCase):
    """From no plan to renewed, switched and blocked"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def setUp(self):
        self._clean()
        self.addCleanup(self._clean)

        sql(
            """
            INSERT INTO users (name, email, phone, status, password)
            VALUES ('E2E plano', %(email)s, '11999990001', TRUE, 'not-a-usable-hash')
            """,
            {"email": EMAIL},
        )
        sql(
            """
            INSERT INTO organizer (user_id, name, email)
            SELECT id, 'E2E plano', email FROM users WHERE email = %(email)s
            """,
            {"email": EMAIL},
        )
        self.organizer_id = sql(
            "SELECT o.id FROM organizer o JOIN users u ON u.id = o.user_id WHERE u.email = %(e)s",
            {"e": EMAIL},
            fetch="one",
        )["id"]
        self.headers = auth_header(EMAIL)

        self.gateway = FakeCheckoutGateway()
        for patcher in (
            patch.object(
                MercadoPagoClient, "create_preference", side_effect=self.gateway.create_preference
            ),
            patch.object(MercadoPagoClient, "get_payment", side_effect=self.gateway.get_payment),
            patch.object(
                ApiConfig, "mercado_pago_webhook_secret", return_value=E2E_WEBHOOK_SECRET
            ),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    @staticmethod
    def _clean() -> None:
        """Remove what the suite created: checkouts, plan, store, address and account."""
        params = {"email": EMAIL}
        owner = (
            "(SELECT o.id FROM organizer o JOIN users u ON u.id = o.user_id "
            "WHERE u.email = %(email)s)"
        )
        sql(f"DELETE FROM subscription_checkout WHERE organizer_id IN {owner}", params)
        sql(f"DELETE FROM subscription WHERE organizer_id IN {owner}", params)
        sql(
            f"DELETE FROM company WHERE organizer_id IN {owner} AND name = 'E2E loja do plano'",
            params,
        )
        sql("DELETE FROM address WHERE street = 'E2E rua do plano'")
        purge_account(EMAIL)

    def _me(self) -> dict:
        """The plan as the screen reads it."""
        response = self.client.get("/subscriptions/me", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)

        return response.json()

    def _checkout(self, plan_id: int):
        """Ask for a checkout of this plan."""
        return self.client.post("/subscriptions", json={"planId": plan_id}, headers=self.headers)

    def _notify(self, payment_id: str):
        """Post the signed notification the gateway sends for a payment (no store: a plan)."""
        request_id = f"e2e-{payment_id}"
        ts = "1704908010"
        manifest = f"id:{payment_id};request-id:{request_id};ts:{ts};"
        digest = hmac.new(
            E2E_WEBHOOK_SECRET.encode(), manifest.encode(), hashlib.sha256
        ).hexdigest()

        return self.client.post(
            f"/webhooks/mercadopago?data.id={payment_id}&type=payment&source_news=webhooks",
            headers={"x-signature": f"ts={ts},v1={digest}", "x-request-id": request_id},
        )

    def _subscription(self) -> dict:
        """The row of the plan, as stored."""
        return sql(
            "SELECT * FROM subscription WHERE organizer_id = %(id)s",
            {"id": self.organizer_id},
            fetch="one",
        )

    def _checkouts(self) -> list[dict]:
        """The checkouts opened, oldest first."""
        return sql(
            "SELECT * FROM subscription_checkout WHERE organizer_id = %(id)s ORDER BY id",
            {"id": self.organizer_id},
            fetch="all",
        )

    def _move_expiry(self, delta: timedelta) -> None:
        """Make the plan expire this far from now."""
        sql(
            "UPDATE subscription SET expires_at = %(at)s WHERE organizer_id = %(id)s",
            {"at": datetime_utils.now() + delta, "id": self.organizer_id},
        )

    def _give_a_store(self) -> int:
        """Give the organizer a store to edit, straight through SQL."""
        sql(
            "INSERT INTO address (street, city, state, zip_code) "
            "VALUES ('E2E rua do plano', 'Porto Alegre', 'RS', '90160091')"
        )
        return sql(
            """
            INSERT INTO company (organizer_id, address_id, name, email, cnpj, phone,
                                 is_headquarters, active)
            VALUES (%(id)s, (SELECT max(id) FROM address WHERE street = 'E2E rua do plano'),
                    'E2E loja do plano', 'loja@example.com', '98765432000110',
                    '5551999990003', TRUE, TRUE)
            RETURNING id
            """,
            {"id": self.organizer_id},
            fetch="one",
        )["id"]

    def test_without_a_plan_the_answer_is_200_with_state_none(self):
        """No row: the screen reads state none, not an error"""
        body = self._me()

        self.assertEqual(body["state"], "none")
        self.assertTrue(body["canRenew"])
        self.assertIsNone(body["daysLeft"])
        self.assertIsNone(body["planName"])

    def test_a_first_checkout_is_pending_and_an_abandoned_one_blocks_nobody(self):
        """Each checkout is a row of its own and the pending plan stays as it was"""
        first = self._checkout(NORMAL)

        self.assertEqual(first.status_code, 201, first.text)
        self.assertEqual(first.json()["subscription"]["state"], "pending")
        self.assertTrue(first.json()["checkoutUrl"].startswith("https://e2e.invalid/checkout/"))
        before = self._subscription()
        self.assertEqual(before["status"], "pending")
        self.assertEqual(before["expires_at"], before["started_at"])

        second = self._checkout(GOLD)

        self.assertEqual(second.status_code, 201, second.text)
        self.assertEqual(self._subscription(), before)
        checkouts = self._checkouts()
        self.assertEqual([row["amount_cents"] for row in checkouts], [4990, 19900])
        self.assertEqual(len({row["reference"] for row in checkouts}), 2)
        self.assertEqual(self._me()["state"], "pending")

    def test_the_notification_url_asks_for_the_new_format_only(self):
        """Every checkout carries source_news=webhooks when the url is set"""
        with patch.object(
            ApiConfig, "mercado_pago_notification_url", return_value="https://api.e2e.invalid/hook"
        ):
            self.assertEqual(self._checkout(NORMAL).status_code, 201)

        self.assertEqual(
            self.gateway.preferences[0]["notification_url"], "https://api.e2e.invalid/hook"
        )

    def test_paying_the_first_checkout_activates_for_30_days_and_a_repeat_extends_nothing(self):
        """Approved and the right amount: active, plan of the checkout; a resend is a no-op"""
        self.assertEqual(self._checkout(NORMAL).status_code, 201)
        payment = self.gateway.pay(0)

        self.assertEqual(self._notify(payment).status_code, 200)

        body = self._me()
        self.assertEqual(body["state"], "active")
        self.assertEqual(body["planName"], "Normal")
        self.assertEqual(body["planPrice"], 49.9)
        self.assertEqual(body["daysLeft"], 30)
        self.assertFalse(body["canRenew"])
        stored = self._subscription()
        paid = self._checkouts()[0]
        self.assertEqual(paid["payment_id"], payment)
        self.assertIsNotNone(paid["paid_at"])

        self.assertEqual(self._notify(payment).status_code, 200)
        self.assertEqual(self._subscription()["expires_at"], stored["expires_at"])

    def test_a_payment_of_the_wrong_amount_activates_nothing(self):
        """The checkout asked 49.90: 49.89 is logged and not applied"""
        self.assertEqual(self._checkout(NORMAL).status_code, 201)
        payment = self.gateway.pay(0, amount=49.89)

        self.assertEqual(self._notify(payment).status_code, 200)

        self.assertEqual(self._me()["state"], "pending")
        self.assertIsNone(self._checkouts()[0]["paid_at"])

    def test_a_payment_that_is_not_approved_activates_nothing(self):
        """Pending at the gateway is still pending here"""
        self.assertEqual(self._checkout(NORMAL).status_code, 201)

        self.assertEqual(self._notify(self.gateway.pay(0, status="pending")).status_code, 200)

        self.assertEqual(self._me()["state"], "pending")

    def test_a_plan_in_order_cannot_be_paid_again_and_the_trial_is_gone(self):
        """409 with the reason, for a paid plan and for the free one"""
        self._checkout(NORMAL)
        self._notify(self.gateway.pay(0))

        for plan_id in (NORMAL, GOLD, TRIAL):
            with self.subTest(plan_id=plan_id):
                response = self._checkout(plan_id)

                self.assertEqual(response.status_code, 409, response.text)
                self.assertEqual(response.json()["resultData"]["reason"], "subscription_active")
                self.assertEqual(
                    response.json()["resultData"]["description"],
                    "Seu plano está em dia. A renovação abre 5 dias antes do vencimento.",
                )

        self.assertEqual(len(self._checkouts()), 1)

    def test_renewing_before_it_expires_keeps_the_days_and_switching_is_immediate(self):
        """3 days left, pay Gold: Gold now, 33 days from today"""
        self._checkout(NORMAL)
        self._notify(self.gateway.pay(0))
        self._move_expiry(timedelta(days=3))

        body = self._me()
        self.assertEqual(body["state"], "expiring")
        self.assertEqual(body["daysLeft"], 3)
        self.assertTrue(body["canRenew"])
        expires_before = self._subscription()["expires_at"]

        self.assertEqual(self._checkout(GOLD).status_code, 201)
        self.assertEqual(self._subscription()["plan_id"], NORMAL)
        self.assertEqual(self._notify(self.gateway.pay(1)).status_code, 200)

        stored = self._subscription()
        self.assertEqual(stored["plan_id"], GOLD)
        self.assertEqual(stored["status"], "active")
        self.assertEqual(stored["expires_at"], expires_before + timedelta(days=30))
        self.assertEqual(self._me()["planName"], "Gold")

    def test_an_expired_plan_blocks_editing_a_store_until_it_is_paid(self):
        """403 with the sentence and the reason; pay again and the store can be edited"""
        self._checkout(NORMAL)
        self._notify(self.gateway.pay(0))
        company_id = self._give_a_store()

        def edit():
            return self.client.put(
                f"/companies/{company_id}",
                json={"name": "E2E loja do plano"},
                headers=self.headers,
            )

        self.assertEqual(edit().status_code, 200)

        self._move_expiry(timedelta(days=-1))

        body = self._me()
        self.assertEqual(body["state"], "expired")
        self.assertEqual(body["daysLeft"], 0)
        self.assertTrue(body["canRenew"])
        blocked = edit()
        self.assertEqual(blocked.status_code, 403, blocked.text)
        self.assertEqual(blocked.json()["resultData"]["description"], INACTIVE_MESSAGE)
        self.assertEqual(blocked.json()["resultData"]["reason"], "subscription_inactive")

        trial = self._checkout(TRIAL)
        self.assertEqual(trial.status_code, 409, trial.text)
        self.assertEqual(trial.json()["resultData"]["reason"], "trial_used")

        self.assertEqual(self._checkout(NORMAL).status_code, 201)
        self.assertEqual(self._notify(self.gateway.pay(1)).status_code, 200)

        body = self._me()
        self.assertEqual(body["state"], "active")
        self.assertEqual(body["daysLeft"], 30)
        self.assertEqual(edit().status_code, 200)

    def test_the_free_plan_is_for_the_first_time_only(self):
        """Without a plan it starts; asking again after it ends is 409 trial_used"""
        first = self._checkout(TRIAL)

        self.assertEqual(first.status_code, 201, first.text)
        self.assertIsNone(first.json()["checkoutUrl"])
        self.assertEqual(self._me()["state"], "active")

        self._move_expiry(timedelta(days=-1))
        again = self._checkout(TRIAL)

        self.assertEqual(again.status_code, 409, again.text)
        self.assertEqual(again.json()["resultData"]["reason"], "trial_used")
        self.assertEqual(self.gateway.preferences, [])

    def test_a_checkout_opened_before_the_deploy_still_activates_the_plan(self):
        """The copy of changeSet 066, run as written, lets that payment find its checkout"""
        reference = "e2e-bp69-checkout-before-the-deploy"
        sql(
            """
            INSERT INTO subscription (organizer_id, plan_id, status, started_at, expires_at,
                                      created_at, payment_reference)
            VALUES (%(id)s, %(plan)s, 'pending', %(at)s, %(at)s, %(at)s, %(reference)s)
            """,
            {
                "id": self.organizer_id,
                "plan": NORMAL,
                "at": datetime_utils.now(),
                "reference": reference,
            },
        )
        payment_id = "900000777"
        self.gateway.payments[payment_id] = {
            "id": int(payment_id),
            "status": "approved",
            "external_reference": reference,
            "transaction_amount": 49.9,
        }

        # Before the copy the webhook finds no checkout: the old behaviour, a 200 that does nothing.
        self.assertEqual(self._notify(payment_id).status_code, 200)
        self.assertEqual(self._me()["state"], "pending")

        changelog = CHECKOUT_CHANGELOG.read_text(encoding="utf-8")
        copy = re.search(
            r"066-copy-pending-subscription-checkouts.*?<sql>(.*?)</sql>", changelog, re.S
        ).group(1)
        sql(html.unescape(copy))

        copied = self._checkouts()
        self.assertEqual([row["reference"] for row in copied], [reference])
        self.assertEqual(copied[0]["amount_cents"], 4990)
        self.assertEqual(copied[0]["plan_id"], NORMAL)
        self.assertIsNone(copied[0]["paid_at"])

        self.assertEqual(self._notify(payment_id).status_code, 200)
        body = self._me()
        self.assertEqual(body["state"], "active")
        self.assertEqual(body["planName"], "Normal")
        self.assertEqual(body["daysLeft"], 30)

    def test_an_expired_plan_blocks_editing_a_tournament_but_not_cancelling_it(self):
        """PUT is refused for a draft and a published tournament; the run of it stays open"""
        self._checkout(GOLD)
        self._notify(self.gateway.pay(0))
        company_id = self._give_a_store()
        created = self.client.post(
            "/organizers/me/tournaments",
            json=tournament_payload(company_id, entryFee=0),
            headers=self.headers,
        )
        self.assertEqual(created.status_code, 201, created.text)
        tournament_id = created.json()["id"]
        self.addCleanup(purge_tournament, tournament_id)
        url = f"/organizers/me/tournaments/{tournament_id}"
        edit = {"name": "E2E torneio editado"}

        self.assertEqual(self.client.put(url, json=edit, headers=self.headers).status_code, 200)
        self.assertEqual(
            self.client.post(f"{url}/publish", headers=self.headers).status_code, 200
        )

        self._move_expiry(timedelta(days=-1))

        for kind in ("published", "draft"):
            with self.subTest(tournament=kind):
                blocked = self.client.put(url, json=edit, headers=self.headers)

                self.assertEqual(blocked.status_code, 403, blocked.text)
                self.assertEqual(blocked.json()["resultData"]["description"], INACTIVE_MESSAGE)
                self.assertEqual(
                    blocked.json()["resultData"]["reason"], "subscription_inactive"
                )

                if kind == "published":
                    sql(
                        "UPDATE tournament SET status = 'draft' WHERE id = %(id)s",
                        {"id": tournament_id},
                    )

        self.assertEqual(self.client.get(url, headers=self.headers).status_code, 200)
        cancelled = self.client.delete(url, headers=self.headers)
        self.assertEqual(cancelled.status_code, 204, cancelled.text)
