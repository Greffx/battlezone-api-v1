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
        return os.getenv("DB_HOST", "localhost")

    @classmethod
    def db_port(cls) -> str:
        return os.getenv("DB_PORT", "5432")

    @classmethod
    def db_name(cls) -> str:
        return os.getenv("DB_HOST", "battlezonedb")

    @classmethod
    def db_user(cls) -> str:
        return os.getenv("DB_USER", "postgres")

    @classmethod
    def db_password(cls) -> str:
        return os.getenv("DB_PASSWORD", "1234")

    @classmethod
    def resend_api_key(cls) -> str:
        return os.getenv("RESEND_API_KEY")

    @classmethod
    def jwt_secret_key(cls) -> str:
        return os.getenv("JWT_SECRET_KEY")

    @classmethod
    def verification_link(cls) -> str:
        return os.getenv("VERIFICATION_LINK", "http://0.0.0.0:8000")
