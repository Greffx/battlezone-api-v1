"""
@module: flagged content queries
"""

# Every public name the filter of names looks at, one row per stored name.
LIST_PUBLIC_NAMES = """
    SELECT 'user' AS kind, id, name
    FROM users
    WHERE deleted_at IS NULL
    UNION ALL
    SELECT 'player', id, name
    FROM player
    UNION ALL
    SELECT 'organizer', id, name
    FROM organizer
    UNION ALL
    SELECT 'company', id, name
    FROM company
    UNION ALL
    SELECT 'tournament', id, name
    FROM tournament
    UNION ALL
    SELECT 'saved_decklist', id, name
    FROM saved_decklist
    ORDER BY 1, 2
"""
