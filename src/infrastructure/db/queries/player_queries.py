"""
@module: player queries
"""

PLAYER_EXISTS_BY_USER = """
    SELECT 1
    FROM player
    WHERE user_id = %(user_id)s
    LIMIT 1
"""
