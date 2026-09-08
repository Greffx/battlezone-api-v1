"""
@module: test security service
"""
from unittest import TestCase

from application.services.security_service import SecurityService


class TestSecurityService(TestCase):
    """Test SecurityService class"""

    def setUp(self):
        self.sut = SecurityService()

    def test_hash_password_generates_different_hashes(self):
        """Test that hashing the same password twice generates different hashes (due to salt)."""

        password = "mysecret"

        hash1 = self.sut.hash_password(password)
        hash2 = self.sut.hash_password(password)

        self.assertNotEqual(hash1, hash2)
        self.assertTrue(hash1.startswith("$2b$"))  # bcrypt prefix
        self.assertTrue(hash2.startswith("$2b$"))

    def test_verify_password_success(self):
        """Test that verify_password returns True for correct password."""

        password = "mysecret"

        hashed = self.sut.hash_password(password)

        result = self.sut.verify_password(password, hashed)
        self.assertTrue(result)

    def test_verify_password_failure(self):
        """Test that verify_password returns False for wrong password."""

        password = "mysecret"

        hashed = self.sut.hash_password(password)

        result = self.sut.verify_password("wrongpassword", hashed)
        self.assertFalse(result)
