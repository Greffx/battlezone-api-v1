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
"""

GET_USER_BY_USERNAME = """
    SELECT *
    FROM users
    WHERE name = %(username)s
"""

ACTIVATE_USER = """
    UPDATE users
    SET status = TRUE
    WHERE id = %(id)s
"""

LOGICAL_DELETE_USER = """
    UPDATE users
    SET status = FALSE
    WHERE id = %(id)s
    RETURNING status
"""

GET_ALL_USERS = """
    SELECT *
    FROM users
"""

EMAIL_EXISTS = """
    SELECT 1
    FROM users
    WHERE email = %(email)s
"""
