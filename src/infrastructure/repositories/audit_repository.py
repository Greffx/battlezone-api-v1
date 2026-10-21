"""
@module: audit repositories
"""

import logging
from typing import Iterable, Optional

from application.domain.enums.audit_entity import AuditEntity
from application.domain.models.audit import AuditEntry
from infrastructure.db.queries.audit_queries import (
    CREATE_AUDIT_ENTRY,
    GET_AUDIT_ENTRY_BY_ID,
    GET_LAST_AUDIT_ENTRY_ID,
    LIST_AUDIT_ENTRIES_BY_ENTITY,
    LIST_COMPANY_AUDIT_ENTRIES_BY_ORGANIZER,
)
from utils.datetime_utils import now
from utils.exceptions.common_exceptions import RepositoryException
from utils.sql_db_utils import DbUtils

logger = logging.getLogger(__name__)


class AuditRepository:
    """Audit repository class

    Reads only, and that is the whole shape of the feature: the log is written
    by whoever is changing the record, on the cursor that is changing it, so
    that an entry and the change it describes are one transaction. The two
    module functions below are what the other repositories use to do it; there
    is no `add_entry` here, because a caller that could write an entry on its
    own connection would be a caller that can write one without the change.

    Nothing in here updates or deletes. An undo writes a new entry.
    """

    def __init__(self, connection: Optional[DbUtils] = None):
        self._conn = connection or DbUtils.connect()

    def get_by_id(self, *, entry_id: int) -> Optional[AuditEntry]:
        """Read one entry of the log, with the name of who wrote it

        Args:
            entry_id (int): entry id
        Returns:
            Optional[AuditEntry]: entry, or None when there is no such entry
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(GET_AUDIT_ENTRY_BY_ID, {"id": entry_id})
                row = cur.fetchone()

                return AuditEntry.model_validate(row) if row else None
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(
                f"Error while reading an audit entry: {exc}"
            ) from exc

    def list_by_entity(self, *, entity: AuditEntity, entity_id: int) -> list[AuditEntry]:
        """List the history of one record, newest first

        Args:
            entity (AuditEntity): kind of record
            entity_id (int): id of the record
        Returns:
            list[AuditEntry]: entries, empty when nothing was ever logged
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    LIST_AUDIT_ENTRIES_BY_ENTITY,
                    {"entity": str(entity), "entity_id": entity_id},
                )

                return [AuditEntry.model_validate(row) for row in cur.fetchall()]
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(
                f"Error while listing the audit log of a record: {exc}"
            ) from exc

    def list_companies_by_organizer(self, *, organizer_id: int) -> list[AuditEntry]:
        """List the history of every store of an organizer, newest first

        Deactivated stores included: their last entry is exactly the one an
        organizer wants to undo.

        Args:
            organizer_id (int): organizer whose stores to read
        Returns:
            list[AuditEntry]: entries of every store, with the store named
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    LIST_COMPANY_AUDIT_ENTRIES_BY_ORGANIZER,
                    {
                        "entity": str(AuditEntity.COMPANY),
                        "organizer_id": organizer_id,
                    },
                )

                return [AuditEntry.model_validate(row) for row in cur.fetchall()]
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(
                f"Error while listing the audit log of an organizer: {exc}"
            ) from exc

    def get_last_entry_id(
        self, *, entity: AuditEntity, entity_id: int
    ) -> Optional[int]:
        """Read which entry of a record is the last one

        Asked by the undo, after the screen has already decided to offer it:
        the listing was read in the past, and the rule is about the present.

        Args:
            entity (AuditEntity): kind of record
            entity_id (int): id of the record
        Returns:
            Optional[int]: id of the newest entry, None when there is none
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    GET_LAST_AUDIT_ENTRY_ID,
                    {"entity": str(entity), "entity_id": entity_id},
                )

                return cur.fetchone()["last_id"]
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(
                f"Error while reading the last audit entry of a record: {exc}"
            ) from exc


def audit_params(entry: AuditEntry) -> dict:
    """Bind an entry to the columns of audit_entry.

    A module function and not a method, because the entries are written by the
    repository of whatever is being changed — CompaniesRepository today — on
    the cursor that is changing it. The two writers must not drift into two
    spellings of the same row.

    `created_at` is filled here when the entry arrived without one, rather
    than left to a column default: the default would be CURRENT_TIMESTAMP, and
    `datetime_utils.now()` is the one clock that agrees with the naive
    TIMESTAMP columns whatever timezone the machine runs in.

    Args:
        entry (AuditEntry): entry about to be written
    Returns:
        dict: named parameters of the insert
    """
    return {
        "entity": str(entry.entity),
        "entity_id": entry.entity_id,
        "user_id": entry.user_id,
        "action": str(entry.action),
        "field": entry.field,
        "old_value": entry.old_value,
        "new_value": entry.new_value,
        "created_at": entry.created_at or now(),
    }


def write_audit(cur, entries: Iterable[AuditEntry]) -> Optional[int]:
    """Write audit entries on a cursor that is already changing the record.

    The whole point of taking a cursor instead of opening one: the entries and
    the change they describe commit together or not at all. An empty iterable
    writes nothing, which is the ordinary case of an edit where nothing really
    changed.

    Args:
        cur: cursor already writing the record
        entries (Iterable[AuditEntry]): entries to append to the log
    Returns:
        Optional[int]: id of the last entry written, None when none was
    """
    entry_id = None

    for entry in entries:
        cur.execute(CREATE_AUDIT_ENTRY, audit_params(entry))
        entry_id = cur.fetchone()["id"]

    return entry_id
