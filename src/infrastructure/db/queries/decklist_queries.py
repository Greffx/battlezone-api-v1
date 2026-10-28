"""
@module: decklist queries
"""

GET_DECKLIST_BY_REGISTRATION = """
    SELECT
        id,
        registration_id,
        cards,
        submitted_at,
        updated_at,
        client_saved_at
    FROM decklist
    WHERE registration_id = %(registration_id)s
"""

# A registration that comes back to life owes its list again. The cards stay,
# as the draft of the player, but the date of the send goes: a sent list is one
# that passed the check of the format of the tournament and whose registration
# never went back to owing it. Without this a revived registration would carry a
# list nobody checked, a draft saved over it would skip the check, and the
# format of the tournament would stay locked by a send that no longer counts.
CLEAR_DECKLIST_SUBMISSION = """
    UPDATE decklist
    SET submitted_at = NULL
    WHERE registration_id = %(registration_id)s
"""

# One list per registration, so saving is an upsert on that column. A save
# with no `submitted_at` never clears the stored one: a sent list stays sent.
# The service refuses a draft over a sent list anyway; this keeps the row
# honest if that rule is ever bypassed.
#
# `client_saved_at` is the browser clock of the change a draft carries. Which
# draft wins is decided by the service (Decklist.takes_draft), under the lock
# of the registration, so this only stores it; a write without one (the send,
# an older screen) keeps the stamp already there.
SAVE_DECKLIST = """
    INSERT INTO decklist (
        registration_id,
        cards,
        submitted_at,
        updated_at,
        client_saved_at
    )
    VALUES (
        %(registration_id)s,
        %(cards)s,
        %(submitted_at)s,
        %(updated_at)s,
        %(client_saved_at)s
    )
    ON CONFLICT (registration_id) DO UPDATE SET
        cards = EXCLUDED.cards,
        submitted_at = COALESCE(EXCLUDED.submitted_at, decklist.submitted_at),
        updated_at = EXCLUDED.updated_at,
        client_saved_at = COALESCE(EXCLUDED.client_saved_at, decklist.client_saved_at)
    RETURNING id
"""
