"""
@module: advance waitlists

Command line job: hand the free seats of the tournaments to the first of each
waitlist and expire the offers whose 20 minutes ran out (see
RegistrationsService.advance_waitlists). Run it by hand or from cron, once a
minute:

    python src/jobs/advance_waitlists.py

It reads the same DB_* and RESEND_* variables as the API. It exits 0 when it ran
and when another run held the lock, and 1 when the database failed or a
tournament could not be advanced. It writes a line only when there was something
to do, so the log of a minute-by-minute cron does not grow with idle runs.
"""

import argparse
import logging
import os
import sys
from typing import Optional

_SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

# pylint: disable=wrong-import-position
from application.services.registrations_service import RegistrationsService
from infrastructure.repositories.registrations_repository import RegistrationsRepository
from utils.sql_db_utils import DbUtils

logger = logging.getLogger("jobs.advance_waitlists")


def main(argv: Optional[list[str]] = None) -> int:
    """Run one pass over the waitlists on a connection of its own, closed at the end.

    Args:
        argv (Optional[list[str]]): the arguments, none are accepted
    Returns:
        int: the exit code, 0 on success and 1 on failure
    """
    parser = argparse.ArgumentParser(description="Advance the waitlists of the tournaments.")
    parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s | %(levelname)-7s | %(message)s", force=True
    )
    connection = None

    try:
        connection = DbUtils.connect()
        run = RegistrationsService(repo=RegistrationsRepository(connection)).advance_waitlists()

        if run is None:
            return 0

        if run.offered or run.expired or run.failed:
            logger.info(
                "Done: %s tournament(s), %s offer(s) made, %s offer(s) expired, %s failed.",
                run.tournaments, run.offered, run.expired, run.failed,
            )

        return 1 if run.failed else 0
    except Exception as exc:  # pylint: disable=broad-exception-caught
        # The service logged the traceback; the exit code is what cron sees.
        logger.error("The waitlist run failed: %s", exc)

        return 1
    finally:
        if connection is not None:
            connection.close()


if __name__ == "__main__":
    sys.exit(main())
