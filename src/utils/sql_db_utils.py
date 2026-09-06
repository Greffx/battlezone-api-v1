"""
@module: sql db utils
"""

import os
import psycopg2
from psycopg2.extras import RealDictCursor


class DbUtils:
    """Database Utilities"""

    # pylint: disable=too-few-public-methods
    @classmethod
    def connect(cls):
        """Connect to the PostgreSQL database server"""

        return psycopg2.connect(
            host=os.getenv("DB_HOST", "localhost"),
            port=os.getenv("DB_PORT", "5432"),
            dbname=os.getenv("DB_NAME", "battlezonedb"),
            user=os.getenv("DB_USER", "postgres"),
            password=os.getenv("DB_PASSWORD", "1234"),
            cursor_factory=RealDictCursor
        )
