"""
@module: test_payment_account_controller
"""

from datetime import datetime
from unittest.mock import patch

from api.validation.organizer_auth import get_current_organizer
from application.domain.models.organizer import Organizer
from application.domain.models.payment_account import PaymentAccount
from utils.exceptions.common_exceptions import (
    ExternalServiceException,
    NotFoundException,
    RepositoryException,
    UnauthorizedException,
)

from tests.helpers import service_mock
from tests.unit.unit_support import ApiTestCase

ORGANIZER = Organizer(id=7, user_id=1, name="Matheus", email="matheus@example.com")
STATUS_URL = "/organizers/me/companies/10/mercado-pago"
CONNECT_URL = "/organizers/me/companies/10/mercado-pago/connect"
CALLBACK_URL = "/mercadopago/oauth/callback"
APP_LINK = "https://battlezone.test"
CONNECTED_AT = datetime(2026, 10, 1, 10)


def _account() -> PaymentAccount:
    """Build the account of the store, tokens included."""
    return PaymentAccount(
        id=1,
        company_id=10,
        mp_user_id=123456,
        access_token="APP_USR-secret",
        refresh_token="TG-secret",
        expires_at=datetime(2027, 4, 1),
        created_at=CONNECTED_AT,
        updated_at=CONNECTED_AT,
    )


@patch("api.controllers.organizer_company_controller.PaymentAccountsService")
class TestPaymentAccountRoutes(ApiTestCase):
    """Test the Mercado Pago routes of a store of the organizer"""

    overrides = {get_current_organizer: lambda: ORGANIZER}

    def test_get_status_connected_never_shows_the_tokens(self, service_class):
        """A connected store answers since when, and nothing else"""
        service = service_mock(service_class, get_account=_account())

        response = self.client.get(STATUS_URL)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {"connected": True, "connectedAt": "2026-10-01T10:00:00", "needsReconnect": False},
        )
        service.get_account.assert_called_once_with(ORGANIZER, company_id=10)

    def test_get_status_of_a_lost_connection_still_says_connected_and_asks_to_reconnect(
        self, service_class
    ):
        """The row is there (connected), but the gateway turned it down: needsReconnect"""
        service_mock(
            service_class,
            get_account=_account().model_copy(update={"reconnect_required_at": CONNECTED_AT}),
        )

        response = self.client.get(STATUS_URL)

        self.assertEqual(
            response.json(),
            {"connected": True, "connectedAt": "2026-10-01T10:00:00", "needsReconnect": True},
        )

    def test_get_status_not_connected(self, service_class):
        """A store that never connected answers connected false"""
        service_mock(service_class, get_account=None)

        response = self.client.get(STATUS_URL)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(), {"connected": False, "connectedAt": None, "needsReconnect": False}
        )

    def test_get_status_of_another_organizer_answers_404(self, service_class):
        """A store of somebody else is not found"""
        service_mock(service_class, get_account=NotFoundException("Company not found."))

        response = self.client.get(STATUS_URL)

        self.assertEqual(response.status_code, 404)

    def test_connect_answers_the_authorization_url(self, service_class):
        """Connecting answers the page the browser is sent to"""
        service = service_mock(
            service_class, authorization_url="https://auth.mercadopago.com.br/authorization?x=1"
        )

        response = self.client.post(CONNECT_URL)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {"authorizationUrl": "https://auth.mercadopago.com.br/authorization?x=1"},
        )
        service.authorization_url.assert_called_once_with(ORGANIZER, company_id=10)

    def test_connect_of_another_organizer_answers_404(self, service_class):
        """A store of somebody else is not found"""
        service_mock(service_class, authorization_url=NotFoundException("Company not found."))

        response = self.client.post(CONNECT_URL)

        self.assertEqual(response.status_code, 404)


class TestPaymentAccountRoutesWithoutLogin(ApiTestCase):
    """The organizer routes are behind the guard"""

    def test_without_a_token_answers_401(self):
        """No bearer token, no store"""
        self.assertEqual(self.client.get(STATUS_URL).status_code, 401)
        self.assertEqual(self.client.post(CONNECT_URL).status_code, 401)


@patch("api.controllers.mercado_pago_oauth_controller.ApiConfig.app_link", return_value=APP_LINK)
@patch("api.controllers.mercado_pago_oauth_controller.PaymentAccountsService")
class TestMercadoPagoOAuthCallback(ApiTestCase):
    """Test the public OAuth callback"""

    def test_callback_connected_redirects_to_the_store(self, service_class, unused_app_link):
        """A good state and code end on the page of the store"""
        service = service_mock(service_class, connect=10)

        response = self.client.get(
            CALLBACK_URL, params={"code": "TG-code", "state": "jwt"}, follow_redirects=False
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response.headers["location"],
            f"{APP_LINK}/organizador/lojas?mercadoPago=connected&companyId=10",
        )
        service.connect.assert_called_once_with(code="TG-code", state="jwt")

    def test_callback_refused_redirects_with_no_detail(self, service_class, unused_app_link):
        """An invalid state or refused code ends on the store list, no detail in the url"""
        for refusal in (
            UnauthorizedException("Invalid OAuth state: Signature has expired"),
            NotFoundException("Company not found."),
            ExternalServiceException("The payment gateway is unavailable."),
        ):
            with self.subTest(refusal=type(refusal).__name__):
                service_mock(service_class, connect=refusal)

                response = self.client.get(
                    CALLBACK_URL, params={"code": "x", "state": "y"}, follow_redirects=False
                )

                self.assertEqual(response.status_code, 302)
                self.assertEqual(
                    response.headers["location"], f"{APP_LINK}/organizador/lojas?mercadoPago=error"
                )

    def test_callback_unexpected_failure_redirects_with_no_detail(
        self, service_class, unused_app_link
    ):
        """A storage failure or a malformed state payload never answers 500"""
        for failure in (RepositoryException("db down"), KeyError("user_id")):
            with self.subTest(failure=type(failure).__name__):
                service_mock(service_class, connect=failure)

                with self.assertLogs(
                    "api.controllers.mercado_pago_oauth_controller", level="ERROR"
                ) as logs:
                    response = self.client.get(
                        CALLBACK_URL,
                        params={"code": "TG-code", "state": "jwt"},
                        follow_redirects=False,
                    )

                self.assertEqual(response.status_code, 302)
                self.assertEqual(
                    response.headers["location"], f"{APP_LINK}/organizador/lojas?mercadoPago=error"
                )
                self.assertNotIn("TG-code", "".join(logs.output))

    def test_callback_unexpected_failure_logs_only_the_type(self, service_class, unused_app_link):
        """A failure whose message carries the code logs its type, no message, no traceback"""
        service_mock(
            service_class, connect=RepositoryException("insert failed for code TG-secret-code")
        )

        with self.assertLogs(
            "api.controllers.mercado_pago_oauth_controller", level="ERROR"
        ) as logs:
            response = self.client.get(
                CALLBACK_URL,
                params={"code": "TG-secret-code", "state": "jwt"},
                follow_redirects=False,
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            [record.getMessage() for record in logs.records],
            ["Mercado Pago OAuth callback failed: RepositoryException"],
        )
        self.assertTrue(all(record.exc_info is None for record in logs.records))

    def test_callback_without_parameters_reaches_the_service(self, service_class, unused_app_link):
        """A denied authorization comes back with no code: the service refuses it"""
        service = service_mock(service_class, connect=UnauthorizedException("missing"))

        response = self.client.get(CALLBACK_URL, follow_redirects=False)

        self.assertEqual(response.status_code, 302)
        service.connect.assert_called_once_with(code=None, state=None)
