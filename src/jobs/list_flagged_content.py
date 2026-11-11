"""
@module: list flagged content

Command line job, read only: lists the names and pictures already stored that the filters of
today (offensive names, adult images) would refuse, so the owner decides what to do with them.
It changes nothing and warns nobody. One line per item, separated by tabs:

    kind  id  name or path  reason

The reason is the category of the term (profanity, nazism, racism, xenophobia, homophobia,
grave_crime) or the class and score of the detection. Run it by hand, from the root:

    python src/jobs/list_flagged_content.py            # names and pictures
    python src/jobs/list_flagged_content.py --names    # only the names, no model needed

It exits 0 when it finished and 1 when the database or the model failed.
"""

import argparse
import json
import logging
import os
import sys
import unicodedata
from typing import Optional

_SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

# pylint: disable=wrong-import-position
from application.domain.models.flagged_item import FlaggedItem
from application.services.flagged_content_service import FlaggedContentService
from utils.sql_db_utils import DbUtils

logger = logging.getLogger("jobs.list_flagged_content")


def _printable(text: str) -> str:
    """The text with what bends it written out: a text-direction override (U+202E) would turn the
    lines of the report around, and a line separator would cut one in two."""
    return "".join(
        f"\\u{ord(char):04x}" if unicodedata.category(char) in {"Cf", "Zl", "Zp", "Cc"} else char
        for char in text
    )


def _line(item: FlaggedItem) -> str:
    """One line of the listing; the value is quoted so a tab or a break in a name stays in it."""
    quoted = _printable(json.dumps(item.value, ensure_ascii=False))

    return "\t".join([item.kind, str(item.ref), quoted, item.reason])


def main(argv: Optional[list[str]] = None) -> int:
    """List what is flagged on one connection, closed at the end.

    Args:
        argv (Optional[list[str]]): the arguments, `--names` is the only one
    Returns:
        int: the exit code, 0 when it finished and 1 on failure
    """
    parser = argparse.ArgumentParser(
        description="List the stored names and pictures that the filters would refuse."
    )
    parser.add_argument(
        "--names", action="store_true", help="only the names, the pictures are not read"
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s | %(levelname)-7s | %(message)s", force=True
    )

    try:
        with DbUtils.shared():
            service = FlaggedContentService()
            found = 0

            for item in service.list_flagged_names():
                print(_line(item))
                found += 1

            if not args.names:
                for item in service.list_flagged_images():
                    print(_line(item))
                    found += 1

        logger.info("Done: %s item(s) flagged.", found)

        return 0
    except Exception as exc:  # pylint: disable=broad-exception-caught
        logger.error("The listing failed: %s", exc)

        return 1


if __name__ == "__main__":
    sys.exit(main())
