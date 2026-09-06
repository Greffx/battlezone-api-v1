"""
@module: user service class
"""

from passlib.context import CryptContext

class SecurityService:
    """Security Service class"""

    pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

    @staticmethod
    def hash_password(password: str) -> str:
        return SecurityService.pwd_context.hash(password)

    @staticmethod
    def verify_password(plain_password: str, hashed_password: str) -> bool:
        return SecurityService.pwd_context.verify(plain_password, hashed_password)
