"""
@module: offer window

When the seat of a waitlist may be offered. Nobody is offered a seat in the
night: from 22:00 to 07:59:59 of the platform clock the seats wait, and they are
offered from 08:00. The 30 minutes of an offer only run outside that window, so
an offer made at 21:50 has 10 minutes until 22:00 and 20 more from 08:00.
"""

from datetime import datetime, time, timedelta

from application.domain.models.registration import OFFER_DURATION

# The night, as wall clock of the platform: it starts at QUIET_FROM and ends,
# the next morning, at QUIET_UNTIL (which is the first moment offers are made).
QUIET_FROM = time(22, 0)
QUIET_UNTIL = time(8, 0)


def in_quiet_hours(moment: datetime) -> bool:
    """Whether no offer may be made at this moment.

    Args:
        moment (datetime): wall clock time of the platform, naive
    Returns:
        bool: True from 22:00 to 07:59:59
    """
    return moment.time() >= QUIET_FROM or moment.time() < QUIET_UNTIL


def next_offer_time(moment: datetime) -> datetime:
    """The first moment an offer may be made, from this one on.

    Args:
        moment (datetime): wall clock time of the platform, naive
    Returns:
        datetime: the moment itself by day, 08:00 when it falls in the night
    """
    if not in_quiet_hours(moment):
        return moment

    morning = datetime.combine(moment.date(), QUIET_UNTIL)

    return morning if moment.time() < QUIET_UNTIL else morning + timedelta(days=1)


def offer_deadline(start: datetime, duration: timedelta = OFFER_DURATION) -> datetime:
    """When an offer made at this moment runs out, counting only the time outside the night.

    An offer is never made at night, but a start inside it is read as 08:00
    rather than refused, so the function answers for any moment.

    Args:
        start (datetime): when the offer begins, naive wall clock of the platform
        duration (timedelta): time the player has, 30 minutes by default
    Returns:
        datetime: the deadline, which is the plain sum when the offer ends before 22:00
    """
    begin = next_offer_time(start)
    night = datetime.combine(begin.date(), QUIET_FROM)
    left_today = night - begin

    if duration <= left_today:
        return begin + duration

    return datetime.combine(begin.date() + timedelta(days=1), QUIET_UNTIL) + (
        duration - left_today
    )
