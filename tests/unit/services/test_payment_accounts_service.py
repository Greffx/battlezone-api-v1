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
from application.domain.enums.notification_type import NotificationType
from application.services.payment_accounts_service import (
    PAYMENT_ACCOUNT_DISCONNECTED_REASON,
    PAYMENT_ACCOUNT_MISSING_REASON,
    PaymentAccountsService,
)
from utils.datetime_utils import now
from utils.exceptions.common_exceptions import (
    ConflictException,
    ExternalServiceException,
    NotFoundException,
    RepositoryException,
    UnauthorizedException,
)

PLAYER_MESSAGE = (
    "O pagamento online desta loja está indisponível no momento. "
    "Tente mais tarde ou fale com o organizador."
)
ORGANIZER_MESSAGE = "A conexão da loja com o Mercado Pago caiu. Reconecte em Minhas lojas."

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


def _http_error(status: int = 400) -> requests.HTTPError:
    """A refusal of the gateway, with its response."""
    response = MagicMock()
    response.status_code = status
    return requests.HTTPError("400", response=response)


@patch("application.services.payment_accounts_service.ApiConfig")
class TestPaymentAccountsService(TestCase):
    """Test PaymentAccountsService class"""

    def setUp(self):
        self.repo = MagicMock()
        self.companies_repo = MagicMock()
        self.client = MagicMock()
        self.organizers_repo = MagicMock()
        self.notifications = MagicMock()
        self.resend = MagicMock()

        self.companies_repo.get_by_id.return_value = _company()
        self.organizers_repo.get_by_id.return_value = ORGANIZER
        self.repo.mark_reconnect_required.return_value = True
        self.repo.get_by_company_id.return_value = _account()
        self.repo.update_tokens.side_effect = lambda account: account
        self.client.exchange_code.return_value = TOKENS
        self.client.refresh_token.return_value = TOKENS
        sleeper = patch("application.services.payment_accounts_service.time.sleep")
        self.sleep = sleeper.start()
        self.addCleanup(sleeper.stop)

        self.sut = PaymentAccountsService(
            repo=self.repo,
            companies_repo=self.companies_repo,
            mercado_pago_client=self.client,
            organizers_repo=self.organizers_repo,
            notifications_service=self.notifications,
            resend_client=self.resend,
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
        self.assertEqual(
            refusal.exception.error_message, "This store has no Mercado Pago account connected."
        )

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
        self.assertEqual(refusal.exception.error_message, PLAYER_MESSAGE)
        self.repo.mark_reconnect_required.assert_not_called()

    def test_require_access_token_renewal_refused(self, unused_config):
        """A refused renewal marks the connection as lost and refuses as disconnected"""
        self.repo.get_by_company_id.return_value = _account(expires_at=now())
        self.client.refresh_token.side_effect = _http_error()

        with self.assertRaises(ConflictException) as refusal:
            self.sut.require_access_token(company_id=10)

        self.assertEqual(refusal.exception.reason, PAYMENT_ACCOUNT_DISCONNECTED_REASON)
        self.assertEqual(refusal.exception.error_message, PLAYER_MESSAGE)
        self.repo.mark_reconnect_required.assert_called_once_with(
            company_id=10, access_token="APP_USR-old"
        )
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

    def test_require_account_with_a_lost_connection_speaks_to_the_organizer(self, unused_config):
        """The organizer who creates or publishes a paid tournament reads to reconnect"""
        self.repo.get_by_company_id.return_value = _account(reconnect_required_at=now())

        with self.assertRaises(ConflictException) as refusal:
            self.sut.require_account(company_id=10)

        self.assertEqual(refusal.exception.reason, PAYMENT_ACCOUNT_DISCONNECTED_REASON)
        self.assertEqual(refusal.exception.error_message, ORGANIZER_MESSAGE)

    def test_require_account_for_player_says_the_same_for_both_refusals(self, unused_config):
        """The player reads one sentence, with the reason that tells the two apart"""
        cases = (
            (None, PAYMENT_ACCOUNT_MISSING_REASON),
            (_account(reconnect_required_at=now()), PAYMENT_ACCOUNT_DISCONNECTED_REASON),
        )

        for account, reason in cases:
            with self.subTest(reason=reason):
                self.repo.get_by_company_id.return_value = account

                with self.assertRaises(ConflictException) as refusal:
                    self.sut.require_account_for_player(company_id=10)

                self.assertEqual(refusal.exception.reason, reason)
                self.assertEqual(refusal.exception.error_message, PLAYER_MESSAGE)

        self.client.refresh_token.assert_not_called()

    def test_require_account_for_player_passes_a_good_connection(self, unused_config):
        """A connected store that never fell is not refused, and the gateway is not asked"""
        self.sut.require_account_for_player(company_id=10)

        self.client.refresh_token.assert_not_called()

    def test_a_lost_connection_is_never_used(self, unused_config):
        """The token is not read, renewed or sent: the gateway is not called at all"""
        self.repo.get_by_company_id.return_value = _account(
            expires_at=now(), reconnect_required_at=now()
        )

        with self.assertRaises(ConflictException) as refusal:
            self.sut.require_access_token(company_id=10)

        self.assertEqual(refusal.exception.reason, PAYMENT_ACCOUNT_DISCONNECTED_REASON)
        self.assertEqual(refusal.exception.error_message, PLAYER_MESSAGE)
        self.client.refresh_token.assert_not_called()
        self.repo.mark_reconnect_required.assert_not_called()

    def test_a_refused_renewal_tells_the_organizer_in_the_bell_and_by_email(self, unused_config):
        """Once the mark is made: the bell with its link, and the email with the store name"""
        self.repo.get_by_company_id.return_value = _account(expires_at=now())
        self.client.refresh_token.side_effect = _http_error()

        with self.assertRaises(ConflictException):
            self.sut.require_access_token(company_id=10)

        self.notifications.notify.assert_called_once_with(
            user_id=1,
            notification_type=NotificationType.PAYMENT_CONNECTION_LOST,
            title="Conexão com o Mercado Pago perdida",
            body=(
                "A conexão da loja Loja Ferro com o Mercado Pago caiu. "
                "Os jogadores não conseguem pagar a inscrição até você reconectar."
            ),
            link="/organizador/lojas",
        )
        self.resend.send_payment_connection_lost_email.assert_called_once_with(
            email="matheus@example.com", organizer_name="Matheus", company_name="Loja Ferro"
        )

    def test_the_organizer_is_told_once_per_drop(self, unused_config):
        """A store already marked is marked again for nothing, and told again for nothing"""
        self.repo.mark_reconnect_required.return_value = False
        self.repo.get_by_company_id.return_value = _account(expires_at=now())
        self.client.refresh_token.side_effect = _http_error()

        with self.assertRaises(ConflictException):
            self.sut.require_access_token(company_id=10)

        self.repo.mark_reconnect_required.assert_called_once_with(
            company_id=10, access_token="APP_USR-old"
        )
        self.notifications.notify.assert_not_called()
        self.resend.send_payment_connection_lost_email.assert_not_called()

    def test_a_failing_notice_does_not_undo_the_mark_or_the_other_notice(self, unused_config):
        """The bell failing leaves the email going out; neither changes what the player reads"""
        self.repo.get_by_company_id.return_value = _account(expires_at=now())
        self.client.refresh_token.side_effect = _http_error()
        self.notifications.notify.side_effect = RuntimeError("bell down")
        self.resend.send_payment_connection_lost_email.side_effect = RuntimeError("mail down")

        with self.assertLogs("application.services.payment_accounts_service", "ERROR") as logs:
            with self.assertRaises(ConflictException) as refusal:
                self.sut.require_access_token(company_id=10)

        self.assertEqual(refusal.exception.reason, PAYMENT_ACCOUNT_DISCONNECTED_REASON)
        self.repo.mark_reconnect_required.assert_called_once_with(
            company_id=10, access_token="APP_USR-old"
        )
        self.resend.send_payment_connection_lost_email.assert_called_once()
        self.assertTrue(any("bell down" in line for line in logs.output))
        self.assertTrue(any("mail down" in line for line in logs.output))

    def test_nobody_to_tell_is_logged_and_not_raised(self, unused_config):
        """A store or organizer that cannot be read leaves the mark and the refusal as they are"""
        self.repo.get_by_company_id.return_value = _account(expires_at=now())
        self.client.refresh_token.side_effect = _http_error()
        self.organizers_repo.get_by_id.side_effect = RepositoryException("down")

        with self.assertLogs("application.services.payment_accounts_service", "ERROR"):
            with self.assertRaises(ConflictException) as refusal:
                self.sut.require_access_token(company_id=10)

        self.assertEqual(refusal.exception.reason, PAYMENT_ACCOUNT_DISCONNECTED_REASON)
        self.repo.mark_reconnect_required.assert_called_once()
        self.notifications.notify.assert_not_called()

    def test_a_mark_that_fails_is_logged_and_the_refusal_stands(self, unused_config):
        """The next refusal marks again: nobody is told of a mark that was not made"""
        self.repo.get_by_company_id.return_value = _account(expires_at=now())
        self.client.refresh_token.side_effect = _http_error()
        self.repo.mark_reconnect_required.side_effect = RepositoryException("down")

        with self.assertLogs("application.services.payment_accounts_service", "ERROR"):
            with self.assertRaises(ConflictException) as refusal:
                self.sut.require_access_token(company_id=10)

        self.assertEqual(refusal.exception.reason, PAYMENT_ACCOUNT_DISCONNECTED_REASON)
        self.notifications.notify.assert_not_called()

    def test_the_reason_of_a_lost_connection_is_stable(self, unused_config):
        """The front reads this exact text, so it never changes with the constant"""
        self.assertEqual(PAYMENT_ACCOUNT_DISCONNECTED_REASON, "payment_account_disconnected")

    def test_the_organizer_told_is_the_one_of_the_store(self, unused_config):
        """The organizer is looked up by the store's organizer_id, never by the store id"""
        self.companies_repo.get_by_id.return_value = _company(id=10, organizer_id=70)
        self.organizers_repo.get_by_id.side_effect = lambda organizer_id: (
            ORGANIZER if organizer_id == 70 else Organizer(
                id=organizer_id, user_id=99, name="Outro", email="outro@example.com"
            )
        )

        self.sut.disconnect_on_refusal(
            company_id=10, error=_http_error(401), access_token="APP_USR-old"
        )

        self.organizers_repo.get_by_id.assert_called_once_with(organizer_id=70)
        self.assertEqual(self.notifications.notify.call_args.kwargs["user_id"], 1)
        self.resend.send_payment_connection_lost_email.assert_called_once_with(
            email="matheus@example.com", organizer_name="Matheus", company_name="Loja Ferro"
        )

    def test_a_refused_renewal_after_another_request_renewed_marks_nothing(self, unused_config):
        """The refresh token is single use: when the account read again holds another one,
        a concurrent request renewed it, so its new token is used and nothing is marked"""
        self.repo.get_by_company_id.side_effect = [
            _account(expires_at=now()),
            _account(expires_at=now()),
            _account(access_token="APP_USR-renewed", refresh_token="TG-renewed"),
        ]
        self.client.refresh_token.side_effect = _http_error()

        self.assertEqual(self.sut.require_access_token(company_id=10), "APP_USR-renewed")

        # The renewal that won was still writing at the first read: found on the second.
        self.assertEqual(self.sleep.call_count, 2)
        self.repo.mark_reconnect_required.assert_not_called()
        self.repo.update_tokens.assert_not_called()
        self.notifications.notify.assert_not_called()
        self.resend.send_payment_connection_lost_email.assert_not_called()

    def test_a_refused_renewal_with_the_same_refresh_token_marks(self, unused_config):
        """Read again with the token that was refused: the connection is lost, marked with
        the access token of the account read"""
        self.repo.get_by_company_id.return_value = _account(expires_at=now())
        self.client.refresh_token.side_effect = _http_error()

        with self.assertRaises(ConflictException) as refusal:
            self.sut.require_access_token(company_id=10)

        self.assertEqual(refusal.exception.reason, PAYMENT_ACCOUNT_DISCONNECTED_REASON)
        # Read once to renew, then again after each pause, giving a concurrent renewal 1.5 s.
        self.assertEqual(self.repo.get_by_company_id.call_count, 5)
        self.assertEqual(
            [pause.args[0] for pause in self.sleep.call_args_list], [0, 0.25, 0.5, 0.75]
        )
        self.repo.get_by_company_id.assert_called_with(company_id=10)
        self.repo.mark_reconnect_required.assert_called_once_with(
            company_id=10, access_token="APP_USR-old"
        )

    def test_a_refused_renewal_of_an_account_gone_meanwhile_still_marks(self, unused_config):
        """The account disappearing between the reads is no renewal: the mark is tried"""
        self.repo.get_by_company_id.side_effect = [_account(expires_at=now())] + [None] * 4
        self.client.refresh_token.side_effect = _http_error()

        with self.assertRaises(ConflictException) as refusal:
            self.sut.require_access_token(company_id=10)

        self.assertEqual(refusal.exception.reason, PAYMENT_ACCOUNT_DISCONNECTED_REASON)
        self.repo.mark_reconnect_required.assert_called_once_with(
            company_id=10, access_token="APP_USR-old"
        )

    def test_a_refused_renewal_after_a_renewal_that_was_then_marked_is_refused(self, unused_config):
        """Another refresh token, but the account read again is marked: it is not used"""
        self.repo.get_by_company_id.side_effect = [
            _account(expires_at=now()),
            _account(refresh_token="TG-renewed", reconnect_required_at=now()),
        ]
        self.client.refresh_token.side_effect = _http_error()

        with self.assertRaises(ConflictException) as refusal:
            self.sut.require_access_token(company_id=10)

        self.assertEqual(refusal.exception.reason, PAYMENT_ACCOUNT_DISCONNECTED_REASON)
        self.repo.mark_reconnect_required.assert_not_called()

    def test_a_refusal_of_a_token_the_store_no_longer_holds_tells_nobody(self, unused_config):
        """The token that failed goes down to the mark; a store that connected again since
        holds another one, no row changes and nobody is told"""
        self.repo.mark_reconnect_required.return_value = False

        refusal = self.sut.disconnect_on_refusal(
            company_id=10, error=_http_error(401), access_token="APP_USR-stale"
        )

        self.assertIsInstance(refusal, ConflictException)
        self.repo.mark_reconnect_required.assert_called_once_with(
            company_id=10, access_token="APP_USR-stale"
        )
        self.notifications.notify.assert_not_called()
        self.resend.send_payment_connection_lost_email.assert_not_called()

    def test_a_failing_gateway_on_the_renewal_marks_nothing(self, unused_config):
        """A 500 or a 429 on the renewal says nothing about the token: 503, no mark"""
        self.repo.get_by_company_id.return_value = _account(expires_at=now())

        for status in (500, 502, 429):
            with self.subTest(status=status):
                self.client.refresh_token.side_effect = _http_error(status)

                with self.assertRaises(ExternalServiceException):
                    self.sut.require_access_token(company_id=10)

        self.repo.mark_reconnect_required.assert_not_called()
        self.notifications.notify.assert_not_called()

    def test_a_renewal_refused_with_a_4xx_marks_the_connection(self, unused_config):
        """Any other refusal of the renewal (400 invalid grant, 401, 403) is the lost connection"""
        self.repo.get_by_company_id.return_value = _account(expires_at=now())

        for status in (400, 401, 403):
            with self.subTest(status=status):
                self.repo.mark_reconnect_required.reset_mock()
                self.client.refresh_token.side_effect = _http_error(status)

                with self.assertRaises(ConflictException):
                    self.sut.require_access_token(company_id=10)

                self.repo.mark_reconnect_required.assert_called_once_with(
            company_id=10, access_token="APP_USR-old"
        )

    def test_a_network_error_on_the_renewal_marks_nothing(self, unused_config):
        """The gateway out of reach is not a refusal"""
        self.repo.get_by_company_id.return_value = _account(expires_at=now())
        self.client.refresh_token.side_effect = requests.ConnectionError("down")

        with self.assertRaises(ExternalServiceException):
            self.sut.require_access_token(company_id=10)

        self.repo.mark_reconnect_required.assert_not_called()

    def test_disconnect_on_refusal_marks_on_401_and_403(self, unused_config):
        """The token refused on a call made with it: marked, and the player refusal comes back"""
        for status in (401, 403):
            with self.subTest(status=status):
                self.repo.mark_reconnect_required.reset_mock()

                refusal = self.sut.disconnect_on_refusal(
                    company_id=10, error=_http_error(status), access_token="APP_USR-old"
                )

                self.assertIsInstance(refusal, ConflictException)
                self.assertEqual(refusal.reason, PAYMENT_ACCOUNT_DISCONNECTED_REASON)
                self.assertEqual(refusal.error_message, PLAYER_MESSAGE)
                self.repo.mark_reconnect_required.assert_called_once_with(
            company_id=10, access_token="APP_USR-old"
        )

    def test_disconnect_on_refusal_ignores_what_is_not_a_refusal_of_the_token(self, unused_config):
        """5xx, 429, 400, 404, a network error and an error with no answer mark nothing"""
        errors = [_http_error(status) for status in (400, 404, 429, 500, 503)]
        errors += [
            requests.ConnectionError("down"),
            requests.Timeout("slow"),
            requests.HTTPError("no answer"),
            RuntimeError("boom"),
        ]

        for error in errors:
            with self.subTest(error=repr(error)):
                self.assertIsNone(self.sut.disconnect_on_refusal(
                    company_id=10, error=error, access_token="APP_USR-old"
                ))

        self.repo.mark_reconnect_required.assert_not_called()
        self.notifications.notify.assert_not_called()

    def test_refund_refused_by_the_token_marks_the_connection(self, unused_config):
        """The refund of a store that took the token back is the drop: marked, told, False"""
        for status in (401, 403):
            with self.subTest(status=status):
                self.repo.mark_reconnect_required.reset_mock()
                self.notifications.notify.reset_mock()
                self.client.refund_payment.side_effect = _http_error(status)

                self.assertFalse(
                    self.sut.refund(company_id=10, payment_id="123", idempotency_key="ref-1")
                )

                self.repo.mark_reconnect_required.assert_called_once_with(
            company_id=10, access_token="APP_USR-old"
        )
                self.notifications.notify.assert_called_once()

    def test_refund_failing_for_another_reason_marks_nothing(self, unused_config):
        """A 500, a 429, a 400 and a network error are a failed refund and nothing more"""
        for error in (_http_error(500), _http_error(429), _http_error(400),
                      requests.ConnectionError("down")):
            with self.subTest(error=repr(error)):
                self.client.refund_payment.side_effect = error

                self.assertFalse(
                    self.sut.refund(company_id=10, payment_id="123", idempotency_key="ref-1")
                )

        self.repo.mark_reconnect_required.assert_not_called()

    def test_refund_of_a_marked_store_does_not_call_the_gateway(self, unused_config):
        """The account is not used: the refund fails as with no account, the drop is not told"""
        self.repo.get_by_company_id.return_value = _account(reconnect_required_at=now())

        self.assertFalse(
            self.sut.refund(company_id=10, payment_id="123", idempotency_key="ref-1")
        )

        self.client.refund_payment.assert_not_called()
        self.repo.mark_reconnect_required.assert_not_called()

    def test_the_mark_is_written_after_the_transaction_is_released(self, unused_config):
        """A refund that failed rolls the shared transaction back first, so the mark is its own
        short write and never commits what the caller had pending"""
        calls = []
        self.repo.release.side_effect = lambda: calls.append("release")
        self.repo.mark_reconnect_required.side_effect = lambda **_: calls.append("mark")
        self.client.refund_payment.side_effect = _http_error(401)

        self.sut.refund(company_id=10, payment_id="123", idempotency_key="ref-1")

        self.assertEqual(calls, ["release", "mark"])
