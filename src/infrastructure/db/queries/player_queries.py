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
        wins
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

# The ranking points of a tournament land here, one statement per placed
# player, inside the transaction that closes the tournament. The sum is done
# by the database and not read-then-written in Python: two tournaments being
# closed at the same instant would otherwise overwrite each other's points.
# Points and title in one statement: both land for the same player in the
# same transaction, and splitting them would be two round trips for one fact.
#
# `wins` counts tournaments won, not matches: nothing in the system records a
# match result, so the only win it can honestly report is a first place.
ADD_PLAYER_RESULT = """
    UPDATE player
    SET score = score + %(points)s,
        wins = wins + %(wins)s
    WHERE id = %(id)s
"""

# The public ranking. Only players who scored: someone on zero has not placed
# in anything yet, and padding the table with them would bury the ranking.
#
# ROW_NUMBER, not RANK: two players on the same score get different positions
# rather than a shared one, so the list never shows "3rd" twice and then
# jumps to 5th. Wins break the tie first, and the id last, so the order is
# stable between two reads.
LIST_RANKING = """
    SELECT
        ROW_NUMBER() OVER (
            ORDER BY score DESC, wins DESC, id ASC
        ) AS position,
        id AS player_id,
        name,
        score,
        wins
    FROM player
    WHERE score > 0
    ORDER BY position
    LIMIT %(limit)s
"""

# The position of one player, counted over the same ordering as the listing
# above, so the number a player reads about themselves matches the table.
# Answers nothing when the player has not scored.
GET_PLAYER_POSITION = """
    SELECT position
    FROM (
        SELECT
            id,
            ROW_NUMBER() OVER (
                ORDER BY score DESC, wins DESC, id ASC
            ) AS position
        FROM player
        WHERE score > 0
    ) ranked
    WHERE ranked.id = %(player_id)s
"""
