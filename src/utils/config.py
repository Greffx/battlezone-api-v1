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
