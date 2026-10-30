"""
@module: sync pokemon catalog

Command line job: download the whole Pokémon catalog from TCGdex into the
database (see CardCatalogService). Run it by hand or from cron:

    python src/jobs/sync_pokemon_catalog.py [--force]

It reads the same DB_* variables as the API. It exits 0 when it synchronized,
when the catalog was recent or when another run held the lock, and 1 on a failure.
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
from application.services.card_catalog_service import CardCatalogService
from infrastructure.repositories.cards_repository import CardsRepository
from utils.sql_db_utils import DbUtils

logger = logging.getLogger("jobs.sync_pokemon_catalog")


def main(argv: Optional[list[str]] = None) -> int:
    """Run the synchronization on a connection of its own, closed at the end.

    Args:
        argv (Optional[list[str]]): the arguments, the command line when None
    Returns:
        int: the exit code, 0 on success and 1 on failure
    """
    parser = argparse.ArgumentParser(description="Synchronize the Pokémon card catalog.")
    parser.add_argument(
        "--force", action="store_true", help="synchronize even if the last one is recent"
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s | %(levelname)-7s | %(message)s", force=True
    )
    connection = None

    try:
        connection = DbUtils.connect()
        outcome = CardCatalogService(repo=CardsRepository(connection)).sync(force=args.force)
        logger.info("Done: %s.", outcome.value)

        return 0
    except Exception as exc:  # pylint: disable=broad-exception-caught
        # The service logged the traceback; the exit code is what cron sees.
        logger.error("The Pokemon catalog synchronization failed: %s", exc)

        return 1
    finally:
        if connection is not None:
            connection.close()


if __name__ == "__main__":
    sys.exit(main())
