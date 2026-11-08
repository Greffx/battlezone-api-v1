"""
@module: sync card catalogs

Command line job: download the whole catalog of every card game into the
database (see CardCatalogService). Run it by hand or from cron:

    python src/jobs/sync_card_catalogs.py [--force] [--game magic --game yugioh ...]

It reads the same DB_* variables as the API. A game is only downloaded when the last
complete synchronization of some language of it is 15 days old or more, or does not exist;
`--force` ignores that, and `--game` (repeatable) limits the run to the games named. It
exits 0 when every game synchronized or was up to date, and 1 when some game failed or was
held by another run (a run stuck holding the lock): that game is tried again on the next run,
and the others are not affected.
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
from application.domain.enums.card_game import CardGame
from application.domain.enums.catalog_sync_outcome import CatalogSyncOutcome
from application.services.card_catalog_service import CardCatalogService
from infrastructure.repositories.cards_repository import CardsRepository
from utils.sql_db_utils import DbUtils

logger = logging.getLogger("jobs.sync_card_catalogs")


def main(argv: Optional[list[str]] = None) -> int:
    """Run the synchronization on a connection of its own, closed at the end.

    Args:
        argv (Optional[list[str]]): the arguments, the command line when None
    Returns:
        int: the exit code, 0 when no game failed or was held by another run, 1 when one was
    """
    parser = argparse.ArgumentParser(description="Synchronize the card catalogs of the games.")
    parser.add_argument(
        "--force", action="store_true", help="synchronize even if the last one is recent"
    )
    parser.add_argument(
        "--game",
        action="append",
        choices=[game.value for game in CardGame],
        help="synchronize only this game (repeat for more); every game when omitted",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s | %(levelname)-7s | %(message)s", force=True
    )
    connection = None

    try:
        connection = DbUtils.connect()
        outcomes = CardCatalogService(repo=CardsRepository(connection)).sync(
            force=args.force, games=[CardGame(name) for name in args.game or CardGame]
        )
        done = ", ".join(f"{game.value} {outcome.value}" for game, outcome in outcomes.items())
        logger.info("Done: %s.", done)

        stopped = {CatalogSyncOutcome.FAILED, CatalogSyncOutcome.BUSY}

        return 1 if stopped & set(outcomes.values()) else 0
    except Exception as exc:  # pylint: disable=broad-exception-caught
        # No connection to the database at all; the games log their own failures.
        logger.error("The card catalog synchronization failed: %s", exc)

        return 1
    finally:
        if connection is not None:
            connection.close()


if __name__ == "__main__":
    sys.exit(main())
