"""
@module: datetime utils
"""

import time
from datetime import datetime
from zoneinfo import ZoneInfo

# The platform serves Brazilian card game stores, and every date it stores is
# a wall clock date: a tournament at 19:00 happens at 19:00 for the store, the
# players and the staff. The columns are TIMESTAMP without a zone, so "now"
# has to mean the same thing everywhere, no matter the timezone of the machine
# running the API. A container on UTC would otherwise be three hours ahead of
# what the store typed.
APP_TIMEZONE = ZoneInfo("America/Sao_Paulo")


def now() -> datetime:
    """Current wall clock time of the platform, without a timezone attached.

    Naive on purpose: it has to compare against the TIMESTAMP columns, which
    carry no zone either. Use this instead of datetime.now() everywhere.

    Returns:
        datetime: current time in the platform timezone, naive
    """
    return datetime.now(APP_TIMEZONE).replace(tzinfo=None)


def now_ms() -> int:
    """Milliseconds since the epoch, the unit of the browser clock (Date.now()).

    Returns:
        int: current time of the server in milliseconds
    """
    return int(time.time() * 1000)
