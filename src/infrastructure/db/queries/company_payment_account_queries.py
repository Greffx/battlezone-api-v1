"""
@module: company payment account queries
"""

_COMPANY_PAYMENT_ACCOUNT_COLUMNS = """
    SELECT
        id,
        company_id,
        mp_user_id,
        access_token,
        refresh_token,
        expires_at,
        created_at,
        updated_at,
        reconnect_required_at
    FROM company_payment_account
"""

# Connecting the same store again replaces its row: one account per store. The new row is a
# good connection, so the mark of a lost one goes away with the old tokens.
CREATE_COMPANY_PAYMENT_ACCOUNT = """
    INSERT INTO company_payment_account (
        company_id,
        mp_user_id,
        access_token,
        refresh_token,
        expires_at,
        created_at,
        updated_at
    )
    VALUES (
        %(company_id)s,
        %(mp_user_id)s,
        %(access_token)s,
        %(refresh_token)s,
        %(expires_at)s,
        %(created_at)s,
        %(updated_at)s
    )
    ON CONFLICT (company_id) DO UPDATE SET
        mp_user_id = EXCLUDED.mp_user_id,
        access_token = EXCLUDED.access_token,
        refresh_token = EXCLUDED.refresh_token,
        expires_at = EXCLUDED.expires_at,
        created_at = EXCLUDED.created_at,
        updated_at = EXCLUDED.updated_at,
        reconnect_required_at = NULL
    RETURNING id
"""

GET_COMPANY_PAYMENT_ACCOUNT_BY_ID = _COMPANY_PAYMENT_ACCOUNT_COLUMNS + """
    WHERE id = %(id)s
"""

GET_COMPANY_PAYMENT_ACCOUNT_BY_COMPANY_ID = _COMPANY_PAYMENT_ACCOUNT_COLUMNS + """
    WHERE company_id = %(company_id)s
"""

# The renewal of the tokens, which keeps the moment the store connected.
UPDATE_COMPANY_PAYMENT_ACCOUNT_TOKENS = """
    UPDATE company_payment_account
    SET
        access_token = %(access_token)s,
        refresh_token = %(refresh_token)s,
        expires_at = %(expires_at)s,
        updated_at = %(updated_at)s
    WHERE id = %(id)s
"""

# Only the first mark counts: a row already marked is not touched, so the caller knows
# whether this call is the one that took the connection down. Only the row still holding the
# refused token (as stored, encrypted) is marked: a store that connected again has another.
MARK_COMPANY_PAYMENT_ACCOUNT_RECONNECT = """
    UPDATE company_payment_account
    SET reconnect_required_at = LOCALTIMESTAMP
    WHERE company_id = %(company_id)s
      AND reconnect_required_at IS NULL
      AND access_token = %(access_token)s
    RETURNING id
"""
