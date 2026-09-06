"""
@module: user queries
"""

CREATE_USER = """
    INSERT INTO usuario (nome, email, senha, role, telefone, status)
    VALUES (%(name)s, %(email)s, %(password)s, %(role)s, %(phone)s, %(status)s)
    RETURNING id, nome AS name, email, role, telefone AS phone, status
"""



GET_USER_BY_EMAIL = """
    SELECT * FROM usuario WHERE email = %s
"""

UPDATE_USER = """
    UPDATE usuario
    SET nome = %s, senha = %s
    WHERE email = %s
    RETURNING id, nome, email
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
