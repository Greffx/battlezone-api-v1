"""
@module: sql db utils
"""

import os
import psycopg2
from psycopg2.extras import RealDictCursor

from utils.datetime_utils import APP_TIMEZONE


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
            cursor_factory=RealDictCursor,
            # The session timezone is what CURRENT_TIMESTAMP and NOW() use when
            # they land in a TIMESTAMP column. Without it a container on UTC
            # writes defaults three hours ahead of what the API calls "now".
            options=f"-c timezone={APP_TIMEZONE.key}",
        )
