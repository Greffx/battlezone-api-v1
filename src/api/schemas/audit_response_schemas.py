"""
@module: audit response schemas
"""

from datetime import datetime
from typing import Optional

from api.schemas.common_schemas import ApiModel
from application.domain.enums.audit_action import AuditAction


class AuditEntryResponse(ApiModel):
    """One thing somebody did to a store, as the history screen reads it.

    `field`, `oldValue` and `newValue` are filled for an edit and for the undo
    of an edit — where they are swapped, because the undo put the old value
    back — and null for a registration and a deactivation, which are about the
    store and not about one of its fields. A null `oldValue` on an edit means
    the field was empty before it, which is not the same as an empty string.

    `canUndo` is answered by the server and is the only thing the screen needs
    in order to know whether to offer the arrow: it is true for the last entry
    of a store when that store still looks the way the entry left it. It can
    still be refused when it is clicked — the plan may have no room to bring a
    deactivated store back — and that refusal arrives as a 409 that says so.
    """

    id: int
    action: AuditAction
    field: Optional[str] = None
    old_value: Optional[str] = None
    new_value: Optional[str] = None
    # Who did it. The name of the account and not its id: this is a line of
    # prose on a screen, and nobody reads an id.
    user_name: Optional[str] = None
    created_at: datetime
    can_undo: bool


class CompanyAuditEntryResponse(AuditEntryResponse):
    """The same line, read across every store of the organizer.

    It names the store, which the single-store history does not have to: there
    the store is the screen the organizer is already looking at, and here the
    entries of all of them are mixed into one list.
    """

    company_id: int
    company_name: Optional[str] = None


class AuditEntryUndoneResponse(ApiModel):
    """What an undo wrote.

    The `reverted` entry and not the store it put back: the undo is itself a
    line of the history, it is now the last one, and this is the line the
    screen prepends without reading the whole log again.
    """

    entry: AuditEntryResponse
