"""
@module: test_payment_account
"""

from datetime import datetime, timedelta
from unittest import TestCase
from unittest.mock import patch

from cryptography.fernet import Fernet, InvalidToken

from application.domain.enums.notification_type import NotificationType
from application.domain.models.payment_account import PaymentAccount
from utils import token_cipher

NOW = datetime(2026, 10, 26, 12)


def _account(expires_at: datetime) -> PaymentAccount:
    """Build an account expiring at this moment."""
    return PaymentAccount(
        company_id=10,
        mp_user_id=1,
        access_token="a",
        refresh_token="r",
        expires_at=expires_at,
    )


class TestPaymentAccount(TestCase):
    """Test PaymentAccount.needs_refresh"""

    def test_needs_refresh_inside_seven_days(self):
        """Less than seven days left, or already expired, renews"""
        for left in (timedelta(days=7) - timedelta(seconds=1), timedelta(0), -timedelta(days=1)):
            with self.subTest(left=left):
                self.assertTrue(_account(NOW + left).needs_refresh(NOW))

    def test_no_refresh_from_seven_days_on(self):
        """Seven days or more left keeps the token"""
        for left in (timedelta(days=7), timedelta(days=180)):
            with self.subTest(left=left):
                self.assertFalse(_account(NOW + left).needs_refresh(NOW))


class TestNeedsReconnect(TestCase):
    """Test PaymentAccount.needs_reconnect"""

    def test_a_good_connection_has_no_mark(self):
        """NULL is a connection that never fell"""
        self.assertFalse(_account(NOW).needs_reconnect)

    def test_a_marked_connection_needs_to_be_made_again(self):
        """Any moment in the mark says the connection fell"""
        account = _account(NOW).model_copy(update={"reconnect_required_at": NOW})

        self.assertTrue(account.needs_reconnect)


class TestTokenCipher(TestCase):
    """Test the token cipher"""

    def test_round_trip(self):
        """What is encrypted with the key decrypts back, and is not plain"""
        key = Fernet.generate_key().decode()

        with patch("utils.token_cipher.ApiConfig.mercado_pago_token_key", return_value=key):
            encrypted = token_cipher.encrypt("APP_USR-secret")

            self.assertNotIn("APP_USR-secret", encrypted)
            self.assertEqual(token_cipher.decrypt(encrypted), "APP_USR-secret")

    def test_another_key_cannot_decrypt(self):
        """A token encrypted with one key is refused by another"""
        with patch(
            "utils.token_cipher.ApiConfig.mercado_pago_token_key",
            return_value=Fernet.generate_key().decode(),
        ):
            encrypted = token_cipher.encrypt("APP_USR-secret")

        with patch(
            "utils.token_cipher.ApiConfig.mercado_pago_token_key",
            return_value=Fernet.generate_key().decode(),
        ):
            with self.assertRaises(InvalidToken):
                token_cipher.decrypt(encrypted)


class TestPaymentConnectionLostType(TestCase):
    """Test the notification type of a lost connection"""

    def test_the_stored_value_is_stable(self):
        """The bell of the front filters on this exact text"""
        self.assertEqual(NotificationType.PAYMENT_CONNECTION_LOST.value, "payment_connection_lost")
