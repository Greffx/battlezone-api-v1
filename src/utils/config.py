"""
@module: api config class
"""
import os


class ApiConfig:
    """
    API Configuration parameters
    """

    @classmethod
    def db_host(cls) -> str:
        """db host"""
        return os.getenv("DB_HOST", "localhost")

    @classmethod
    def db_port(cls) -> str:
        """db port"""
        return os.getenv("DB_PORT", "5432")

    @classmethod
    def db_name(cls) -> str:
        """db name"""
        return os.getenv("DB_NAME", "battlezonedb")

    @classmethod
    def db_user(cls) -> str:
        """db user"""
        return os.getenv("DB_USER", "postgres")

    @classmethod
    def db_password(cls) -> str:
        """db password"""
        return os.getenv("DB_PASSWORD", "1234")

    @classmethod
    def resend_api_key(cls) -> str:
        """resend api key"""
        return os.getenv("RESEND_API_KEY")

    @classmethod
    def jwt_secret_key(cls) -> str:
        """jwt secret key"""
        return os.getenv("JWT_SECRET_KEY")

    @classmethod
    def verification_link(cls) -> str:
        """verification link"""
        return os.getenv("VERIFICATION_LINK", "http://localhost:8000")

    @classmethod
    def email_sender(cls):
        """Email sender"""
        return os.getenv("EMAIL_SENDER", "onboarding@resend.dev")

    @classmethod
    def abacate_pay_key(cls):
        """AbatePay key"""
        return os.getenv("ABACATE_PAY_KEY")

