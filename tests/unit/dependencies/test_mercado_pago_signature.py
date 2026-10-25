"""
@module: test_mercado_pago_signature
"""

import hashlib
import hmac
from unittest import TestCase

from api.validation.mercado_pago_signature import is_valid_signature

SECRET = "webhook-secret"
REQUEST_ID = "req-1"
DATA_ID = "123"
TS = "1704908010"


def _sign(data_id=DATA_ID, request_id=REQUEST_ID, ts=TS, secret=SECRET) -> str:
    """Sign a notification the way the gateway does"""
    manifest = f"id:{data_id};request-id:{request_id};ts:{ts};"
    digest = hmac.new(secret.encode(), manifest.encode(), hashlib.sha256).hexdigest()
    return f"ts={ts},v1={digest}"


class TestMercadoPagoSignature(TestCase):
    """Test is_valid_signature"""

    def _check(self, **overrides) -> bool:
        """Check a signature, every part right unless overridden"""
        values = {
            "secret": SECRET,
            "signature": _sign(),
            "request_id": REQUEST_ID,
            "data_id": DATA_ID,
            **overrides,
        }
        return is_valid_signature(**values)

    def test_valid_signature(self):
        """A notification signed with the secret is accepted"""
        self.assertTrue(self._check())

    def test_signature_with_spaces(self):
        """Spaces around the parts of the header are ignored"""
        self.assertTrue(self._check(signature=_sign().replace(",", ", ")))

    def test_wrong_secret(self):
        """A notification signed with another secret is refused"""
        self.assertFalse(self._check(signature=_sign(secret="other")))

    def test_tampered_data_id(self):
        """Changing the payment id breaks the signature"""
        self.assertFalse(self._check(data_id="999"))

    def test_tampered_request_id(self):
        """Changing the request id breaks the signature"""
        self.assertFalse(self._check(request_id="req-2"))

    def test_alphanumeric_data_id_is_lowercased(self):
        """The gateway signs an alphanumeric id in lowercase"""
        self.assertTrue(
            self._check(data_id="ABC123", signature=_sign(data_id="abc123"))
        )

    def test_missing_parts(self):
        """Any missing part, including an unset secret, refuses the call"""
        for field in ("secret", "signature", "request_id", "data_id"):
            with self.subTest(field=field):
                self.assertFalse(self._check(**{field: None}))

    def test_unset_secret_refuses_a_signature_made_with_an_empty_key(self):
        """An unset secret is not an empty key anyone can sign with"""
        for secret in (None, ""):
            with self.subTest(secret=secret):
                self.assertFalse(self._check(secret=secret, signature=_sign(secret="")))

    def test_non_ascii_hash_is_refused(self):
        """A forged hash with non-ASCII characters is refused, not a crash"""
        self.assertFalse(self._check(signature=f"ts={TS},v1=\xe9"))

    def test_malformed_header(self):
        """A header without ts or v1 is refused"""
        for header in ("garbage", f"ts={TS}", "v1=abc"):
            with self.subTest(header=header):
                self.assertFalse(self._check(signature=header))
