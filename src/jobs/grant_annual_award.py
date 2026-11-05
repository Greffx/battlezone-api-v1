"""
@module: grant annual award

Command line job: hand the Champion set of a year to the top 3 of the Brazil ranking
(see AnnualAwardsService). Run by hand, never from cron, in the last two weeks of the
year the award is for:

    python src/jobs/grant_annual_award.py --year 2026 [--dry-run]

Only the real run is bound to 18/12 to 31/12 of that year (America/Sao_Paulo): outside it
the command refuses, writes nothing and exits 1. With --dry-run it prints what it would do,
writes nothing and tells nobody, on any day. Running it twice gives nothing new and tells
nobody again. It also exits 1 when the database failed.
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
from application.services.annual_awards_service import AnnualAwardsService
from utils.exceptions.common_exceptions import ConflictException
from utils.sql_db_utils import DbUtils

logger = logging.getLogger("jobs.grant_annual_award")


def main(argv: Optional[list[str]] = None) -> int:
    """Run the award of one year on one connection, closed at the end.

    Args:
        argv (Optional[list[str]]): the arguments (`--year`, `--dry-run`)
    Returns:
        int: the exit code, 0 on success, 1 when refused or on failure
    """
    parser = argparse.ArgumentParser(description="Hand out the Champion set of a year.")
    parser.add_argument("--year", type=int, required=True)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s | %(levelname)-7s | %(message)s", force=True
    )

    try:
        with DbUtils.shared():
            run = AnnualAwardsService().run(args.year, dry_run=args.dry_run)
    except ConflictException as exc:
        logger.error("Refused: %s", exc.error_message)

        return 1
    except Exception as exc:  # pylint: disable=broad-exception-caught
        logger.error("The annual award failed: %s", exc)

        return 1

    mode = "DRY RUN, nothing written" if run.dry_run else "done"
    print(f"Annual award {run.year} ({mode})")

    for winner in run.winners:
        gained = [item.slug for item in run.granted if item.player_id == winner.player_id]
        label = f"  #{winner.position} player {winner.player_id} {winner.name}:"
        print(label, gained or "nothing new")

    print(f"  notified players: {run.notified}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
