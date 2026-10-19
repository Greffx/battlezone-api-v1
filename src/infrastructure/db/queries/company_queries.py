"""
@module: company queries
"""

CREATE_ADDRESS = """
    INSERT INTO address (
        street,
        city,
        state,
        zip_code,
        latitude,
        longitude
    )
    VALUES (
        %(street)s,
        %(city)s,
        %(state)s,
        %(zip_code)s,
        %(latitude)s,
        %(longitude)s
    )
    RETURNING
        id,
        street,
        city,
        state,
        zip_code,
        latitude,
        longitude
"""

UPDATE_ADDRESS = """
    UPDATE address
    SET street = %(street)s,
        city = %(city)s,
        state = %(state)s,
        zip_code = %(zip_code)s,
        latitude = %(latitude)s,
        longitude = %(longitude)s
    WHERE id = %(id)s
    RETURNING
        id,
        street,
        city,
        state,
        zip_code,
        latitude,
        longitude
"""

LIST_ADDRESSES_WITHOUT_COORDINATES = """
    SELECT
        id,
        street,
        city,
        state,
        zip_code
    FROM address
    WHERE latitude IS NULL
       OR longitude IS NULL
    ORDER BY id
"""

LIST_ADDRESSES = """
    SELECT
        id,
        street,
        city,
        state,
        zip_code
    FROM address
    ORDER BY id
"""

SET_ADDRESS_COORDINATES = """
    UPDATE address
    SET latitude = %(latitude)s,
        longitude = %(longitude)s
    WHERE id = %(id)s
"""

CREATE_COMPANY = """
    INSERT INTO company (
        organizer_id,
        address_id,
        name,
        email,
        cnpj,
        phone,
        is_headquarters,
        active
    )
    VALUES (
        %(organizer_id)s,
        %(address_id)s,
        %(name)s,
        %(email)s,
        %(cnpj)s,
        %(phone)s,
        %(is_headquarters)s,
        TRUE
    )
    RETURNING
        id,
        organizer_id,
        address_id,
        name,
        email,
        cnpj,
        phone,
        is_headquarters,
        active
"""

GET_COMPANY_BY_ID = """
    SELECT
        c.id,
        c.organizer_id,
        c.address_id,
        c.name,
        c.email,
        c.cnpj,
        c.phone,
        c.is_headquarters,
        c.active,
        a.street,
        a.city,
        a.state,
        a.zip_code,
        a.latitude,
        a.longitude
    FROM company c
    LEFT JOIN address a ON a.id = c.address_id
    WHERE c.id = %(id)s
"""

CNPJ_EXISTS = """
    SELECT 1
    FROM company
    WHERE cnpj = %(cnpj)s
"""

LIST_COMPANIES_BY_ORGANIZER = """
    SELECT
        c.id,
        c.organizer_id,
        c.address_id,
        c.name,
        c.email,
        c.cnpj,
        c.phone,
        c.is_headquarters,
        c.active,
        a.street,
        a.city,
        a.state,
        a.zip_code,
        a.latitude,
        a.longitude
    FROM company c
    LEFT JOIN address a ON a.id = c.address_id
    WHERE c.organizer_id = %(organizer_id)s
    ORDER BY c.is_headquarters DESC, c.id
"""

COUNT_ACTIVE_COMPANIES_BY_ORGANIZER = """
    SELECT COUNT(*) AS total
    FROM company
    WHERE organizer_id = %(organizer_id)s
      AND active = TRUE
"""

UPDATE_COMPANY = """
    UPDATE company
    SET
        name = %(name)s,
        email = %(email)s,
        phone = %(phone)s,
        is_headquarters = %(is_headquarters)s
    WHERE id = %(id)s
    RETURNING
        id,
        organizer_id,
        address_id,
        name,
        email,
        cnpj,
        phone,
        is_headquarters,
        active
"""

SET_COMPANY_ADDRESS = """
    UPDATE company
    SET address_id = %(address_id)s
    WHERE id = %(id)s
"""

DEACTIVATE_COMPANY = """
    UPDATE company
    SET active = FALSE
    WHERE id = %(id)s
    RETURNING id, active
"""

ACTIVATE_COMPANY = """
    UPDATE company
    SET active = True
    WHERE id = %(id)s
    RETURNING id, active
"""

CLEAR_HEADQUARTERS = """
    UPDATE company
    SET is_headquarters = FALSE
    WHERE organizer_id = %(organizer_id)s
      AND id <> %(id)s
"""

SET_HEADQUARTERS = """
    UPDATE company
    SET is_headquarters = %(is_headquarters)s
    WHERE id = %(id)s
"""
