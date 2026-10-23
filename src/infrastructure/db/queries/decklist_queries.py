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

# One list per registration, so saving is an upsert on that column. A save
# with no `submitted_at` never clears the stored one: a sent list stays sent.
# The service refuses a draft over a sent list anyway; this keeps the row
# honest if that rule is ever bypassed.
#
# `client_saved_at` is the browser clock of the change a draft carries: on a
# slow network an older save can land after a newer one, and it must not win.
# A write that carries one only lands over a row with none or an older one;
# otherwise nothing changes and the caller reads the stored row back. A write
# without one (the send, an older screen) lands as it always did.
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
    WHERE EXCLUDED.client_saved_at IS NULL
       OR decklist.client_saved_at IS NULL
       OR decklist.client_saved_at < EXCLUDED.client_saved_at
    RETURNING id
"""
