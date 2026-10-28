"""
@module: card set queries
"""

GET_CARD_SET = """
    SELECT
        game,
        code,
        api_set_id,
        name,
        updated_at
    FROM card_set
    WHERE game = %(game)s
      AND code = %(code)s
"""

LIST_CARD_SET_API_IDS = """
    SELECT
        api_set_id
    FROM card_set
    WHERE game = %(game)s
"""

# The first edition stored for a code keeps it: the editions are opened newest
# first, and an export prints the code of the current one.
CREATE_CARD_SET = """
    INSERT INTO card_set (
        game,
        code,
        api_set_id,
        name,
        updated_at
    )
    VALUES (
        %(game)s,
        %(code)s,
        %(api_set_id)s,
        %(name)s,
        %(updated_at)s
    )
    ON CONFLICT (game, code) DO NOTHING
"""
