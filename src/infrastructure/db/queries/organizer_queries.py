"""
@module: organizer queries
"""

CREATE_ORGANIZER = """
    INSERT INTO organizador (id_usuario, nome, email, telefone)
    VALUES (%(user_id)s, %(name)s, %(email)s, %(phone)s)
    RETURNING id
"""

UPDATE_ORGANIZER = """
    UPDATE organizador
    SET nome = %(name)s, email = %(email)s, telefone = %(phone)s
    WHERE id = %(id)s
"""

GET_ORGANIZER_BY_ID = """
    SELECT
        id,
        id_usuario,
        nome,
        email,
        telefone
    FROM organizador
    WHERE id = %(id)s
"""

GET_ORGANIZER_BY_USER = """
    SELECT
        id,
        id_usuario,
        nome,
        email,
        telefone
    FROM organizador
    WHERE id_usuario = %(user_id)s
"""
