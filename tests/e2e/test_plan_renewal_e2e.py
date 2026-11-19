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
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from application.domain.models.plan import Plan
from application.domain.models.subscription_checkout import SubscriptionCheckout
from infrastructure.clients.mercado_pago_client import MercadoPagoClient
from infrastructure.repositories.subscription_checkouts_repository import (
    SubscriptionCheckoutsRepository,
)
from infrastructure.repositories.subscriptions_repository import SubscriptionsRepository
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
NEIGHBOUR = "e2e-bp69-neighbour@example.com"
NORMAL = 2
GOLD = 3
TRIAL = 1
CHECKOUT_CHANGELOG = (
    Path(__file__).resolve().parents[2]
    / "src/infrastructure/db/migrations/changelogs/036-subscription-checkout.xml"
)
INACTIVE_MESSAGE = "Seu plano venceu. Renove para criar e editar torneios e lojas."
PENDING_MESSAGE = "Seu plano ainda não foi pago. Pague para criar e editar torneios e lojas."
NO_PLAN_MESSAGE = "Você ainda não tem um plano. Escolha um plano para criar torneios e lojas."
THREADS = 8
ROUNDS = 3
PNG = b"\x89PNG\r\n\x1a\n"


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
        """Remove what the suite created: checkouts, plan, store, address and accounts."""
        owner = (
            "(SELECT o.id FROM organizer o JOIN users u ON u.id = o.user_id "
            "WHERE u.email = %(email)s)"
        )
        for email in (EMAIL, NEIGHBOUR):
            params = {"email": email}
            sql(f"DELETE FROM subscription_checkout WHERE organizer_id IN {owner}", params)
            sql(f"DELETE FROM subscription WHERE organizer_id IN {owner}", params)
            sql(
                "DELETE FROM audit_entry WHERE user_id IN "
                "(SELECT id FROM users WHERE email = %(email)s)",
                params,
            )
            sql(
                f"DELETE FROM company WHERE organizer_id IN {owner} AND name LIKE 'E2E loja %%'",
                params,
            )
            purge_account(email)
        sql("DELETE FROM address WHERE street = 'E2E rua do plano'")

    @staticmethod
    def _neighbour() -> dict:
        """Another organizer with a pending Gold plan due in 10 days.

        Nothing done to the organizer of the suite may touch it.
        """
        sql(
            """
            INSERT INTO users (name, email, phone, status, password)
            VALUES ('E2E vizinho', %(email)s, '11999990002', TRUE, 'not-a-usable-hash')
            """,
            {"email": NEIGHBOUR},
        )
        sql(
            """
            INSERT INTO organizer (user_id, name, email)
            SELECT id, 'E2E vizinho', email FROM users WHERE email = %(email)s
            """,
            {"email": NEIGHBOUR},
        )
        moment = datetime_utils.now()

        return sql(
            """
            INSERT INTO subscription (organizer_id, plan_id, status, started_at, expires_at,
                                      created_at)
            SELECT o.id, %(plan)s, 'pending', %(at)s, %(due)s, %(at)s
            FROM organizer o JOIN users u ON u.id = o.user_id WHERE u.email = %(email)s
            RETURNING *
            """,
            {"plan": GOLD, "at": moment, "due": moment + timedelta(days=10), "email": NEIGHBOUR},
            fetch="one",
        )

    @staticmethod
    def _stored(subscription_id: int) -> dict:
        """A row of subscription by its id."""
        return sql(
            "SELECT * FROM subscription WHERE id = %(id)s", {"id": subscription_id}, fetch="one"
        )

    def _me(self) -> dict:
        """The plan as the screen reads it."""
        response = self.client.get("/subscriptions/me", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)

        return response.json()

    def _checkout(self, plan_id: int, client: TestClient = None):
        """Ask for a checkout of this plan."""
        return (client or self.client).post(
            "/subscriptions", json={"planId": plan_id}, headers=self.headers
        )

    def _in_parallel(self, work: list) -> list:
        """Run the calls at the same instant, each on a client of its own, and collect the answers.

        Args:
            work (list): callables that take the TestClient they must use
        Returns:
            list: what each one answered, in the order given
        """
        barrier = threading.Barrier(len(work))
        answers = [None] * len(work)

        def run(index: int) -> None:
            client = TestClient(app)
            barrier.wait(timeout=30)
            answers[index] = work[index](client)

        threads = [threading.Thread(target=run, args=(index,)) for index in range(len(work))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=120)

        return answers

    def _notify(self, payment_id: str, client: TestClient = None):
        """Post the signed notification the gateway sends for a payment (no store: a plan)."""
        request_id = f"e2e-{payment_id}"
        ts = "1704908010"
        manifest = f"id:{payment_id};request-id:{request_id};ts:{ts};"
        digest = hmac.new(
            E2E_WEBHOOK_SECRET.encode(), manifest.encode(), hashlib.sha256
        ).hexdigest()

        return (client or self.client).post(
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

    def test_an_expired_plan_blocks_undoing_an_edit_of_the_store(self):
        """Undoing writes the store back, so it is refused like the edit itself"""
        self._checkout(NORMAL)
        self._notify(self.gateway.pay(0))
        company_id = self._give_a_store()
        edited = self.client.put(
            f"/companies/{company_id}", json={"name": "E2E loja renomeada"}, headers=self.headers
        )
        self.assertEqual(edited.status_code, 200, edited.text)
        entry_id = sql(
            "SELECT max(id) AS id FROM audit_entry WHERE entity_id = %(id)s AND field = 'name'",
            {"id": company_id},
            fetch="one",
        )["id"]
        self._move_expiry(timedelta(days=-1))

        undone = self.client.post(f"/organizers/me/audit/{entry_id}/undo", headers=self.headers)

        self.assertEqual(undone.status_code, 403, undone.text)
        self.assertEqual(undone.json()["resultData"]["reason"], "subscription_inactive")
        self.assertEqual(
            sql("SELECT name FROM company WHERE id = %(id)s", {"id": company_id}, fetch="one")[
                "name"
            ],
            "E2E loja renomeada",
        )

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

    def test_payments_applied_at_the_same_time_all_count(self):
        """8 checkouts paid at once, each notified twice: +240 days and 8 paid_at, 3 rounds"""
        self._checkout(NORMAL)
        self._notify(self.gateway.pay(0))
        self._move_expiry(timedelta(days=2))
        expected = self._subscription()["expires_at"]
        # Every checkout is opened while the plan is still open to renewal: once a round is
        # paid, the plan is in order for months and a new checkout is refused.
        for _ in range(ROUNDS * THREADS):
            self.assertEqual(self._checkout(NORMAL).status_code, 201)

        for round_number in range(ROUNDS):
            payments = [
                self.gateway.pay(1 + round_number * THREADS + index) for index in range(THREADS)
            ]

            answers = self._in_parallel(
                [lambda client, pid=pid: self._notify(pid, client) for pid in payments * 2]
            )
            expected += timedelta(days=30 * THREADS)

            with self.subTest(round=round_number):
                self.assertEqual({answer.status_code for answer in answers}, {200})
                self.assertEqual(self._subscription()["expires_at"], expected)
                self.assertEqual(
                    sum(1 for row in self._checkouts() if row["paid_at"] is not None),
                    1 + (round_number + 1) * THREADS,
                )

    def test_paying_a_plan_touches_no_other_organizer(self):
        """The payment of one organizer leaves the plan of another exactly as it was"""
        neighbour = self._neighbour()
        self._checkout(NORMAL)

        self.assertEqual(self._notify(self.gateway.pay(0)).status_code, 200)

        self.assertEqual(self._me()["state"], "active")
        self.assertEqual(self._stored(neighbour["id"]), neighbour)

    def test_taking_the_free_plan_touches_no_other_organizer(self):
        """The free trial of one pending plan leaves another pending plan exactly as it was"""
        neighbour = self._neighbour()
        self.assertEqual(self._checkout(NORMAL).status_code, 201)

        self.assertEqual(self._checkout(TRIAL).status_code, 201)

        self.assertEqual(self._me()["planName"], "Teste grátis")
        self.assertEqual(self._stored(neighbour["id"]), neighbour)

    def test_paying_a_pending_plan_counts_from_now_even_with_a_due_date_ahead(self):
        """Only a plan in use keeps its days: a pending one due in 10 days gets now + 30"""
        self._checkout(NORMAL)
        self._move_expiry(timedelta(days=10))
        before = datetime_utils.now()

        self._notify(self.gateway.pay(0))

        gained = self._subscription()["expires_at"] - before
        self.assertGreaterEqual(gained, timedelta(days=30) - timedelta(seconds=5))
        self.assertLessEqual(gained, timedelta(days=30) + timedelta(seconds=30))

    def test_two_payments_applied_one_after_the_other_add_up(self):
        """Not a matter of luck: the second one counts from where the first one left the plan"""
        self._checkout(NORMAL)
        self._notify(self.gateway.pay(0))
        self._move_expiry(timedelta(days=2))
        stale = self._subscription()
        subscriptions = SubscriptionsRepository()
        checkouts = SubscriptionCheckoutsRepository()
        plan = Plan(id=NORMAL, name="Normal", price=4990, billing_period="monthly")
        moment = datetime_utils.now()

        for index in (1, 2):
            checkouts.create(
                SubscriptionCheckout(
                    organizer_id=self.organizer_id,
                    plan=plan,
                    reference=f"e2e-bp69-stale-{index}",
                    amount_cents=4990,
                    created_at=moment,
                )
            )
        ids = [checkouts.get_by_reference(f"e2e-bp69-stale-{index}").id for index in (1, 2)]

        for index, checkout_id in enumerate(ids):
            subscriptions.apply_payment(
                subscription_id=stale["id"],
                plan_id=NORMAL,
                checkout_id=checkout_id,
                payment_id=f"stale-{index}",
                paid_at=moment,
            )

        self.assertEqual(
            self._subscription()["expires_at"], stale["expires_at"] + timedelta(days=60)
        )

    def test_a_plan_already_expired_counts_the_simultaneous_payments_from_now(self):
        """Nothing to keep: the first one starts from the moment, the others add to it"""
        self._checkout(NORMAL)
        self._notify(self.gateway.pay(0))
        self._move_expiry(timedelta(days=-3))
        payments = []
        for index in range(1, 5):
            self._checkout(NORMAL)
            payments.append(self.gateway.pay(index))
        before = datetime_utils.now()

        self._in_parallel([lambda client, pid=pid: self._notify(pid, client) for pid in payments])

        gained = self._subscription()["expires_at"] - before
        self.assertGreaterEqual(gained, timedelta(days=120) - timedelta(seconds=5))
        self.assertLessEqual(gained, timedelta(days=120) + timedelta(seconds=30))

    def test_first_checkouts_at_the_same_time_all_open_with_a_single_subscription(self):
        """8 paid plans at once for an organizer with no plan: 201 each, one row, 8 checkouts"""
        answers = self._in_parallel(
            [lambda client: self._checkout(NORMAL, client) for _ in range(THREADS)]
        )

        self.assertEqual([answer.status_code for answer in answers], [201] * THREADS)
        self.assertEqual(
            sql(
                "SELECT count(*) AS n FROM subscription WHERE organizer_id = %(id)s",
                {"id": self.organizer_id},
                fetch="one",
            )["n"],
            1,
        )
        self.assertEqual(len(self._checkouts()), THREADS)
        self.assertEqual(self._me()["state"], "pending")

    def test_the_free_plan_asked_at_the_same_time_is_given_once(self):
        """4 at once with no plan: one 201 and three 409, never a 500

        Who lost the race for the row is told trial_used; who only got there after the
        winner had committed finds a plan in order and is told subscription_active, the
        rule that comes first. Either way the free plan was given once.
        """
        answers = self._in_parallel([lambda client: self._checkout(TRIAL, client)] * 4)
        codes = sorted(answer.status_code for answer in answers)

        self.assertEqual(codes, [201, 409, 409, 409])
        for answer in answers:
            if answer.status_code == 409:
                self.assertIn(
                    answer.json()["resultData"]["reason"], {"trial_used", "subscription_active"}
                )
        self.assertEqual(self._me()["state"], "active")

    def test_the_free_plan_asked_at_the_same_time_on_a_pending_plan_is_given_once(self):
        """The same, with the row already there: the update is guarded by the pending status"""
        self.assertEqual(self._checkout(NORMAL).status_code, 201)

        answers = self._in_parallel([lambda client: self._checkout(TRIAL, client)] * 4)

        self.assertEqual(sorted(answer.status_code for answer in answers), [201, 409, 409, 409])
        self.assertEqual(self._me()["planName"], "Teste grátis")

    def test_whoever_only_opened_a_checkout_can_still_take_the_free_plan(self):
        """pending is never paid: the free plan turns the row into an active one for 30 days"""
        self.assertEqual(self._checkout(NORMAL).status_code, 201)
        self.assertEqual(self._me()["state"], "pending")

        response = self._checkout(TRIAL)

        self.assertEqual(response.status_code, 201, response.text)
        self.assertIsNone(response.json()["checkoutUrl"])
        body = self._me()
        self.assertEqual(body["state"], "active")
        self.assertEqual(body["planName"], "Teste grátis")
        self.assertEqual(body["daysLeft"], 30)
        stored = self._subscription()
        self.assertEqual(stored["expires_at"], stored["started_at"] + timedelta(days=30))

    def test_a_plan_that_was_paid_cannot_go_back_to_the_free_one(self):
        """Expired after a payment is a used plan: 409 trial_used"""
        self._checkout(NORMAL)
        self._notify(self.gateway.pay(0))
        self._move_expiry(timedelta(days=-1))

        response = self._checkout(TRIAL)

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["resultData"]["reason"], "trial_used")

    def test_the_link_of_the_plan_checkout_asks_for_7_days_of_validity(self):
        """The preference carries an expiry 7 days ahead, in the zone of the platform"""
        self.assertEqual(self._checkout(NORMAL).status_code, 201)

        expires_at = self.gateway.preferences[0]["expires_at"]

        self.assertIsNotNone(expires_at.tzinfo)
        gap = expires_at.replace(tzinfo=None) - datetime_utils.now()
        self.assertLess(abs(gap - timedelta(days=7)), timedelta(minutes=1))
        self.assertIsInstance(expires_at, datetime)

    def test_the_block_says_what_to_do_in_each_state_of_the_plan(self):
        """No plan: choose one. Never paid: pay. Expired: renew. All 403 subscription_inactive"""
        company_id = self._give_a_store()
        url = f"/companies/{company_id}"

        def edit():
            return self.client.put(url, json={"name": "E2E loja do plano"}, headers=self.headers)

        none = edit()
        self.assertEqual(none.status_code, 403, none.text)
        self.assertEqual(none.json()["resultData"]["description"], NO_PLAN_MESSAGE)

        self._checkout(NORMAL)
        pending = edit()
        self.assertEqual(pending.status_code, 403, pending.text)
        self.assertEqual(pending.json()["resultData"]["description"], PENDING_MESSAGE)

        self._notify(self.gateway.pay(0))
        self.assertEqual(edit().status_code, 200)
        self._move_expiry(timedelta(days=-1))
        expired = edit()
        self.assertEqual(expired.status_code, 403)
        self.assertEqual(expired.json()["resultData"]["description"], INACTIVE_MESSAGE)
        for answer in (none, pending, expired):
            self.assertEqual(answer.json()["resultData"]["reason"], "subscription_inactive")

    def test_the_pictures_are_blocked_with_an_unusable_plan_and_the_store_connection_is_not(self):
        """PUT image of a store and of a tournament: 403; connecting Mercado Pago is not an edit"""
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
        files = {"file": ("arte.png", PNG, "image/png")}
        urls = (
            f"/organizers/me/companies/{company_id}/image",
            f"/organizers/me/tournaments/{tournament_id}/image",
        )

        self._move_expiry(timedelta(days=-1))

        for url in urls:
            with self.subTest(url=url):
                blocked = self.client.put(url, files=files, headers=self.headers)

                self.assertEqual(blocked.status_code, 403, blocked.text)
                self.assertEqual(blocked.json()["resultData"]["reason"], "subscription_inactive")

        status = self.client.get(
            f"/organizers/me/companies/{company_id}/mercado-pago", headers=self.headers
        )
        self.assertEqual(status.status_code, 200, status.text)
