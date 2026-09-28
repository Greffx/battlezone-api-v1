"""
@module: user service class
"""
from datetime import datetime, timedelta, timezone

import jwt
from passlib.context import CryptContext

from utils.config import ApiConfig
from utils.exceptions.common_exceptions import InvalidEmailException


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
    def create_json_web_token(email: str, time: int) -> str:
        """Create jwt token

        Args:
            email (str): email
            time (int): time to live
        Returns:
            str: jwt token
        """
        expire = datetime.now(timezone.utc) + timedelta(minutes=time)
        payload = {"sub": email, "exp": expire}

        return jwt.encode(payload, ApiConfig.jwt_secret_key(), algorithm="HS256")

    @staticmethod
    def decode_token(token: str) -> bool:
        """decode token

        Args:
            token (str): coded jwt token
        Returns:
            bool: True or False
        """
        try:
            return jwt.decode(token, ApiConfig.jwt_secret_key(), algorithms=["HS256"])
        except jwt.ExpiredSignatureError as exc:
            raise InvalidEmailException("Expired token.") from exc
        except jwt.InvalidTokenError as exc:
            raise InvalidEmailException("Invalid token.") from exc
