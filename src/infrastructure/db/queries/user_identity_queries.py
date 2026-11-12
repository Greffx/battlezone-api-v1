"""
@module: user identity queries
"""

GET_USER_BY_IDENTITY = """
    SELECT u.*
    FROM user_identity i
    JOIN users u ON u.id = i.user_id
    WHERE i.provider = %(provider)s
      AND i.subject = %(subject)s
"""

CREATE_USER_IDENTITY = """
    INSERT INTO user_identity (
        user_id,
        provider,
        subject,
        email
    )
    VALUES (
        %(user_id)s,
        %(provider)s,
        %(subject)s,
        %(email)s
    )
    RETURNING id
"""

# Do not preserve a password chosen before ownership of the email was proved.
CONFIRM_SOCIAL_USER = """
    UPDATE users
    SET status = TRUE,
        password = %(password)s
    WHERE id = %(id)s
      AND status = FALSE
"""

CREATE_LOGIN_CODE = """
    INSERT INTO social_login_code (
        code_hash,
        user_id,
        expires_at
    )
    VALUES (
        %(code_hash)s,
        %(user_id)s,
        NOW() + %(ttl_seconds)s * INTERVAL '1 second'
    )
"""

# Expired rows are dead for good, so the exchange sweeps them: there is no job.
DELETE_EXPIRED_LOGIN_CODES = """
    DELETE FROM social_login_code
    WHERE expires_at <= NOW()
"""

# Compare-and-set: of two exchanges of the same code only one finds used_at
# still null. The account must still exist, so a deleted account gets no token.
CONSUME_LOGIN_CODE = """
    UPDATE social_login_code c
    SET used_at = NOW()
    FROM users u
    WHERE c.code_hash = %(code_hash)s
      AND c.used_at IS NULL
      AND c.expires_at > NOW()
      AND u.id = c.user_id
      AND u.deleted_at IS NULL
    RETURNING c.user_id, u.email
"""

# The link to the provider account is personal data of the person who deleted
# theirs, and it has nothing to keep it for: it only exists to sign them in.
DELETE_USER_IDENTITIES = """
    DELETE FROM user_identity
    WHERE user_id = %(user_id)s
"""
