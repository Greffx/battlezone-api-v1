"""
@module: user queries
"""

CREATE_USER = """
    INSERT INTO users (
        name,
        email,
        password,
        phone,
        status
    )
    VALUES (
        %(name)s,
        %(email)s,
        %(password)s,
        %(phone)s,
        %(status)s
    )
    RETURNING
        id,
        name,
        email,
        phone,
        status
"""

GET_USER_BY_EMAIL = """
    SELECT *
    FROM users
    WHERE email = %(email)s
      AND deleted_at IS NULL
"""

GET_USER_BY_USERNAME = """
    SELECT *
    FROM users
    WHERE name = %(username)s
      AND deleted_at IS NULL
"""

ACTIVATE_USER = """
    UPDATE users
    SET status = TRUE
    WHERE id = %(id)s
"""

LOGICAL_DELETE_USER = """
    UPDATE users
    SET deleted_at = NOW()
    WHERE id = %(id)s
      AND deleted_at IS NULL
    RETURNING id
"""

GET_ALL_USERS = """
    SELECT *
    FROM users
    WHERE deleted_at IS NULL
"""

EMAIL_EXISTS = """
    SELECT 1
    FROM users
    WHERE email = %(email)s
"""
