"""
@module: audit domain
"""

from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel

from application.domain.enums.audit_action import AuditAction
from application.domain.enums.audit_entity import AuditEntity
from application.domain.models.company import Company
from utils.datetime_utils import now


class AuditEntry(BaseModel):
    """One thing somebody did to one record, and what it looked like before.

    The key is (`entity`, `entity_id`): the log is one table for the whole
    schema, so an entry names the kind of record and its id instead of
    pointing at a column. There is no foreign key behind that pair on purpose
    — see the changeSet — which is also why `entity` is a plain string here
    and not the enum: a row written by a later version of the code, about an
    entity this one has never heard of, still has to be readable.

    An edit writes one entry per field that really changed, with `field`,
    `old_value` and `new_value` filled. A creation and a deactivation are
    about the record and not about a field, so all three stay null.

    `old_value` and `new_value` are text whatever the column they came from,
    and null means the field was empty. A boolean reads as `true` or `false`,
    which is what `to_audit_value` writes and what the state check compares
    against.

    `user_name`, `company_name` and `can_undo` are not part of the entry and
    nothing writes them back. The first two are read along by the queries so a
    screen can say who did it and where; `can_undo` is computed per read,
    because it is a question about the present — is this still the last entry
    of the record, and does the record still look the way the entry left it —
    and the answer changes without this row changing at all.
    """

    id: Optional[int] = None
    entity: str
    entity_id: int
    user_id: int
    action: AuditAction
    field: Optional[str] = None
    old_value: Optional[str] = None
    new_value: Optional[str] = None
    created_at: Optional[datetime] = None
    # Resolved by the read, from the mandatory user behind the entry.
    user_name: Optional[str] = None
    # Resolved by the read of the whole log of an organizer, where the entries
    # of several stores are mixed and each line has to name its own.
    company_name: Optional[str] = None
    # Answered by the service on every read, never stored.
    can_undo: bool = False

    @classmethod
    def created(cls, *, entity: AuditEntity, entity_id: int, user_id: int) -> "AuditEntry":
        """Build the entry of a record that was just registered.

        Args:
            entity (AuditEntity): kind of record
            entity_id (int): id the record was given
            user_id (int): account that registered it
        Returns:
            AuditEntry: entry ready to be written
        """
        return cls(
            entity=entity,
            entity_id=entity_id,
            user_id=user_id,
            action=AuditAction.CREATED,
            created_at=now(),
        )

    @classmethod
    def updated(
        cls,
        *,
        entity: AuditEntity,
        entity_id: int,
        user_id: int,
        field: str,
        old_value: Optional[str],
        new_value: Optional[str],
    ) -> "AuditEntry":
        """Build the entry of one field that really changed.

        Args:
            entity (AuditEntity): kind of record
            entity_id (int): id of the record
            user_id (int): account that edited it
            field (str): name of the field that moved
            old_value (Optional[str]): what it read before, null when empty
            new_value (Optional[str]): what it reads now, null when empty
        Returns:
            AuditEntry: entry ready to be written
        """
        return cls(
            entity=entity,
            entity_id=entity_id,
            user_id=user_id,
            action=AuditAction.UPDATED,
            field=field,
            old_value=old_value,
            new_value=new_value,
            created_at=now(),
        )

    @classmethod
    def deactivated(
        cls, *, entity: AuditEntity, entity_id: int, user_id: int
    ) -> "AuditEntry":
        """Build the entry of a record that was deactivated.

        Args:
            entity (AuditEntity): kind of record
            entity_id (int): id of the record
            user_id (int): account that deactivated it
        Returns:
            AuditEntry: entry ready to be written
        """
        return cls(
            entity=entity,
            entity_id=entity_id,
            user_id=user_id,
            action=AuditAction.DEACTIVATED,
            created_at=now(),
        )

    @classmethod
    def reverted(
        cls,
        *,
        entity: AuditEntity,
        entity_id: int,
        user_id: int,
        field: Optional[str] = None,
        old_value: Optional[str] = None,
        new_value: Optional[str] = None,
    ) -> "AuditEntry":
        """Build the entry an undo writes, which undoes the one before it.

        Nothing points at the entry that was undone, because only the last
        entry of a record can be undone: the one this row refers to is always
        the one immediately above it in the log.

        An undone edit restates the field it put back, with the values
        swapped, so a screen can print the line without reading its
        neighbour. An undone deactivation leaves the three of them null: the
        active flag has no field name in this vocabulary.

        Args:
            entity (AuditEntity): kind of record
            entity_id (int): id of the record
            user_id (int): account that undid it
            field (Optional[str]): field that was put back
            old_value (Optional[str]): what it read before the undo
            new_value (Optional[str]): what the undo put back
        Returns:
            AuditEntry: entry ready to be written
        """
        return cls(
            entity=entity,
            entity_id=entity_id,
            user_id=user_id,
            action=AuditAction.REVERTED,
            field=field,
            old_value=old_value,
            new_value=new_value,
            created_at=now(),
        )


# The fields of a store whose edits are logged, in the order the entries of
# one request are written.
#
# The address is not in here. It lives in its own table, it is geocoded rather
# than typed — the coordinates the client sends are dropped — and a store that
# moved is a different store at a different position: putting one line of it
# back as a string would leave the row and its coordinates disagreeing. The
# cnpj is not in here either, for the simplest reason: it is not editable.
COMPANY_AUDITED_FIELDS = ("name", "email", "phone", "is_headquarters")

# The subset an undo can put back.
#
# `is_headquarters` is logged and not undoable, which is not an oversight.
# Exactly one store of an organizer is the headquarters, and promoting one
# demotes the other in the same request: putting a `false` back would leave
# the organizer with none, and the edit route refuses that demotion for the
# same reason. The way to undo a promotion is to promote the other store
# again, which is an ordinary edit and logs itself.
UNDOABLE_COMPANY_FIELDS = frozenset({"name", "email", "phone"})


def to_audit_value(value: Any) -> Optional[str]:
    """Write a field value the way the log stores it.

    One pair of text columns holds a name, an e-mail, a phone and a boolean,
    so everything is read back as text and compared as text. Null survives as
    null instead of becoming an empty string: "the store had no phone" and
    "the store had an empty phone" are not the same sentence, and only the
    first one is true.

    Args:
        value (Any): value of the field as the domain holds it
    Returns:
        Optional[str]: value as the log stores it, None when the field is empty
    """
    if value is None:
        return None

    if isinstance(value, bool):
        return "true" if value else "false"

    return str(value)


def company_audit_value(company: Company, field: str) -> Optional[str]:
    """Read one audited field of a store the way the log stores it.

    The one place that knows how a store reads as text, used by the edit that
    writes the entries and by the undo that checks the store still looks the
    way the entry left it. Two spellings of this would mean an undo that
    refuses a store nobody touched.

    Args:
        company (Company): store as it is stored
        field (str): one of COMPANY_AUDITED_FIELDS
    Returns:
        Optional[str]: value as the log stores it
    """
    return to_audit_value(getattr(company, field))
