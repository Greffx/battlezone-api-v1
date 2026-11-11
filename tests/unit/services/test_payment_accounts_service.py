"""
@module: test_payment_accounts_service
"""

from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

import jwt
import requests

from application.domain.models.address import Address
from application.domain.models.company import Company
from application.domain.models.organizer import Organizer
from application.domain.models.payment_account import PaymentAccount
from application.services.payment_accounts_service import (
    PAYMENT_ACCOUNT_MISSING_REASON,
    PaymentAccountsService,
)
from utils.datetime_utils import now
from utils.exceptions.common_exceptions import (
    ConflictException,
    ExternalServiceException,
    NotFoundException,
    UnauthorizedException,
)

SECRET = "unit-test-jwt-secret-of-at-least-32-bytes"
ORGANIZER = Organizer(id=7, user_id=1, name="Matheus", email="matheus@example.com")
TOKENS = {
    "access_token": "APP_USR-new",
    "refresh_token": "TG-new",
    "expires_in": 15552000,
    "user_id": 123456,
}


def _company(**overrides) -> Company:
    """Build the store of the logged-in organizer."""
    data = {
        "id": 10,
        "organizer_id": 7,
        "name": "Loja Ferro",
        "cnpj": "12345678000199",
        "address": Address(
            street="Av Ipiranga 100", city="Porto Alegre", state="RS", zip_code="90160091"
        ),
    }
    data.update(overrides)
    return Company(**data)


def _account(**overrides) -> PaymentAccount:
    """Build a connected account whose token is far from expiring."""
    data = {
        "id": 1,
        "company_id": 10,
        "mp_user_id": 123456,
        "access_token": "APP_USR-old",
        "refresh_token": "TG-old",
        "expires_at": now() + timedelta(days=90),
        "created_at": now(),
        "updated_at": now(),
    }
    data.update(overrides)
    return PaymentAccount(**data)


def _state(**overrides) -> str:
    """Build the OAuth state the connect route hands out."""
    claims = {
        "company_id": 10,
        "organizer_id": 7,
        "purpose": "mp_oauth",
        "exp": datetime.now(timezone.utc) + timedelta(minutes=10),
    }
    claims.update(overrides)
    return jwt.encode(claims, SECRET, algorithm="HS256")


def _http_error() -> requests.HTTPError:
    """A refusal of the gateway, with its response."""
    response = MagicMock()
    response.status_code = 400
    return requests.HTTPError("400", response=response)


@patch("application.services.payment_accounts_service.ApiConfig")
class TestPaymentAccountsService(TestCase):
    """Test PaymentAccountsService class"""

    def setUp(self):
        self.repo = MagicMock()
        self.companies_repo = MagicMock()
        self.client = MagicMock()

        self.companies_repo.get_by_id.return_value = _company()
        self.repo.get_by_company_id.return_value = _account()
        self.repo.update_tokens.side_effect = lambda account: account
        self.client.exchange_code.return_value = TOKENS
        self.client.refresh_token.return_value = TOKENS

        self.sut = PaymentAccountsService(
            repo=self.repo, companies_repo=self.companies_repo, mercado_pago_client=self.client
        )

    @staticmethod
    def _config(config):
        """Fill the configuration the service reads."""
        config.jwt_secret_key.return_value = SECRET
        config.mercado_pago_client_id.return_value = "client-1"
        config.mercado_pago_oauth_redirect_url.return_value = "https://api.test/callback"

    def test_get_account_of_own_store(self, unused_config):
        """The organizer reads the account of their own store"""
        result = self.sut.get_account(ORGANIZER, company_id=10)

        self.assertIs(result, self.repo.get_by_company_id.return_value)
        self.repo.get_by_company_id.assert_called_once_with(company_id=10)

    def test_get_account_of_another_organizer_is_not_found(self, unused_config):
        """A store of somebody else answers 404, not 403"""
        self.companies_repo.get_by_id.return_value = _company(organizer_id=99)

        with self.assertRaises(NotFoundException):
            self.sut.get_account(ORGANIZER, company_id=10)

        self.repo.get_by_company_id.assert_not_called()

    def test_authorization_url_carries_a_signed_state(self, config):
        """The url has every parameter and a state valid for the store and organizer"""
        self._config(config)

        url = self.sut.authorization_url(ORGANIZER, company_id=10)

        parsed = urlparse(url)
        query = {key: values[0] for key, values in parse_qs(parsed.query).items()}
        self.assertEqual(
            f"{parsed.scheme}://{parsed.netloc}{parsed.path}",
            "https://auth.mercadopago.com.br/authorization",
        )
        self.assertEqual(query["client_id"], "client-1")
        self.assertEqual(query["response_type"], "code")
        self.assertEqual(query["platform_id"], "mp")
        self.assertEqual(query["redirect_uri"], "https://api.test/callback")

        claims = jwt.decode(query["state"], SECRET, algorithms=["HS256"])
        self.assertEqual(claims["company_id"], 10)
        self.assertEqual(claims["organizer_id"], 7)
        self.assertEqual(claims["purpose"], "mp_oauth")
        lifetime = claims["exp"] - datetime.now(timezone.utc).timestamp()
        self.assertTrue(9 * 60 < lifetime <= 10 * 60)

    def test_authorization_url_of_another_organizer_is_not_found(self, config):
        """No state is handed out for a store of somebody else"""
        self._config(config)
        self.companies_repo.get_by_id.return_value = None

        with self.assertRaises(NotFoundException):
            self.sut.authorization_url(ORGANIZER, company_id=10)

    def test_connect_stores_the_account(self, config):
        """A good state and code store the tokens of the store"""
        self._config(config)

        company_id = self.sut.connect(code="TG-code", state=_state())

        self.assertEqual(company_id, 10)
        self.client.exchange_code.assert_called_once_with(code="TG-code")
        saved = self.repo.save.call_args.args[0]
        self.assertEqual(saved.company_id, 10)
        self.assertEqual(saved.mp_user_id, 123456)
        self.assertEqual(saved.access_token, "APP_USR-new")
        self.assertEqual(saved.refresh_token, "TG-new")
        self.assertAlmostEqual(
            (saved.expires_at - saved.created_at).total_seconds(), 15552000, delta=1
        )

    def test_connect_refuses_a_missing_code_or_state(self, config):
        """A denied authorization comes back with no code"""
        self._config(config)

        for code, state in ((None, _state()), ("TG-code", None)):
            with self.subTest(code=code, state=state):
                with self.assertRaises(UnauthorizedException):
                    self.sut.connect(code=code, state=state)

        self.client.exchange_code.assert_not_called()

    def test_connect_refuses_a_bad_state(self, config):
        """Expired, forged or other-purpose states are all refused"""
        self._config(config)
        forged = jwt.encode({"company_id": 10, "organizer_id": 7, "purpose": "mp_oauth"},
                            "another-unit-test-secret-of-32-bytes-or-more", algorithm="HS256")

        for state in (
            _state(exp=datetime.now(timezone.utc) - timedelta(seconds=1)),
            forged,
            _state(purpose="login"),
            "not-a-jwt",
        ):
            with self.subTest(state=state):
                with self.assertRaises(UnauthorizedException):
                    self.sut.connect(code="TG-code", state=state)

        self.client.exchange_code.assert_not_called()
        self.repo.save.assert_not_called()

    def test_connect_refuses_a_store_the_organizer_does_not_own(self, config):
        """The organizer of the state has to own the store"""
        self._config(config)
        self.companies_repo.get_by_id.return_value = _company(organizer_id=99)

        with self.assertRaises(NotFoundException):
            self.sut.connect(code="TG-code", state=_state())

        self.client.exchange_code.assert_not_called()

    def test_connect_refused_code(self, config):
        """A code the gateway refuses is unauthorized"""
        self._config(config)
        self.client.exchange_code.side_effect = _http_error()

        with self.assertRaises(UnauthorizedException):
            self.sut.connect(code="TG-code", state=_state())

        self.repo.save.assert_not_called()

    def test_connect_gateway_unavailable(self, config):
        """A gateway outage is a 503"""
        self._config(config)
        self.client.exchange_code.side_effect = requests.ConnectionError("down")

        with self.assertRaises(ExternalServiceException):
            self.sut.connect(code="TG-code", state=_state())

        self.repo.save.assert_not_called()

    def test_require_account_without_one(self, unused_config):
        """A store that never connected is refused with the stable reason"""
        self.repo.get_by_company_id.return_value = None

        with self.assertRaises(ConflictException) as refusal:
            self.sut.require_account(company_id=10)

        self.assertEqual(refusal.exception.reason, PAYMENT_ACCOUNT_MISSING_REASON)

    def test_require_account_with_one(self, unused_config):
        """A connected store passes"""
        self.sut.require_account(company_id=10)

    def test_require_access_token_far_from_expiring(self, unused_config):
        """A token with more than seven days left is used as it is"""
        self.assertEqual(self.sut.require_access_token(company_id=10), "APP_USR-old")
        self.client.refresh_token.assert_not_called()

    def test_require_access_token_renews_inside_seven_days(self, unused_config):
        """A token expiring within seven days is renewed and stored first"""
        self.repo.get_by_company_id.return_value = _account(
            expires_at=now() + timedelta(days=6)
        )

        self.assertEqual(self.sut.require_access_token(company_id=10), "APP_USR-new")

        self.client.refresh_token.assert_called_once_with(refresh_token="TG-old")
        renewed = self.repo.update_tokens.call_args.args[0]
        self.assertEqual(renewed.refresh_token, "TG-new")
        self.assertGreater(renewed.expires_at, now() + timedelta(days=170))

    def test_require_access_token_without_an_account(self, unused_config):
        """No account is the same 409 as everywhere else"""
        self.repo.get_by_company_id.return_value = None

        with self.assertRaises(ConflictException) as refusal:
            self.sut.require_access_token(company_id=10)

        self.assertEqual(refusal.exception.reason, PAYMENT_ACCOUNT_MISSING_REASON)

    def test_require_access_token_renewal_refused(self, unused_config):
        """A refused renewal reads as a store with no account"""
        self.repo.get_by_company_id.return_value = _account(expires_at=now())
        self.client.refresh_token.side_effect = _http_error()

        with self.assertRaises(ConflictException) as refusal:
            self.sut.require_access_token(company_id=10)

        self.assertEqual(refusal.exception.reason, PAYMENT_ACCOUNT_MISSING_REASON)
        self.repo.update_tokens.assert_not_called()

    def test_require_access_token_renewal_gateway_down(self, unused_config):
        """A gateway outage during the renewal is a 503"""
        self.repo.get_by_company_id.return_value = _account(expires_at=now())
        self.client.refresh_token.side_effect = requests.ConnectionError("down")

        with self.assertRaises(ExternalServiceException):
            self.sut.require_access_token(company_id=10)

    def test_refund_success(self, unused_config):
        """A refund the gateway takes answers True"""
        self.assertTrue(
            self.sut.refund(company_id=10, payment_id="123", idempotency_key="ref-1")
        )
        self.client.refund_payment.assert_called_once_with(
            access_token="APP_USR-old", payment_id="123", idempotency_key="ref-1"
        )

    def test_refund_refused_answers_false(self, unused_config):
        """A refund the gateway refuses, such as no balance, answers False"""
        self.client.refund_payment.side_effect = _http_error()

        self.assertFalse(
            self.sut.refund(company_id=10, payment_id="123", idempotency_key="ref-1")
        )

    def test_refund_refused_logs_the_gateway_answer(self, unused_config):
        """The body of a refusal is logged, cut to 500 characters"""
        error = _http_error()
        error.response.text = '{"message":"Unauthorized use of live credentials"}' + "x" * 600
        self.client.refund_payment.side_effect = error

        with self.assertLogs("application.services.payment_accounts_service", "ERROR") as logs:
            self.sut.refund(company_id=10, payment_id="123", idempotency_key="ref-1")

        self.assertIn("Unauthorized use of live credentials", logs.output[0])
        self.assertIn("x" * 449, logs.output[0])
        self.assertNotIn("x" * 451, logs.output[0])

    def test_refund_refused_by_a_real_answer_logs_only_the_cut_body(self, unused_config):
        """A real 400 is falsy, its body is cut at exactly 500 characters, and
        neither the token nor the idempotency key of the request is logged"""
        request = requests.Request(
            "POST",
            "https://api.mercadopago.com/v1/payments/123/refunds",
            headers={"Authorization": "Bearer APP_USR-old", "X-Idempotency-Key": "ref-1"},
        ).prepare()
        response = requests.Response()
        response.status_code = 400
        response.encoding = "utf-8"
        response.url = request.url
        response.request = request
        body = '{"message":"insufficient balance"}' + "y" * 600
        response._content = body.encode()  # pylint: disable=protected-access
        self.assertFalse(response)
        error = requests.HTTPError("400 Client Error", response=response)
        self.client.refund_payment.side_effect = error

        with self.assertLogs("application.services.payment_accounts_service", "ERROR") as logs:
            self.assertFalse(
                self.sut.refund(company_id=10, payment_id="123", idempotency_key="ref-1")
            )

        message = logs.records[0].getMessage()
        self.assertEqual(
            message,
            "Refund of payment 123 of company 10 failed: 400 Client Error"
            f" - gateway answered: {body[:500]}",
        )
        self.assertNotIn("APP_USR-old", message)
        self.assertNotIn("ref-1", message)

    def test_refund_failure_without_response_logs_as_before(self, unused_config):
        """A failure that is not a gateway answer logs only the error"""
        self.client.refund_payment.side_effect = requests.ConnectionError("down")

        with self.assertLogs("application.services.payment_accounts_service", "ERROR") as logs:
            self.assertFalse(
                self.sut.refund(company_id=10, payment_id="123", idempotency_key="ref-1")
            )

        self.assertTrue(logs.output[0].endswith("failed: down"))

    def test_a_failed_refund_ends_the_open_transaction_before_answering(self, unused_config):
        """The caller writes the failed mark right after, on the same connection: a failed read
        of the account must not leave it aborted. A refund that worked touches nothing"""
        self.client.refund_payment.side_effect = requests.ConnectionError("down")

        self.assertFalse(
            self.sut.refund(company_id=10, payment_id="123", idempotency_key="ref-1")
        )
        self.repo.release.assert_called_once()

        self.repo.release.reset_mock()
        self.client.refund_payment.side_effect = None
        self.assertTrue(
            self.sut.refund(company_id=10, payment_id="123", idempotency_key="ref-1")
        )
        self.repo.release.assert_not_called()

    def test_refund_without_an_account_answers_false(self, unused_config):
        """No usable token is a failed refund, never an exception"""
        self.repo.get_by_company_id.return_value = None

        self.assertFalse(
            self.sut.refund(company_id=10, payment_id="123", idempotency_key="ref-1")
        )
        self.client.refund_payment.assert_not_called()
