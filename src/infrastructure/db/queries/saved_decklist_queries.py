"""
@module: saved decklist queries

Every read and write names the player next to the id: a decklist of somebody
else is not found, which is how the API answers it (404).
"""

_COLUMNS = """
        id,
        player_id,
        game,
        name,
        cards,
        client_saved_at,
        created_at,
        updated_at
"""

LIST_SAVED_DECKLISTS_BY_PLAYER = f"""
    SELECT {_COLUMNS}
    FROM saved_decklist
    WHERE player_id = %(player_id)s
      AND (%(game)s::VARCHAR IS NULL OR game = %(game)s)
    ORDER BY updated_at DESC, id DESC
"""

GET_SAVED_DECKLIST = f"""
    SELECT {_COLUMNS}
    FROM saved_decklist
    WHERE id = %(id)s
      AND player_id = %(player_id)s
"""

# Held until the save commits: which of two saves wins is decided by the
# service (StampedCards.takes_draft) on the row as it stands under the lock.
LOCK_SAVED_DECKLIST = GET_SAVED_DECKLIST + "    FOR UPDATE\n"

COUNT_SAVED_DECKLISTS_BY_PLAYER = """
    SELECT COUNT(*) AS total
    FROM saved_decklist
    WHERE player_id = %(player_id)s
"""

CREATE_SAVED_DECKLIST = """
    INSERT INTO saved_decklist (
        player_id,
        game,
        name,
        cards,
        client_saved_at,
        created_at,
        updated_at
    )
    VALUES (
        %(player_id)s,
        %(game)s,
        %(name)s,
        %(cards)s,
        %(client_saved_at)s,
        %(created_at)s,
        %(updated_at)s
    )
    RETURNING id
"""

# The game is not here: it never changes once the list is created. A save
# with no `client_saved_at` keeps the stamp already there.
UPDATE_SAVED_DECKLIST = """
    UPDATE saved_decklist SET
        name = %(name)s,
        cards = %(cards)s,
        client_saved_at = COALESCE(%(client_saved_at)s, client_saved_at),
        updated_at = %(updated_at)s
    WHERE id = %(id)s
      AND player_id = %(player_id)s
"""

DELETE_SAVED_DECKLIST = """
    DELETE FROM saved_decklist
    WHERE id = %(id)s
      AND player_id = %(player_id)s
"""
