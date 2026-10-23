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
        p.abacate_product_id,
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
        p.abacate_product_id,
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

GET_SUBSCRIPTION_BY_PAYMENT_REFERENCE = """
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
        p.abacate_product_id,
        p.active AS plan_active

    FROM subscription s

    JOIN organizer o
        ON o.id = s.organizer_id

    JOIN plan p
        ON p.id = s.plan_id

    WHERE s.payment_reference = %(payment_reference)s
"""

