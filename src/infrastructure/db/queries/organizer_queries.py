"""
@module: organizer queries
"""

CREATE_ORGANIZER = """
    INSERT INTO organizer (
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

UPDATE_ORGANIZER = """
    UPDATE organizer
    SET
        name = %(name)s,
        email = %(email)s,
        phone = %(phone)s
    WHERE id = %(id)s
"""

GET_ORGANIZER_BY_ID = """
    SELECT
        id,
        user_id,
        name,
        email,
        phone
    FROM organizer
    WHERE id = %(id)s
"""

GET_ORGANIZER_BY_USER = """
    SELECT
        id,
        user_id,
        name,
        email,
        phone
    FROM organizer
    WHERE user_id = %(user_id)s
"""
