"""
@module: user service class
"""
from datetime import datetime, timedelta, timezone

import jwt
from passlib.context import CryptContext

from application.domain.enums.token_types import TokenType
from utils.config import ApiConfig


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
    def create_json_web_token(
        email: str, time: int, token_type: TokenType = TokenType.ACCESS
    ) -> str:
        """Create jwt token

        The purpose travels inside the token, so an email confirmation link
        cannot be used as an access credential, and vice versa.

        Args:
            email (str): email
            time (int): time to live
            token_type (TokenType): what the token authorizes
        Returns:
            str: jwt token
        """
        expire = datetime.now(timezone.utc) + timedelta(minutes=time)
        payload = {"sub": email, "type": token_type.value, "exp": expire}

        return jwt.encode(payload, ApiConfig.jwt_secret_key(), algorithm="HS256")
