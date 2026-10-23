"""
@module: plan queries
"""

LIST_ACTIVE_PLANS = """
    SELECT
        id,
        name,
        price,
        billing_period,
        company_limit,
        free_tournament_limit,
        abacate_product_id,
        active
    FROM plan
    WHERE active = TRUE
    ORDER BY price, id
"""

GET_PLAN_BY_ID = """
    SELECT
        id,
        name,
        price,
        billing_period,
        company_limit,
        free_tournament_limit,
        abacate_product_id,
        active
    FROM plan
    WHERE id = %(id)s
"""

GET_DEFAULT_PLAN = """
    SELECT
        id,
        name,
        price,
        billing_period,
        company_limit,
        free_tournament_limit,
        abacate_product_id,
        active
    FROM plan
    WHERE active = TRUE
    ORDER BY price, id
    LIMIT 1
"""
