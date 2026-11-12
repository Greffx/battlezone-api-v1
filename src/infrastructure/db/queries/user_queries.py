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

# Compare-and-set on the old hash: of two uses of the same reset link only the
# first one finds the hash it was minted for.
RESET_USER_PASSWORD = """
    UPDATE users
    SET password = %(new_password)s,
        status = TRUE
    WHERE id = %(id)s
      AND password = %(old_password)s
      AND deleted_at IS NULL
    RETURNING id
"""

LOGICAL_DELETE_USER = """
    UPDATE users
    SET deleted_at = NOW()
    WHERE id = %(id)s
      AND deleted_at IS NULL
    RETURNING id
"""

# What identifies the person goes; the row stays, because the player, the
# registrations and the payments hang off its id. `email` is NOT NULL and
# UNIQUE, so it cannot become NULL: it becomes a value of its own per id, in
# the reserved `.invalid` domain, and the real address is free to sign up again.
# The password '!' is no bcrypt hash and matches nothing; no statement that
# reads a user for login or reset finds a deleted one anyway.
ANONYMIZE_USER = """
    UPDATE users
    SET name = 'deleted-user-' || id,
        email = 'deleted-' || id || '@anonymized.invalid',
        phone = NULL,
        password = '!'
    WHERE id = %(id)s
      AND deleted_at IS NOT NULL
"""

EMAIL_EXISTS = """
    SELECT 1
    FROM users
    WHERE email = %(email)s
"""

# Case-insensitive and blind to deletion. A deleted account no longer holds its
# email (ANONYMIZE_USER rewrites it), so this only finds a deleted row that
# predates the anonymization. A live account wins over a deleted one.
GET_USER_BY_EMAIL_ANY_STATE = """
    SELECT *
    FROM users
    WHERE LOWER(email) = LOWER(%(email)s)
    ORDER BY deleted_at IS NOT NULL
    LIMIT 1
"""
