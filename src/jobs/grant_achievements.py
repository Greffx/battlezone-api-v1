"""
@module: grant achievements

Command line job: count every player over the finished tournaments they played and
give them the items their rules earn (see AchievementsService.grant_everyone). Run it
by hand once after the deploy; it is idempotent, so running it again gives nothing:

    python src/jobs/grant_achievements.py

It sends no notification: telling everybody at once about old results would be a flood
of bells. It exits 0 when it ran and 1 when the database failed.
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
from application.services.achievements_service import AchievementsService
from utils.sql_db_utils import DbUtils

logger = logging.getLogger("jobs.grant_achievements")


def main(argv: Optional[list[str]] = None) -> int:
    """Run one pass over every player on one connection, closed at the end.

    Args:
        argv (Optional[list[str]]): the arguments, none are accepted
    Returns:
        int: the exit code, 0 on success and 1 on failure
    """
    parser = argparse.ArgumentParser(description="Give the achievements the players earned.")
    parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s | %(levelname)-7s | %(message)s", force=True
    )

    try:
        with DbUtils.shared():
            unlocked = AchievementsService().grant_everyone()

        logger.info("Done: %s item(s) given.", len(unlocked))

        return 0
    except Exception as exc:  # pylint: disable=broad-exception-caught
        logger.error("The achievements run failed: %s", exc)

        return 1


if __name__ == "__main__":
    sys.exit(main())
