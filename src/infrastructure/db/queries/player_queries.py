"""
@module: player queries
"""

PLAYER_EXISTS_BY_USER = """
    SELECT 1
    FROM player
    WHERE user_id = %(user_id)s
    LIMIT 1
"""

GET_PLAYER_BY_USER = """
    SELECT
        id,
        user_id,
        name,
        email,
        phone,
        score,
        wins,
        losses
    FROM player
    WHERE user_id = %(user_id)s
"""

CREATE_PLAYER = """
    INSERT INTO player (
        user_id,
        name,
        email,
        phone
    )
    VALUES (
        %(user_id)s,
        %(name)s,
        %(email)s,
        %(phone)s
    )
    RETURNING id
"""
