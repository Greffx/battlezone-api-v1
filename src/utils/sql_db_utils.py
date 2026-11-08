"""
@module: sql db utils
"""

import os
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator, Optional

import psycopg2
from psycopg2.extras import RealDictCursor

from utils.datetime_utils import APP_TIMEZONE


class _SharedConnection:
    """The one connection that every repository built inside a scope receives.

    It is opened on first use, by whichever thread asks first, and closed with
    the scope. Once closed it hands out nothing, so a late caller connects alone.
    """

    def __init__(self):
        self._connection = None
        self._closed = False
        self._lock = threading.Lock()

    def get(self):
        """The connection of the scope, opened now when nobody asked before it.

        Returns:
            The open connection, None when the scope already ended
        """
        with self._lock:
            if self._closed:
                return None

            if self._connection is None:
                self._connection = DbUtils.open()

            return self._connection

    def close(self) -> None:
        """Close the connection, if it was ever opened; an open transaction is rolled back."""
        with self._lock:
            self._closed = True

            if self._connection is not None:
                self._connection.close()


# Set for the length of a request, or of a job run; None outside of them.
_shared: ContextVar[Optional[_SharedConnection]] = ContextVar("shared_connection", default=None)


class DbUtils:
    """Database Utilities"""

    # pylint: disable=too-few-public-methods
    @classmethod
    def connect(cls):
        """Connect to the PostgreSQL database server

        Inside `shared()` every call answers with the same connection, so a
        service that builds a dozen repositories holds one connection and not
        a dozen. Outside of it each call opens a connection of its own.
        """
        scope = _shared.get()
        connection = scope.get() if scope else None

        return connection or cls.open()

    @classmethod
    def open(cls):
        """Open a new connection to the PostgreSQL database server"""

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

    @classmethod
    @contextmanager
    def shared(cls) -> Iterator[None]:
        """Give every repository built inside the block the same connection.

        The connection is returned at the end, an error included, and what was
        not committed is discarded. A repository that commits ends the
        transaction of all the others, so a flow that holds a lock across two
        repositories commits only when it is done with both.

        Reentrant: inside a scope already open (a request) the block uses that
        scope's connection and leaves closing it to whoever opened it.
        """
        if _shared.get() is not None:
            yield
            return

        scope = _SharedConnection()
        token = _shared.set(scope)

        try:
            yield
        finally:
            _shared.reset(token)
            scope.close()


async def request_connection():
    """Dependency of the app: every route builds its repositories on one connection.

    Its exit runs after the response and the background tasks, which is when the
    connection goes back.
    """
    # Must stay `async`: a sync dependency runs on a thread with a copy of the context,
    # and the scope set there would die with the copy before the route sees it.

    # A request never takes the scope it finds: uvicorn starts the next request of a connection
    # from the context of the previous one, while that one still runs its background tasks, and
    # the scope inherited that way is closed under the new request.
    token = _shared.set(None)

    try:
        with DbUtils.shared():
            yield
    finally:
        _shared.reset(token)
