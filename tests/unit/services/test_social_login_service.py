"""
@module: test_social_login_service

Every branch of the social sign-in. The repositories and the provider client are
mocks; the security service is the real one, so the tickets and tokens are real.
"""

import hashlib
from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import MagicMock, patch

import jwt

from application.domain.enums.account_type import AccountType
from application.domain.enums.social_provider import SocialProvider
from application.domain.models.social_profile import SocialProfile
from application.domain.models.user import User
from application.services.security_service import SecurityService
from application.services.social_login_service import SocialLoginService
from utils.exceptions.common_exceptions import (
    ConflictException,
    DuplicateRecordException,
    ExternalServiceException,
    InvalidEmailException,
    NotFoundException,
    RepositoryException,
    UserException,
)

SECRET = "bp63b-jwt-secret-with-at-least-32-bytes"
EXPIRED_MESSAGE = "Este acesso venceu. Entre de novo."
SIGNUP_EXPIRED = "Este cadastro venceu. Entre de novo com o Google ou o Discord."
SIGNUP_CONFLICT = "Essa conta já foi criada. Entre com o Google ou o Discord."


def _profile(**changes) -> SocialProfile:
    """A verified Google profile, with whatever the test changes."""
    data = {
        "provider": SocialProvider.GOOGLE,
        "subject": "g-1",
        "email": "ana@example.com",
        "email_verified": True,
        "name": "Ana Souza",
        "picture": "https://pic.example/ana.png",
    }
    return SocialProfile(**{**data, **changes})


def _user(**changes) -> User:
    """An account of the platform."""
    data = {
        "id": 7,
        "name": "ana_souza",
        "phone": "51999999999",
        "status": True,
        "email": "ana@example.com",
        "password": "hash",
    }
    return User(**{**data, **changes})


class SocialLoginTestCase(TestCase):
    """Builds the service over mocks, with the real security service."""

    def setUp(self):
        patch(
            "application.services.security_service.ApiConfig.jwt_secret_key",
            return_value=SECRET,
        ).start()
        self.addCleanup(patch.stopall)
        self.identities = MagicMock()
        self.users = MagicMock()
        self.client = MagicMock()
        self.client.enabled_providers.return_value = [
            SocialProvider.GOOGLE,
            SocialProvider.DISCORD,
        ]
        self.identities.get_user_by_identity.return_value = None
        self.users.find_by_email_any_state.return_value = None
        self.sut = SocialLoginService(
            identities_repo=self.identities,
            users_repo=self.users,
            security_service=SecurityService(),
            provider_client=self.client,
        )

    def ticket(self, **claims) -> str:
        """A signup ticket as the callback mints it."""
        base = {
            "provider": "google",
            "subject": "g-1",
            "email": "ana@example.com",
            "name": "Ana Souza",
            "picture": None,
        }
        return SecurityService.create_social_signup_token({**base, **claims})


class TestProvidersAndStart(SocialLoginTestCase):
    """Which providers are on and the redirect that starts the sign-in"""

    def test_providers_lists_the_names_of_the_enabled_ones(self):
        """Only what the client says is on"""
        self.client.enabled_providers.return_value = [SocialProvider.DISCORD]

        self.assertEqual(self.sut.providers(), ["discord"])

    def test_providers_is_empty_when_none_is_configured(self):
        """No variables, no buttons"""
        self.client.enabled_providers.return_value = []

        self.assertEqual(self.sut.providers(), [])

    def test_start_returns_the_address_and_a_fresh_random_state(self):
        """The state handed to the client is the one returned for the cookie"""
        self.client.authorization_url.return_value = "https://provider/auth"

        url, state = self.sut.start("google")
        _, other_state = self.sut.start("google")

        self.assertEqual(url, "https://provider/auth")
        self.assertGreaterEqual(len(state), 40)
        self.assertNotEqual(state, other_state)
        self.client.authorization_url.assert_any_call(SocialProvider.GOOGLE, state)
        claims = SecurityService.decode_oauth_state_token(state, "google")
        self.assertEqual(claims["purpose"], "oauth_state")
        self.assertGreaterEqual(len(claims["nonce"]), 40)
        left = claims["exp"] - datetime.now(timezone.utc).timestamp()
        self.assertTrue(9 * 60 < left <= 10 * 60)

    def test_start_of_an_unknown_provider_is_404(self):
        """Anything but google and discord"""
        with self.assertRaises(NotFoundException):
            self.sut.start("github")

    def test_start_of_a_disabled_provider_is_404(self):
        """Known but without variables"""
        self.client.enabled_providers.return_value = [SocialProvider.DISCORD]

        with self.assertRaises(NotFoundException):
            self.sut.start("google")

        self.client.authorization_url.assert_not_called()


class TestCallback(SocialLoginTestCase):
    """Every outcome of the return from the provider"""

    def setUp(self):
        super().setUp()
        self.client.fetch_profile.return_value = _profile()

    def callback(self, provider="google", **changes):
        """Call the callback with a valid state unless the test changes it."""
        state = SecurityService.create_oauth_state_token(provider)
        args = {"code": "c", "state": state, "cookie_state": state, "error": None}
        return self.sut.handle_callback(provider, **{**args, **changes})

    def assert_error(self, result, key):
        """The result is that error and nothing else."""
        self.assertEqual((result.error, result.code, result.ticket), (key, None, None))

    def test_unknown_provider_is_404(self):
        """Not an outcome of the login screen, a wrong address"""
        with self.assertRaises(NotFoundException):
            self.callback("github")

    def test_state_missing_in_the_address_is_a_session_error(self):
        """No state, nothing is asked of the provider"""
        self.assert_error(self.callback(state=None), "sessao")
        self.client.fetch_profile.assert_not_called()

    def test_state_missing_in_the_cookie_is_a_session_error(self):
        """Another browser, or the cookie expired"""
        self.assert_error(self.callback(cookie_state=None), "sessao")
        self.client.fetch_profile.assert_not_called()

    def test_state_different_from_the_cookie_is_a_session_error(self):
        """The login CSRF this cookie exists to stop"""
        self.assert_error(self.callback(state="forged"), "sessao")
        self.client.fetch_profile.assert_not_called()
        self.identities.link.assert_not_called()

    def test_the_state_is_judged_before_the_cancel(self):
        """A forged return is a session error even when it says access_denied"""
        self.assert_error(self.callback(state="forged", error="access_denied"), "sessao")

    def test_matching_client_supplied_values_are_not_a_state(self):
        """Equal URL and cookie values still need a valid server signature."""
        self.assert_error(self.callback(state="AAAA", cookie_state="AAAA"), "sessao")
        self.client.fetch_profile.assert_not_called()

    def test_expired_foreign_and_wrong_purpose_states_never_reach_the_provider(self):
        """JWT signature, expiry, purpose and provider are checked before any HTTP call."""
        payload = {
            "purpose": "oauth_state", "provider": "google", "nonce": "n",
            "exp": datetime.now(timezone.utc) + timedelta(minutes=10),
        }
        attempts = (
            jwt.encode(payload, "other-secret-with-at-least-32-bytes", algorithm="HS256"),
            jwt.encode({**payload, "exp": datetime.now(timezone.utc) - timedelta(seconds=1)},
                       SECRET, algorithm="HS256"),
            SecurityService.create_oauth_state_token("discord"),
            self.ticket(),
        )
        for state in attempts:
            with self.subTest(state=state[:20]):
                self.assert_error(self.callback(state=state, cookie_state=state), "sessao")
        self.client.fetch_profile.assert_not_called()

    def test_non_ascii_state_is_a_session_error(self):
        """Comparison accepts UTF-8 bytes and never raises for a non-ASCII query."""
        for cookie in ("abc", "é"):
            with self.subTest(cookie=cookie):
                self.assert_error(self.callback(state="é", cookie_state=cookie), "sessao")
        self.client.fetch_profile.assert_not_called()

    def test_access_denied_is_a_cancel(self):
        """The person pressed cancel at the provider"""
        self.assert_error(self.callback(error="access_denied", code=None), "cancelado")

    def test_any_other_provider_error_is_a_provider_error(self):
        """server_error, temporarily_unavailable..."""
        self.assert_error(self.callback(error="server_error", code=None), "provedor")

    def test_no_code_is_a_provider_error(self):
        """A return with state but without code"""
        self.assert_error(self.callback(code=None), "provedor")

    def test_provider_turned_off_is_a_provider_error(self):
        """The cookie is valid but the provider is no longer configured"""
        self.client.enabled_providers.return_value = [SocialProvider.DISCORD]

        self.assert_error(self.callback("google"), "provedor")

    def test_provider_failure_is_a_provider_error(self):
        """Network or unusable answer"""
        self.client.fetch_profile.side_effect = ExternalServiceException("down")

        self.assert_error(self.callback(), "provedor")

    def test_no_email_is_not_verified(self):
        """A Discord account without email"""
        self.client.fetch_profile.return_value = _profile(email=None)

        self.assert_error(self.callback(), "email_nao_verificado")
        self.identities.link.assert_not_called()

    def test_unverified_email_is_not_verified_and_links_nothing(self):
        """An existing account with that email is not linked on an unverified one"""
        self.client.fetch_profile.return_value = _profile(email_verified=False)
        self.users.find_by_email_any_state.return_value = _user()

        self.assert_error(self.callback(), "email_nao_verificado")
        self.identities.link.assert_not_called()
        self.identities.create_login_code.assert_not_called()

    def test_known_identity_gets_a_login_code(self):
        """Second access: straight in, nothing linked again, no lookup by email"""
        self.identities.get_user_by_identity.return_value = _user()

        result = self.callback()

        self.assertEqual((result.error, result.ticket), (None, None))
        self.identities.link.assert_not_called()
        self.users.find_by_email_any_state.assert_not_called()
        stored = self.identities.create_login_code.call_args.kwargs
        self.assertEqual(stored["user_id"], 7)
        self.assertEqual(stored["ttl_seconds"], 120)

    def test_only_the_hash_of_the_code_is_stored(self):
        """The row has the sha256, the browser gets the code"""
        self.identities.get_user_by_identity.return_value = _user()

        result = self.callback()

        stored = self.identities.create_login_code.call_args.kwargs["code_hash"]
        self.assertEqual(stored, hashlib.sha256(result.code.encode()).hexdigest())
        self.assertNotEqual(stored, result.code)

    def test_two_sign_ins_get_different_codes(self):
        """Random, not derived from the user"""
        self.identities.get_user_by_identity.return_value = _user()

        self.assertNotEqual(self.callback().code, self.callback().code)

    def test_known_identity_of_a_deleted_account(self):
        """conta_excluida, and no code"""
        self.identities.get_user_by_identity.return_value = _user(deleted_at=datetime.now())

        self.assert_error(self.callback(), "conta_excluida")
        self.identities.create_login_code.assert_not_called()

    def test_existing_confirmed_account_with_the_same_email_is_linked(self):
        """First time with this provider: linked, then logged in"""
        existing = _user()
        self.users.find_by_email_any_state.return_value = existing

        result = self.callback()

        self.assertIsNotNone(result.code)
        self.identities.link.assert_called_once_with(existing, _profile())
        self.users.find_by_email_any_state.assert_called_once_with("ana@example.com")
        self.assertEqual(existing.password, "hash")

    def test_existing_unconfirmed_account_is_linked_and_confirmed(self):
        """The link's transaction receives an unknown bcrypt hash, not the old password."""
        existing = _user(status=False, password=SecurityService.hash_password("attacker-password"))
        old_hash = existing.password
        self.users.find_by_email_any_state.return_value = existing

        result = self.callback()

        self.assertIsNotNone(result.code)
        self.identities.link.assert_called_once_with(existing, _profile())
        self.assertNotEqual(existing.password, old_hash)
        self.assertTrue(existing.password.startswith("$2b$"))
        self.assertFalse(SecurityService.verify_password("attacker-password", existing.password))

    def test_deleted_account_with_the_same_email_keeps_the_email_reserved(self):
        """conta_excluida, no link, no ticket"""
        self.users.find_by_email_any_state.return_value = _user(deleted_at=datetime.now())

        self.assert_error(self.callback(), "conta_excluida")
        self.identities.link.assert_not_called()

    def test_stranger_gets_a_signup_ticket_with_the_profile(self):
        """Pending signup: the ticket carries what the provider said, 30 minutes"""
        result = self.callback()

        self.assertEqual((result.error, result.code), (None, None))
        claims = jwt.decode(result.ticket, SECRET, algorithms=["HS256"])
        self.assertEqual(
            {key: claims[key] for key in ("provider", "subject", "email", "name", "picture")},
            {
                "provider": "google",
                "subject": "g-1",
                "email": "ana@example.com",
                "name": "Ana Souza",
                "picture": "https://pic.example/ana.png",
            },
        )
        self.assertEqual(claims["purpose"], "social_signup")
        lifetime = datetime.fromtimestamp(claims["exp"], timezone.utc) - datetime.now(timezone.utc)
        self.assertLess(abs(lifetime - timedelta(minutes=30)), timedelta(seconds=10))
        self.identities.create_account.assert_not_called()

    def test_a_database_failure_is_a_provider_error_not_a_500(self):
        """The callback always ends in a redirect"""
        self.identities.get_user_by_identity.side_effect = RepositoryException("down")

        self.assert_error(self.callback(), "provedor")

    def test_a_link_that_collides_is_a_provider_error(self):
        """The person already has another account of this provider linked"""
        self.users.find_by_email_any_state.return_value = _user()
        self.identities.link.side_effect = DuplicateRecordException("taken")

        self.assert_error(self.callback(), "provedor")


class TestExchange(SocialLoginTestCase):
    """The one-time code for the session token"""

    def test_a_good_code_gives_a_session_token(self):
        """Looked up by its hash, answered with a token that decode_token accepts"""
        self.identities.consume_login_code.return_value = (7, "ana@example.com")

        token = self.sut.exchange("the-code")

        self.identities.consume_login_code.assert_called_once_with(
            code_hash=hashlib.sha256(b"the-code").hexdigest()
        )
        payload = SecurityService.decode_token(token)
        self.assertEqual(payload["sub"], "ana@example.com")
        self.assertEqual(payload["uid"], 7)
        self.assertNotIn("purpose", payload)

    def test_unknown_expired_or_used_code_is_400(self):
        """The repository answers None for all three, and so does the message"""
        self.identities.consume_login_code.return_value = None

        with self.assertRaises(UserException) as caught:
            self.sut.exchange("the-code")

        self.assertEqual(caught.exception.error_message, EXPIRED_MESSAGE)
        self.assertEqual(caught.exception.status_code, 400)

    def test_of_two_simultaneous_exchanges_only_one_gets_a_token(self):
        """The atomic spend lets one through; the loser gets the same 400 as a reused code"""
        self.identities.consume_login_code.side_effect = [(7, "ana@example.com"), None]

        winner = self.sut.exchange("the-code")
        with self.assertRaises(UserException):
            self.sut.exchange("the-code")

        self.assertIsInstance(winner, str)


class TestSignupInfo(SocialLoginTestCase):
    """GET of the ticket"""

    def test_returns_the_profile_and_a_suggested_username(self):
        """Provider, email, name, picture and the suggestion"""
        info = self.sut.get_signup_info(self.ticket(name="João D'Ávila", picture="p"))

        self.assertEqual(
            (info.profile.provider, info.profile.email, info.profile.name, info.profile.picture),
            (SocialProvider.GOOGLE, "ana@example.com", "João D'Ávila", "p"),
        )
        self.assertEqual(info.suggested_username, "JoaoDAvila")

    def test_invalid_expired_or_foreign_tickets_are_400(self):
        """Garbage, expired, another purpose, a session token, missing claims"""
        expired = jwt.encode(
            {"purpose": "social_signup", "provider": "google", "subject": "1",
             "email": "a@example.com",
             "exp": datetime.now(timezone.utc) - timedelta(minutes=1)},
            SECRET, algorithm="HS256")
        reset = SecurityService.create_password_reset_token("a@example.com", "hash")
        session = SecurityService.create_json_web_token("a@example.com", 60)
        no_email = jwt.encode(
            {"purpose": "social_signup", "provider": "google", "subject": "1",
             "exp": datetime.now(timezone.utc) + timedelta(minutes=5)},
            SECRET, algorithm="HS256")
        bad_provider = self.ticket(provider="github")

        for ticket in ("garbage", expired, reset, session, no_email, bad_provider):
            with self.subTest(ticket=ticket[:20]):
                with self.assertRaises(UserException) as caught:
                    self.sut.get_signup_info(ticket)

                self.assertEqual(caught.exception.error_message, SIGNUP_EXPIRED)
                self.assertEqual(caught.exception.status_code, 400)

    def test_suggestion_rules(self):
        """No accents, only letters digits . _, cut at 100, completed to 5"""
        cases = {
            "Ana Souza": "AnaSouza",
            "José Ñandú": "JoseNandu",
            "ana.souza_99!": "ana.souza_99",
            "Al": "Al123",
            "": "jogador",
            None: "jogador",
            "日本語": "jogador",
            "x" * 150: "x" * 100,
            "a b": "ab123",
            # A name the signup would refuse is not suggested.
            "Hitler Oficial": "jogador",
            "h i t l e r": "jogador",
            "Cássio Pinto": "CassioPinto",
            # The name of the provider is refused where the suggestion made of it would not be...
            "卐 Loja": "jogador",
            # ...and the suggestion is refused where the name of the provider would not be.
            "Hit日ler": "jogador",
        }

        for name, expected in cases.items():
            with self.subTest(name=name):
                self.assertEqual(SocialLoginService.suggest_username(name), expected)

    def test_the_filter_reads_at_most_255_characters_of_the_name_of_the_provider(self):
        with patch("application.services.social_login_service.find_offense") as find:
            find.return_value = None

            SocialLoginService.suggest_username("a" * 300)

        for call in find.call_args_list:
            self.assertLessEqual(len(call.args[0]), 255)

        self.assertEqual(find.call_args_list[0].args[0], "a" * 255)

    def test_the_cut_of_the_name_of_the_provider_is_at_255_exactly(self):
        """A term that ends at the 255th character is read; one that starts at the 256th is not"""
        self.assertEqual(SocialLoginService.suggest_username("x" * 250 + " puta"), "jogador")
        self.assertEqual(
            SocialLoginService.suggest_username("x" * 255 + " puta"), "x" * 100
        )
        self.assertEqual(
            SocialLoginService.suggest_username("x" * 254 + " puta"), "x" * 100
        )

    def test_a_name_of_thousands_of_characters_is_cut_before_anything_reads_it(self):
        """No clock: whatever the size of the name, the filter is given at most 255 characters"""
        with patch("application.services.social_login_service.find_offense") as find:
            find.return_value = None

            for name in ("a" * 3000, "\ufdfa" * 3000, "h!1|" * 750, "a b " * 750):
                find.reset_mock()

                with self.subTest(name=name[:6]):
                    self.assertTrue(SocialLoginService.suggest_username(name))
                    self.assertTrue(find.called)

                    for call in find.call_args_list:
                        self.assertLessEqual(len(call.args[0]), 255)

    def test_the_cut_of_the_provider_name_keeps_what_comes_before_it(self):
        self.assertEqual(
            SocialLoginService.suggest_username("x" * 255 + "Hitler"), "x" * 100
        )
        self.assertEqual(SocialLoginService.suggest_username("Hitler" + "x" * 3000), "jogador")


class TestCompleteSignup(SocialLoginTestCase):
    """POST of the ticket"""

    def setUp(self):
        super().setUp()
        self.identities.create_account.side_effect = lambda **kwargs: kwargs["user"].model_copy(
            update={"id": 99}
        )

    def signup(self, account_type=AccountType.PLAYER, ticket=None, **changes):
        """Complete the signup of the default ticket."""
        args = {"username": "ana_souza", "phone": "51999999999"}
        return self.sut.complete_signup(
            ticket=ticket or self.ticket(), account_type=account_type, **{**args, **changes}
        )

    def test_player_is_created_confirmed_with_player_profile_and_logged_in(self):
        """status true, the email of the provider, a player profile, a session token"""
        token = self.signup()

        created = self.identities.create_account.call_args.kwargs
        self.assertTrue(created["with_player_profile"])
        self.assertEqual(
            (created["user"].name, created["user"].phone, created["user"].email,
             created["user"].status),
            ("ana_souza", "51999999999", "ana@example.com", True),
        )
        self.assertEqual(created["profile"], _profile(picture=None))
        self.assertEqual(SecurityService.decode_token(token)["sub"], "ana@example.com")

    def test_the_session_of_a_new_account_names_it(self):
        """The guard refuses a token without `uid`, so a signup that logs the person in with
        one would leave the new account signed out right after it was created (id 99 here)"""
        token = self.signup()

        self.assertEqual(SecurityService.decode_token(token)["uid"], 99)

    def test_organizer_is_created_without_player_profile(self):
        """Like the e-mail signup: the account alone"""
        self.signup(account_type=AccountType.ORGANIZER)

        self.assertFalse(self.identities.create_account.call_args.kwargs["with_player_profile"])

    def test_the_password_is_a_random_hash_nobody_knows(self):
        """A bcrypt hash that differs per account and matches no obvious value"""
        self.signup()
        self.signup()

        first, second = [
            call.kwargs["user"].password for call in self.identities.create_account.call_args_list
        ]
        self.assertTrue(first.startswith("$2b$"))
        self.assertNotEqual(first, second)
        for guess in ("", "ana_souza", "ana@example.com", "51999999999", "senha1234"):
            self.assertFalse(SecurityService.verify_password(guess, first))

    def test_bad_ticket_is_400_and_nothing_is_written(self):
        """Expired, or of another purpose"""
        with self.assertRaises(UserException) as caught:
            self.signup(ticket=SecurityService.create_json_web_token("ana@example.com", 60))

        self.assertEqual(caught.exception.error_message, SIGNUP_EXPIRED)
        self.identities.create_account.assert_not_called()

    def test_identity_already_linked_is_409(self):
        """The same ticket used twice"""
        self.identities.get_user_by_identity.return_value = _user()

        with self.assertRaises(ConflictException) as caught:
            self.signup()

        self.assertEqual(caught.exception.error_message, SIGNUP_CONFLICT)
        self.assertEqual(caught.exception.status_code, 409)
        self.identities.create_account.assert_not_called()

    def test_email_that_became_taken_is_409(self):
        """Someone signed up with it since the ticket was minted, deleted accounts included"""
        self.users.find_by_email_any_state.return_value = _user(email="Ana@Example.com")

        with self.assertRaises(ConflictException):
            self.signup()

        self.identities.create_account.assert_not_called()

    def test_a_race_lost_at_the_constraint_is_409(self):
        """Two posts at once: the database refuses the second"""
        self.identities.create_account.side_effect = DuplicateRecordException("unique")

        with self.assertRaises(ConflictException) as caught:
            self.signup()

        self.assertEqual(caught.exception.error_message, SIGNUP_CONFLICT)


class TestTicketIsNotASession(SocialLoginTestCase):
    """Neither the ticket nor the login code can be used as a session"""

    def test_decode_token_refuses_the_ticket(self):
        """The check every protected route goes through"""
        with self.assertRaises(InvalidEmailException):
            SecurityService.decode_token(self.ticket())

    def test_the_login_code_is_not_a_jwt_at_all(self):
        """It is random bytes: decoding it fails like any garbage"""
        self.identities.get_user_by_identity.return_value = _user()
        self.client.fetch_profile.return_value = _profile()
        state = SecurityService.create_oauth_state_token("google")
        code = self.sut.handle_callback(
            "google", code="c", state=state, cookie_state=state, error=None
        ).code
        self.assertIsNotNone(code)

        with self.assertRaises(InvalidEmailException):
            SecurityService.decode_token(code)
