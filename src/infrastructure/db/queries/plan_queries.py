"""
@module: plan queries
"""

LIST_ACTIVE_PLANS = """
    SELECT id, nome, preco, periodicidade, limite_empresas, ativo
    FROM plano
    WHERE ativo = TRUE
    ORDER BY preco, id
"""

GET_PLAN_BY_ID = """
    SELECT id, nome, preco, periodicidade, limite_empresas, ativo
    FROM plano
    WHERE id = %(id)s
"""

GET_DEFAULT_PLAN = """
    SELECT id, nome, preco, periodicidade, limite_empresas, ativo
    FROM plano
    WHERE ativo = TRUE
    ORDER BY preco, id
    LIMIT 1
"""
