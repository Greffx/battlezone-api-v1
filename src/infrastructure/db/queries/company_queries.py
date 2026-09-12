"""
@module: company queries
"""

CREATE_ADDRESS = """
    INSERT INTO endereco (rua, cidade, estado, cep)
    VALUES (%(street)s, %(city)s, %(state)s, %(zip_code)s)
    RETURNING id, rua, cidade, estado, cep
"""

UPDATE_ADDRESS = """
    UPDATE endereco
    SET rua = %(street)s, cidade = %(city)s, estado = %(state)s, cep = %(zip_code)s
    WHERE id = %(id)s
    RETURNING id, rua, cidade, estado, cep
"""

CREATE_COMPANY = """
    INSERT INTO empresa (
        id_organizador, id_endereco, nome, email, cnpj, telefone, matriz, ativo
    )
    VALUES (
        %(organizer_id)s, %(address_id)s, %(name)s, %(email)s, %(cnpj)s,
        %(phone)s, %(is_headquarters)s, TRUE
    )
    RETURNING id, id_organizador, id_endereco, nome, email, cnpj, telefone, matriz, ativo
"""

GET_COMPANY_BY_ID = """
    SELECT e.id, e.id_organizador, e.id_endereco, e.nome, e.email, e.cnpj,
           e.telefone, e.matriz, e.ativo,
           en.rua, en.cidade, en.estado, en.cep
    FROM empresa e
    LEFT JOIN endereco en ON en.id = e.id_endereco
    WHERE e.id = %(id)s
"""

GET_COMPANY_BY_CNPJ = """
    SELECT id, id_organizador, id_endereco, nome, email, cnpj, telefone, matriz, ativo
    FROM empresa
    WHERE cnpj = %(cnpj)s
"""

LIST_COMPANIES_BY_ORGANIZER = """
    SELECT e.id, e.id_organizador, e.id_endereco, e.nome, e.email, e.cnpj,
           e.telefone, e.matriz, e.ativo,
           en.rua, en.cidade, en.estado, en.cep
    FROM empresa e
    LEFT JOIN endereco en ON en.id = e.id_endereco
    WHERE e.id_organizador = %(organizer_id)s
    ORDER BY e.matriz DESC, e.id
"""

COUNT_ACTIVE_COMPANIES_BY_ORGANIZER = """
    SELECT COUNT(*) AS total
    FROM empresa
    WHERE id_organizador = %(organizer_id)s AND ativo = TRUE
"""

UPDATE_COMPANY = """
    UPDATE empresa
    SET nome = %(name)s, email = %(email)s, telefone = %(phone)s, matriz = %(is_headquarters)s
    WHERE id = %(id)s
    RETURNING id, id_organizador, id_endereco, nome, email, cnpj, telefone, matriz, ativo
"""

SET_COMPANY_ADDRESS = """
    UPDATE empresa
    SET id_endereco = %(address_id)s
    WHERE id = %(id)s
"""

DEACTIVATE_COMPANY = """
    UPDATE empresa
    SET ativo = FALSE
    WHERE id = %(id)s
    RETURNING id, ativo
"""

CLEAR_HEADQUARTERS = """
    UPDATE empresa
    SET matriz = FALSE
    WHERE id_organizador = %(organizer_id)s AND id <> %(id)s
"""
