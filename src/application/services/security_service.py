"""
@module: user service class
"""

from passlib.context import CryptContext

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
