"""
@module: subscription queries
"""

CREATE_SUBSCRIPTION = """
    INSERT INTO subscription (
        organizer_id,
        plan_id,
        status,
        started_at,
        expires_at,
        created_at,
        payment_reference
    )
    VALUES (
        %(organizer_id)s,
        %(plan_id)s,
        %(status)s,
        %(started_at)s,
        %(expires_at)s,
        %(created_at)s,
        %(payment_reference)s
    )
    RETURNING id
"""

GET_SUBSCRIPTION_BY_ID = """
    SELECT
        s.id,
        s.status,
        s.started_at,
        s.expires_at,
        s.created_at,
        s.payment_reference,

        o.id AS organizer_id,
        o.user_id,
        o.name,
        o.email,
        o.phone,

        p.id AS plan_id,
        p.name AS plan_name,
        p.price AS plan_price,
        p.billing_period AS plan_billing_period,
        p.company_limit AS plan_company_limit,
        p.free_tournament_limit AS plan_free_tournament_limit,
        p.active AS plan_active

    FROM subscription s

    JOIN organizer o
        ON o.id = s.organizer_id

    JOIN plan p
        ON p.id = s.plan_id

    WHERE s.id = %(id)s
"""

GET_SUBSCRIPTION_BY_ORGANIZER = """
    SELECT
        s.id,
        s.status,
        s.started_at,
        s.expires_at,
        s.created_at,
        s.payment_reference,

        o.id AS organizer_id,
        o.user_id,
        o.name,
        o.email,
        o.phone,

        p.id AS plan_id,
        p.name AS plan_name,
        p.price AS plan_price,
        p.billing_period AS plan_billing_period,
        p.company_limit AS plan_company_limit,
        p.free_tournament_limit AS plan_free_tournament_limit,
        p.active AS plan_active

    FROM subscription s

    JOIN organizer o
        ON o.id = s.organizer_id

    JOIN plan p
        ON p.id = s.plan_id

    WHERE s.organizer_id = %(organizer_id)s
"""

UPDATE_SUBSCRIPTION = """
    UPDATE subscription
    SET
        plan_id = %(plan_id)s,
        status = %(status)s,
        expires_at = %(expires_at)s
    WHERE id = %(id)s
"""

# The new expiry is worked out here, on the row this statement holds the lock of, and
# never from a value read earlier: payments of the same organizer that are applied at the
# same time wait for each other, and each one adds its 30 days to what the one before left.
APPLY_PAYMENT_TO_SUBSCRIPTION = """
    UPDATE subscription
    SET
        plan_id = %(plan_id)s,
        status = 'active',
        expires_at = (
            CASE
                WHEN status IN ('trial', 'active') AND expires_at > %(moment)s
                    THEN expires_at
                ELSE %(moment)s
            END
        ) + INTERVAL '30 days'
    WHERE id = %(id)s
"""

# Only a plan never paid can start the free one; a payment applied meanwhile wins.
START_TRIAL_ON_PENDING_SUBSCRIPTION = """
    UPDATE subscription
    SET
        plan_id = %(plan_id)s,
        status = 'active',
        started_at = %(started_at)s,
        expires_at = %(expires_at)s
    WHERE id = %(id)s
      AND status = 'pending'
"""
