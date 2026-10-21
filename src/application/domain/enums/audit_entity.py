"""
@module: audit entity enums
"""
from enum import StrEnum


class AuditEntity(StrEnum):
    """
    Enum for which kind of record an audit entry is about

    The log is one table for the whole schema, and this is the half of its key
    that says what `entity_id` points at. The values are the names of the
    things the schema stores, which is why `audit_entry.entity` is a
    VARCHAR(30): the longest table in this database is
    `tournament_structure_guideline`, at exactly 30 characters.

    Only what is written is listed here. A row whose entity this version of
    the code does not know is still readable — `AuditEntry.entity` is a plain
    string for that reason — and simply cannot be undone.
    """

    # The store registration: created, edited and deactivated by the
    # organizer, and the first thing this log was built for.
    COMPANY = "company"
