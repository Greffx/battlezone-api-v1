"""
@module: audit action enums
"""
from enum import StrEnum


class AuditAction(StrEnum):
    """
    Enum for what an audit entry says was done to a record

    The values are stored as they read, in a VARCHAR(20) column, the same way
    TournamentStatus and StoreCreditReason are stored. The longest one,
    `deactivated`, is 11 characters: anything longer than the column widens it
    in a migration instead of being abbreviated, which is the mistake
    `PrizeKind.STORE_CREDIT` still carries as the stored "credit".

    There is no `activated` here, and that is deliberate. The vocabulary
    covers what the audited screens do — a store is registered, edited and
    deactivated — and bringing a store back is either the undo of a
    deactivation, which is `reverted`, or the activation route, which is not
    audited. What keeps the log honest in the second case is not a word but
    the state check the undo runs: a `deactivated` entry whose store is active
    again cannot be undone, whoever brought it back.
    """

    # The record was registered. No field, because all of them were set at
    # once, and nothing to put back: this product does not delete.
    CREATED = "created"
    # One field of the record changed. The only action that fills `field`,
    # `old_value` and `new_value`, and the only one written more than once for
    # a single request — an edit of three fields is three rows.
    UPDATED = "updated"
    # The record was deactivated, which is what "excluir" means here: the row
    # stays, with `active = false`, so history keeps reading.
    DEACTIVATED = "deactivated"
    # Another entry was undone. Written by the undo, which never deletes the
    # entry it undoes: a change that was undone still happened.
    REVERTED = "reverted"


# The actions an undo can put back. A creation is not one of them: undoing it
# would mean deleting a store, and nothing in this product deletes — the way
# to retire a store it is to deactivate it, which is a decision of its own
# with its own rules about the headquarters. A `reverted` entry is not one
# either: undoing an undo is a redo, which nobody asked for, and it would let
# two entries bounce a field between them forever.
UNDOABLE_ACTIONS = frozenset({AuditAction.UPDATED, AuditAction.DEACTIVATED})
