"""
@module: flagged content repository
"""

import logging
from typing import Optional

from infrastructure.db.queries.flagged_content_queries import LIST_PUBLIC_NAMES
from utils.exceptions.common_exceptions import RepositoryException
from utils.sql_db_utils import DbUtils

logger = logging.getLogger(__name__)


class FlaggedContentRepository:
    """Flagged content repository class: read only, it never writes"""

    def __init__(self, connection: Optional[DbUtils] = None):
        self._conn = connection or DbUtils.connect()

    def list_public_names(self) -> list[dict]:
        """Every stored name of the six kinds the filter of names looks at

        Returns:
            list[dict]: rows with `kind`, `id` and `name`
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(LIST_PUBLIC_NAMES)

                return cur.fetchall()
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(f"Error while listing the public names: {exc}") from exc
