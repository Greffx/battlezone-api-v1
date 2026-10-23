"""
@module: decklist queries
"""

GET_DECKLIST_BY_REGISTRATION = """
    SELECT
        id,
        registration_id,
        cards,
        submitted_at,
        updated_at
    FROM decklist
    WHERE registration_id = %(registration_id)s
"""

# One list per registration, so saving is an upsert on that column. A draft
# saved after the list was sent keeps `submitted_at`: the registration is
# already confirmed on the strength of it, and clearing it would lock the
# player out of their own list.
SAVE_DECKLIST = """
    INSERT INTO decklist (
        registration_id,
        cards,
        submitted_at,
        updated_at
    )
    VALUES (
        %(registration_id)s,
        %(cards)s,
        %(submitted_at)s,
        %(updated_at)s
    )
    ON CONFLICT (registration_id) DO UPDATE SET
        cards = EXCLUDED.cards,
        submitted_at = COALESCE(EXCLUDED.submitted_at, decklist.submitted_at),
        updated_at = EXCLUDED.updated_at
    RETURNING id
"""
