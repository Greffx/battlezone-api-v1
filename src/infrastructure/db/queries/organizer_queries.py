"""
@module: organizer queries
"""

# Every read joins the plan, so the domain organizer always carries it.
ORGANIZER_WITH_PLAN = """
    SELECT o.id, o.id_usuario, o.nome, o.email, o.telefone,
           p.id AS plano_id, p.nome AS plano_nome, p.preco AS plano_preco,
           p.periodicidade AS plano_periodicidade,
           p.limite_empresas AS plano_limite_empresas, p.ativo AS plano_ativo
    FROM organizador o
    JOIN plano p ON p.id = o.id_plano
"""

CREATE_ORGANIZER = """
    INSERT INTO organizador (id_usuario, nome, email, telefone, id_plano)
    VALUES (%(user_id)s, %(name)s, %(email)s, %(phone)s, %(plan_id)s)
    RETURNING id
"""

GET_ORGANIZER_BY_ID = ORGANIZER_WITH_PLAN + """
    WHERE o.id = %(id)s
"""

GET_ORGANIZER_BY_USER = ORGANIZER_WITH_PLAN + """
    WHERE o.id_usuario = %(user_id)s
"""

UPDATE_ORGANIZER = """
    UPDATE organizador
    SET nome = %(name)s, email = %(email)s, telefone = %(phone)s
    WHERE id = %(id)s
"""

UPDATE_ORGANIZER_PLAN = """
    UPDATE organizador
    SET id_plano = %(plan_id)s
    WHERE id = %(id)s
"""
