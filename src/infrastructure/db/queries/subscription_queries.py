"""
@module: subscriptions.json queries
"""

CREATE_SUBSCRIPTION = """
    INSERT INTO assinatura (
        id_organizador,
        id_plano,
        status,
        started_at,
        expires_at,
        created_at
    )
    VALUES (
        %(organizer_id)s,
        %(plan_id)s,
        %(status)s,
        %(started_at)s,
        %(expires_at)s,
        %(created_at)s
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

        o.id AS organizador_id,
        o.id_usuario,
        o.nome,
        o.email,
        o.telefone,

        p.id AS plano_id,
        p.nome AS plano_nome,
        p.preco AS plano_preco,
        p.periodicidade AS plano_periodicidade,
        p.limite_empresas AS plano_limite_empresas,
        p.ativo AS plano_ativo

    FROM assinatura s
    JOIN organizador o
        ON o.id = s.id_organizador
    JOIN plano p
        ON p.id = s.id_plano

    WHERE s.id = %(id)s
"""

GET_SUBSCRIPTION_BY_ORGANIZER = """
    SELECT
        s.id,
        s.status,
        s.started_at,
        s.expires_at,
        s.created_at,

        o.id AS organizador_id,
        o.id_usuario,
        o.nome,
        o.email,
        o.telefone,

        p.id AS plano_id,
        p.nome AS plano_nome,
        p.preco AS plano_preco,
        p.periodicidade AS plano_periodicidade,
        p.limite_empresas AS plano_limite_empresas,
        p.ativo AS plano_ativo

    FROM assinatura s
    JOIN organizador o
        ON o.id = s.id_organizador
    JOIN plano p
        ON p.id = s.id_plano

    WHERE s.id_organizador = %(organizer_id)s
"""

UPDATE_SUBSCRIPTION = """
    UPDATE assinatura
    SET
        id_plano = %(plan_id)s,
        status = %(status)s,
        expires_at = %(expires_at)s
    WHERE id = %(id)s
"""
