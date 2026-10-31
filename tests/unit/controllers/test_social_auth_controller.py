"""
@module: test_social_auth_controller

The /auth routes of the social sign-in, with the service mocked.
"""

import os
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from application.domain.enums.account_type import AccountType
from application.domain.enums.social_provider import SocialProvider
from application.domain.models.social_profile import (
    SocialCallbackResult,
    SocialProfile,
    SocialSignupInfo,
)
from application.services.security_service import SecurityService
from main import app
from utils.exceptions.common_exceptions import (
    ConflictException,
    NotFoundException,
    UserException,
)

from tests.helpers import service_mock
from tests.unit.unit_support import ApiTestCase

SERVICE = "api.controllers.social_auth_controller.SocialLoginService"
APP_LINK = "https://app.example.com"
SECRET = "bp63b-jwt-secret-with-at-least-32-bytes"
EXPIRED = "Este acesso venceu. Entre de novo."
SIGNUP_BODY = {
    "ticket": "t",
    "username": "ana_souza",
    "phone": "51999999999",
    "accountType": "player",
}


def _cookie_header(cookies):
    """The Cookie header of a request, built by hand: per-request cookies are deprecated."""
    return {"Cookie": "; ".join(f"{k}={v}" for k, v in (cookies or {}).items())}


class SocialControllerTestCase(ApiTestCase):
    """A client on the real app, the service patched and the app address fixed."""

    def setUp(self):
        super().setUp()
        self.service_cls = patch(SERVICE).start()
        env = patch.dict(os.environ, {"APP_LINK": APP_LINK})
        env.start()
        self.addCleanup(patch.stopall)
        self.addCleanup(env.stop)


class TestProviders(SocialControllerTestCase):
    """GET /auth/providers"""

    def test_lists_only_the_enabled_providers(self):
        """The body is exactly the list the service gave"""
        service_mock(self.service_cls, providers=["discord"])

        response = self.client.get("/auth/providers")

        self.assertEqual((response.status_code, response.json()), (200, {"providers": ["discord"]}))

    def test_nothing_enabled_is_an_empty_list(self):
        """Not an error: the screens just show no buttons"""
        service_mock(self.service_cls, providers=[])

        response = self.client.get("/auth/providers")

        self.assertEqual((response.status_code, response.json()), (200, {"providers": []}))


class TestStart(SocialControllerTestCase):
    """GET /auth/{provider}/start"""

    def test_redirects_302_to_the_provider_and_sets_the_state_cookie(self):
        """Location is the address of the service; the cookie carries the state, locked down"""
        service = service_mock(self.service_cls, start=("https://provider/auth?x=1", "the-state"))

        response = self.client.get("/auth/google/start", follow_redirects=False)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["location"], "https://provider/auth?x=1")
        service.start.assert_called_once_with(provider_name="google")
        cookie = response.headers["set-cookie"].lower()
        self.assertIn("bz_oauth_state=the-state", cookie)
        for attribute in ("httponly", "secure", "samesite=lax", "max-age=600", "path=/auth"):
            self.assertIn(attribute, cookie)

    def test_the_cookie_is_not_secure_on_localhost(self):
        """Browsers drop Secure cookies on plain http, so local runs would never come back"""
        service_mock(self.service_cls, start=("https://provider/auth", "s"))
        local = TestClient(app, base_url="http://localhost")

        response = local.get("/auth/google/start", follow_redirects=False)

        cookie = response.headers["set-cookie"].lower()
        self.assertNotIn("secure", cookie)
        self.assertIn("httponly", cookie)

    def test_unknown_or_disabled_provider_is_404(self):
        """The service says so"""
        service_mock(self.service_cls, start=NotFoundException("Provider not found."))

        response = self.client.get("/auth/github/start", follow_redirects=False)

        self.assertEqual(response.status_code, 404)
        self.assertNotIn("set-cookie", response.headers)


class TestCallback(SocialControllerTestCase):
    """GET /auth/{provider}/callback: always a 302 to the web app"""

    def call(self, result, query="code=c&state=s", cookies=None):
        """Call the callback with the service answering `result`."""
        service = service_mock(self.service_cls, handle_callback=result)
        response = self.client.get(
            f"/auth/google/callback?{query}",
            headers=_cookie_header(cookies),
            follow_redirects=False,
        )
        return response, service

    def test_the_state_cookie_and_the_query_are_handed_to_the_service(self):
        """What the browser sent, untouched"""
        response, service = self.call(
            SocialCallbackResult(error="sessao"), query="code=c&state=s&error=e",
            cookies={"bz_oauth_state": "cookie-value"},
        )

        service.handle_callback.assert_called_once_with(
            provider_name="google", code="c", state="s", cookie_state="cookie-value", error="e"
        )
        self.assertEqual(response.status_code, 302)

    def test_no_cookie_goes_to_the_service_as_none(self):
        """The service is the one that calls it a session error"""
        _, service = self.call(SocialCallbackResult(error="sessao"))

        self.assertIsNone(service.handle_callback.call_args.kwargs["cookie_state"])

    def test_every_error_goes_to_the_login_with_its_key(self):
        """erroSocial=<key>"""
        for key in ("sessao", "cancelado", "provedor", "email_nao_verificado", "conta_excluida"):
            with self.subTest(key=key):
                response, _ = self.call(SocialCallbackResult(error=key))

                self.assertEqual(response.status_code, 302)
                self.assertEqual(response.headers["location"], f"{APP_LINK}/login?erroSocial={key}")

    def test_a_login_code_goes_to_the_social_entry_page(self):
        """The code, never a token"""
        response, _ = self.call(SocialCallbackResult(code="the-code"))

        self.assertEqual(
            response.headers["location"], f"{APP_LINK}/entrar/social#code=the-code"
        )

    def test_a_ticket_goes_to_the_signup_page(self):
        """The ticket in the URL fragment, outside the HTTP request"""
        response, _ = self.call(SocialCallbackResult(ticket="the.ticket.jwt"))

        self.assertEqual(
            response.headers["location"], f"{APP_LINK}/completar-cadastro#ticket=the.ticket.jwt"
        )

    def test_the_state_cookie_is_always_deleted(self):
        """One use: the answer expires it, whatever the outcome"""
        for result in (SocialCallbackResult(error="sessao"), SocialCallbackResult(code="c")):
            response, _ = self.call(result, cookies={"bz_oauth_state": "s"})

            cookie = response.headers["set-cookie"].lower()
            self.assertIn("bz_oauth_state=", cookie)
            self.assertIn("max-age=0", cookie)
            self.assertIn("path=/auth", cookie)

    def test_the_answer_is_never_json(self):
        """A redirect has no body worth reading"""
        response, _ = self.call(SocialCallbackResult(error="provedor"))

        self.assertNotIn("application/json", response.headers.get("content-type", ""))

    def test_unknown_provider_is_404(self):
        """The one outcome that is not a redirect: a wrong address"""
        service_mock(self.service_cls, handle_callback=NotFoundException("Provider not found."))

        response = self.client.get("/auth/github/callback?code=c&state=s", follow_redirects=False)

        self.assertEqual(response.status_code, 404)


class TestExchange(SocialControllerTestCase):
    """POST /auth/social/exchange"""

    def test_a_good_code_answers_the_same_body_as_the_login(self):
        """200 with token and token_type"""
        service = service_mock(self.service_cls, exchange="session-token")

        response = self.client.post("/auth/social/exchange", json={"code": "the-code"})

        self.assertEqual(
            (response.status_code, response.json()),
            (200, {"token": "session-token", "token_type": "bearer"}),
        )
        service.exchange.assert_called_once_with(code="the-code")

    def test_a_dead_code_is_400_with_the_message(self):
        """Unknown, expired or used"""
        service_mock(self.service_cls, exchange=UserException(EXPIRED))

        response = self.client.post("/auth/social/exchange", json={"code": "x"})

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["resultData"]["description"], EXPIRED)

    def test_a_body_without_code_is_422(self):
        """Schema"""
        service_mock(self.service_cls)

        self.assertEqual(self.client.post("/auth/social/exchange", json={}).status_code, 422)


class TestSignup(SocialControllerTestCase):
    """POST /auth/social/signup/info and /auth/social/signup"""

    def test_info_shows_the_profile_and_the_suggestion_in_camel_case(self):
        """provider, email, name, picture, suggestedUsername"""
        info = SocialSignupInfo(
            profile=SocialProfile(
                provider=SocialProvider.DISCORD, subject="7", email="bia@example.com",
                email_verified=True, name="Bia", picture=None,
            ),
            suggested_username="Bia12",
        )
        service = service_mock(self.service_cls, get_signup_info=info)

        response = self.client.post("/auth/social/signup/info", json={"ticket": "t"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {"provider": "discord", "email": "bia@example.com", "name": "Bia",
             "picture": None, "suggestedUsername": "Bia12"},
        )
        service.get_signup_info.assert_called_once_with(ticket="t")

    def test_info_with_a_bad_ticket_is_400(self):
        """The message of the contract"""
        message = "Este cadastro venceu. Entre de novo com o Google ou o Discord."
        service_mock(self.service_cls, get_signup_info=UserException(message))

        response = self.client.post("/auth/social/signup/info", json={"ticket": "bad"})

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["resultData"]["description"], message)

    def test_info_without_ticket_is_422(self):
        """Required request body"""
        service_mock(self.service_cls)

        self.assertEqual(self.client.post("/auth/social/signup/info", json={}).status_code, 422)

    def test_ticket_cannot_be_read_from_a_get_query(self):
        """The old GET route could put a bearer ticket in access logs"""
        self.assertEqual(self.client.get("/auth/social/signup?ticket=canary").status_code, 405)

    def test_post_creates_and_answers_201_with_the_token(self):
        """Player and organizer both reach the service with their type"""
        service = service_mock(self.service_cls, complete_signup="session-token")

        for kind in (AccountType.PLAYER, AccountType.ORGANIZER):
            with self.subTest(kind=kind):
                response = self.client.post(
                    "/auth/social/signup", json={**SIGNUP_BODY, "accountType": kind.value}
                )

                self.assertEqual(
                    (response.status_code, response.json()),
                    (201, {"token": "session-token", "token_type": "bearer"}),
                )
                self.assertEqual(service.complete_signup.call_args.kwargs["account_type"], kind)

        self.assertEqual(
            service.complete_signup.call_args.kwargs,
            {"ticket": "t", "username": "ana_souza", "phone": "51999999999",
             "account_type": AccountType.ORGANIZER},
        )

    def test_post_with_invalid_fields_is_422_and_never_reaches_the_service(self):
        """username 5 to 100, phone 8 to 20, account type required and known"""
        service = service_mock(self.service_cls)
        bad = [
            {"username": "abcd"},
            {"username": "a" * 101},
            {"phone": "1234567"},
            {"phone": "1" * 21},
            {"accountType": "admin"},
            {"accountType": None},
            {"ticket": None},
        ]

        for change in bad:
            with self.subTest(change=change):
                response = self.client.post("/auth/social/signup", json={**SIGNUP_BODY, **change})

                self.assertEqual(response.status_code, 422)

        body = {key: value for key, value in SIGNUP_BODY.items() if key != "accountType"}
        self.assertEqual(self.client.post("/auth/social/signup", json=body).status_code, 422)
        service.complete_signup.assert_not_called()

    def test_post_with_a_bad_ticket_is_400(self):
        """Expired or foreign"""
        service_mock(self.service_cls, complete_signup=UserException("Este cadastro venceu."))

        self.assertEqual(self.client.post("/auth/social/signup", json=SIGNUP_BODY).status_code, 400)

    def test_post_of_a_used_ticket_is_409(self):
        """The account already exists"""
        message = "Essa conta já foi criada. Entre com o Google ou o Discord."
        service_mock(self.service_cls, complete_signup=ConflictException(message))

        response = self.client.post("/auth/social/signup", json=SIGNUP_BODY)

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["resultData"]["description"], message)


class TestNothingHereIsASession(ApiTestCase):
    """The ticket and the login code do not open any logged-in route"""

    def setUp(self):
        super().setUp()
        env = patch(
            "application.services.security_service.ApiConfig.jwt_secret_key",
            return_value=SECRET,
        )
        env.start()
        self.addCleanup(env.stop)

    def test_a_ticket_as_bearer_token_is_401(self):
        """The guard of every logged-in route refuses it before any lookup"""
        ticket = SecurityService.create_social_signup_token(
            {"provider": "google", "subject": "1", "email": "ana@example.com"}
        )

        response = self.client.delete("/users/me", headers={"Authorization": f"Bearer {ticket}"})

        self.assertEqual(response.status_code, 401)

    def test_a_login_code_as_bearer_token_is_401(self):
        """It is not even a JWT"""
        response = self.client.delete(
            "/users/me", headers={"Authorization": "Bearer aB3-random-login-code"}
        )

        self.assertEqual(response.status_code, 401)

    def test_the_start_redirect_carries_no_secret_and_no_token(self):
        """The authorization address names the client, the return and the state, nothing more"""
        with patch.dict(
            os.environ,
            {"GOOGLE_CLIENT_ID": "gid", "GOOGLE_CLIENT_SECRET": "bp63b-never-in-a-url"},
        ):
            response = self.client.get("/auth/google/start", follow_redirects=False)

        self.assertEqual(response.status_code, 302)
        self.assertNotIn("bp63b-never-in-a-url", response.headers["location"])
        self.assertEqual(
            set(parse_qs(urlparse(response.headers["location"]).query)),
            {"client_id", "redirect_uri", "response_type", "scope", "state"},
        )
