"""
@module: subscription checkout queries
"""

CREATE_SUBSCRIPTION_CHECKOUT = """
    INSERT INTO subscription_checkout (
        organizer_id,
        plan_id,
        reference,
        amount_cents,
        created_at
    )
    VALUES (
        %(organizer_id)s,
        %(plan_id)s,
        %(reference)s,
        %(amount_cents)s,
        %(created_at)s
    )
"""

GET_SUBSCRIPTION_CHECKOUT_BY_REFERENCE = """
    SELECT
        c.id,
        c.organizer_id,
        c.reference,
        c.amount_cents,
        c.created_at,
        c.paid_at,
        c.payment_id,

        p.id AS plan_id,
        p.name AS plan_name,
        p.price AS plan_price,
        p.billing_period AS plan_billing_period,
        p.company_limit AS plan_company_limit,
        p.free_tournament_limit AS plan_free_tournament_limit,
        p.active AS plan_active

    FROM subscription_checkout c

    JOIN plan p
        ON p.id = c.plan_id

    WHERE c.reference = %(reference)s
"""

# The guard on paid_at is what makes a resent notification apply once: the
# second update finds the row already taken and changes nothing.
MARK_SUBSCRIPTION_CHECKOUT_PAID = """
    UPDATE subscription_checkout
    SET
        paid_at = %(paid_at)s,
        payment_id = %(payment_id)s
    WHERE id = %(id)s
      AND paid_at IS NULL
"""
