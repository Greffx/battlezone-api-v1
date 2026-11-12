"""
@module: user service class
"""
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

import jwt
from passlib.context import CryptContext

from utils.config import ApiConfig
from utils.exceptions.common_exceptions import InvalidEmailException

PASSWORD_RESET_PURPOSE = "password_reset"
SOCIAL_SIGNUP_PURPOSE = "social_signup"
OAUTH_STATE_PURPOSE = "oauth_state"
EXPIRED_LINK_MESSAGE = "Este link venceu. Peça um novo."
INVALID_LINK_MESSAGE = (
    "Link inválido. Confira se copiou o endereço inteiro ou peça um novo."
)


class SecurityService:
    """Security Service class"""

    pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

    @staticmethod
    def hash_password(password: str) -> str:
        """Hash password

        Args:
            password: str password
        Returns:
            str: hashed password
        """
        return SecurityService.pwd_context.hash(password)

    @staticmethod
    def verify_password(plain_password: str, hashed_password: str) -> bool:
        """Verify password and hashed password

        Args:
            plain_password: str password
            hashed_password: str password
        Returns:
            bool: True or False
        """
        return SecurityService.pwd_context.verify(plain_password, hashed_password)

    @staticmethod
    def create_json_web_token(email: str, time: int, user_id: Optional[int] = None) -> str:
        """Create jwt token

        Args:
            email (str): email
            time (int): time to live
        Returns:
            str: jwt token
        """
        expire = datetime.now(timezone.utc) + timedelta(minutes=time)
        payload = {"sub": email, "exp": expire}

        # A session token also names the account, not only the email: an email can be
        # freed by a deleted account and signed up again, and the old token must not
        # open the new account. Email confirmation links carry no `uid`.
        if user_id is not None:
            payload["uid"] = user_id

        return jwt.encode(payload, ApiConfig.jwt_secret_key(), algorithm="HS256")

    @staticmethod
    def password_fingerprint(password_hash: str) -> str:
        """Short HMAC of a password hash, safe to put inside a token

        The reset link carries it, so changing the password (which changes the
        hash) is what makes the link stop working, with no table to track it.
        The hash itself never leaves the database.

        Args:
            password_hash (str): bcrypt hash currently stored for the account
        Returns:
            str: first 16 hex characters of the HMAC-SHA256
        """
        key = ApiConfig.jwt_secret_key().encode()

        return hmac.new(key, password_hash.encode(), hashlib.sha256).hexdigest()[:16]

    @staticmethod
    def fingerprint_matches(fingerprint: object, password_hash: str) -> bool:
        """Whether a token fingerprint belongs to the password hash stored now

        Args:
            fingerprint (object): `pwd` claim of the token, of any type
            password_hash (str): bcrypt hash currently stored for the account
        Returns:
            bool: True when the token was minted for this very hash
        """
        return isinstance(fingerprint, str) and hmac.compare_digest(
            fingerprint, SecurityService.password_fingerprint(password_hash)
        )

    @staticmethod
    def create_password_reset_token(email: str, password_hash: str) -> str:
        """Create the 30 minutes token of the password reset link

        Args:
            email (str): account email
            password_hash (str): bcrypt hash currently stored for the account
        Returns:
            str: jwt token, accepted only by decode_password_reset_token
        """
        payload = {
            "sub": email,
            "exp": datetime.now(timezone.utc) + timedelta(minutes=30),
            "purpose": PASSWORD_RESET_PURPOSE,
            "pwd": SecurityService.password_fingerprint(password_hash),
        }

        return jwt.encode(payload, ApiConfig.jwt_secret_key(), algorithm="HS256")

    @staticmethod
    def create_oauth_state_token(provider: str) -> str:
        """Sign the 10 minute state that ties a callback to this browser and provider.

        Args:
            provider (str): provider whose authorization page the browser will open
        Returns:
            str: signed state, also kept in the HttpOnly cookie
        """
        payload = {
            "purpose": OAUTH_STATE_PURPOSE,
            "provider": provider,
            "nonce": secrets.token_urlsafe(32),
            "exp": datetime.now(timezone.utc) + timedelta(minutes=10),
        }

        return jwt.encode(payload, ApiConfig.jwt_secret_key(), algorithm="HS256")

    @staticmethod
    def decode_oauth_state_token(token: str, provider: str) -> dict:
        """Check the signature, expiry, purpose and provider of an OAuth state.

        Args:
            token (str): state echoed by the provider
            provider (str): provider of the callback
        Returns:
            dict: the validated state claims
        Raises:
            InvalidEmailException: invalid, expired or not a state for this provider
        """
        payload = SecurityService._decode(token)

        if (
            payload.get("purpose") != OAUTH_STATE_PURPOSE
            or payload.get("provider") != provider
            or not isinstance(payload.get("nonce"), str)
            or not payload["nonce"]
            or "exp" not in payload
        ):
            raise InvalidEmailException(INVALID_LINK_MESSAGE)

        return payload

    @staticmethod
    def create_social_signup_token(claims: dict) -> str:
        """Create the 30 minutes ticket of the "complete your signup" screen

        It carries what the provider said, so the screen and the signup need no
        table. It is never a session: decode_token refuses any `purpose`.

        Args:
            claims (dict): provider, subject, email, name and picture
        Returns:
            str: jwt token, accepted only by decode_social_signup_token
        """
        payload = {
            **claims,
            "exp": datetime.now(timezone.utc) + timedelta(minutes=30),
            "purpose": SOCIAL_SIGNUP_PURPOSE,
        }

        return jwt.encode(payload, ApiConfig.jwt_secret_key(), algorithm="HS256")

    @staticmethod
    def decode_social_signup_token(token: str) -> dict:
        """Decode the ticket of the "complete your signup" screen

        Args:
            token (str): coded jwt token
        Returns:
            dict: the payload
        Raises:
            InvalidEmailException: expired, invalid or not a social signup ticket
        """
        payload = SecurityService._decode(token)

        if payload.get("purpose") != SOCIAL_SIGNUP_PURPOSE:
            raise InvalidEmailException(INVALID_LINK_MESSAGE)

        return payload

    @staticmethod
    def decode_token(token: str) -> dict:
        """Decode a login or email confirmation token

        A token minted for another purpose (the password reset one) is
        refused, so it can not be used as a login.

        Args:
            token (str): coded jwt token
        Returns:
            dict: the payload
        Raises:
            InvalidEmailException: expired, invalid or minted for another purpose
        """
        payload = SecurityService._decode(token)

        if "purpose" in payload:
            raise InvalidEmailException(INVALID_LINK_MESSAGE)

        return payload

    @staticmethod
    def decode_password_reset_token(token: str) -> dict:
        """Decode the token of a password reset link

        Args:
            token (str): coded jwt token
        Returns:
            dict: the payload
        Raises:
            InvalidEmailException: expired, invalid or not a password reset token
        """
        payload = SecurityService._decode(token)

        if payload.get("purpose") != PASSWORD_RESET_PURPOSE:
            raise InvalidEmailException(INVALID_LINK_MESSAGE)

        return payload

    @staticmethod
    def _decode(token: str) -> dict:
        """Check signature and expiry of a token

        Args:
            token (str): coded jwt token
        Returns:
            dict: the payload
        Raises:
            InvalidEmailException: expired or invalid
        """
        try:
            return jwt.decode(token, ApiConfig.jwt_secret_key(), algorithms=["HS256"])
        except jwt.ExpiredSignatureError as exc:
            raise InvalidEmailException(EXPIRED_LINK_MESSAGE) from exc
        except jwt.InvalidTokenError as exc:
            raise InvalidEmailException(INVALID_LINK_MESSAGE) from exc
