"""
@module: user queries
"""

CREATE_USER = """
    INSERT INTO usuario (nome, email, senha, telefone, status)
    VALUES (%(name)s, %(email)s, %(password)s, %(phone)s, %(status)s)
    RETURNING id, nome AS name, email, telefone AS phone, status
"""



GET_USER_BY_EMAIL = """
    SELECT * FROM usuario WHERE email = %s
"""

ACTIVATE_USER = """
    UPDATE usuario
    SET status = TRUE
    WHERE id = %(id)s
"""

LOGICAL_DELETE_USER = """
    UPDATE usuario
    SET status = 0, senha = %s
    WHERE email = %s
    RETURNING status
"""

GET_ALL_USERS = """
    SELECT * FROM usuario
"""
GET_USER_BY_EMAIL = """
    SELECT * FROM usuario WHERE email = %s
    """