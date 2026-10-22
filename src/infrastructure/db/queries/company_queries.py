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

# The reactivation an undo does, with the state it expects written into the
# statement instead of only checked before it. The service reads the store
# first, so the refusal can say what happened; this WHERE is what makes the
# refusal true when two organizers of the same chain click undo at the same
# instant, or when somebody reactivated the store from the stores screen
# between the read and the click.
#
# Writing nothing is how it refuses: rowcount zero, and the caller answers the
# 409 it would have answered from the reading.
REACTIVATE_INACTIVE_COMPANY = """
    UPDATE company
    SET active = TRUE
    WHERE id = %(id)s
      AND active = FALSE
    RETURNING id, active
"""

# One statement per field an undo can put back, keyed by the field name.
#
# A dict and not one statement with the column interpolated: the field travels
# in a row of the audit log, and a column name built from stored data is the
# one thing SQL written by hand must never do. A field that is not a key here
# has no statement, which is also how the repository refuses a field the
# domain does not allow an undo to touch.
#
# Every one of them is guarded on the value the entry said the field holds
# now. IS NOT DISTINCT FROM and not `=`, so a field that is legitimately null
# — a store that never had a phone — compares as a value instead of as
# unknown, which `=` would answer with NULL and never match.
RESTORE_COMPANY_FIELD = {
    "name": """
        UPDATE company
        SET name = %(value)s
        WHERE id = %(id)s
          AND name IS NOT DISTINCT FROM %(expected)s
        RETURNING id
    """,
    "email": """
        UPDATE company
        SET email = %(value)s
        WHERE id = %(id)s
          AND email IS NOT DISTINCT FROM %(expected)s
        RETURNING id
    """,
    "phone": """
        UPDATE company
        SET phone = %(value)s
        WHERE id = %(id)s
          AND phone IS NOT DISTINCT FROM %(expected)s
        RETURNING id
    """,
}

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
