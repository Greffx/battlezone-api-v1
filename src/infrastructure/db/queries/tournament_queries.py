"""
@module: tournament queries
"""

# Every read joins the company and its address, so the domain tournament always carries them.
TOURNAMENT_WITH_COMPANY = """
    SELECT
        t.id,
        t.name,
        t.description,
        t.game,
        t.category,
        t.structure,
        t.rounds,
        t.top_cut,
        t.max_players,
        t.entry_fee,
        t.starts_at,
        t.ends_at,
        t.registration_closes_at,
        t.status,
        t.created_at,

        c.id AS company_id,
        c.organizer_id AS company_organizer_id,
        c.name AS company_name,
        c.email AS company_email,
        c.cnpj AS company_cnpj,
        c.phone AS company_phone,
        c.is_headquarters AS company_is_headquarters,
        c.active AS company_active,

        a.id AS address_id,
        a.street,
        a.city,
        a.state,
        a.zip_code

    FROM tournament t

    JOIN company c
        ON c.id = t.company_id

    JOIN address a
        ON a.id = c.address_id
"""

CREATE_TOURNAMENT = """
    INSERT INTO tournament (
        company_id,
        name,
        description,
        game,
        category,
        structure,
        rounds,
        top_cut,
        max_players,
        entry_fee,
        starts_at,
        ends_at,
        registration_closes_at,
        status
    )
    VALUES (
        %(company_id)s,
        %(name)s,
        %(description)s,
        %(game)s,
        %(category)s,
        %(structure)s,
        %(rounds)s,
        %(top_cut)s,
        %(max_players)s,
        %(entry_fee)s,
        %(starts_at)s,
        %(ends_at)s,
        %(registration_closes_at)s,
        %(status)s
    )
    RETURNING id
"""

GET_TOURNAMENT_BY_ID = TOURNAMENT_WITH_COMPANY + """
    WHERE t.id = %(id)s
"""

LIST_OPEN_TOURNAMENTS = TOURNAMENT_WITH_COMPANY + """
    WHERE t.status = 'open'
      AND c.active = TRUE
      AND t.registration_closes_at > %(now)s
      AND (%(game)s IS NULL OR t.game = %(game)s)
      AND (%(city)s IS NULL OR LOWER(a.city) = LOWER(%(city)s))
    ORDER BY t.starts_at, t.id
    LIMIT %(limit)s
    OFFSET %(offset)s
"""

LIST_TOURNAMENTS_BY_ORGANIZER = TOURNAMENT_WITH_COMPANY + """
    WHERE c.organizer_id = %(organizer_id)s
      AND (%(company_id)s IS NULL OR t.company_id = %(company_id)s)
      AND (%(status)s IS NULL OR t.status = %(status)s)
    ORDER BY t.starts_at DESC, t.id DESC
"""

UPDATE_TOURNAMENT = """
    UPDATE tournament
    SET
        name = %(name)s,
        description = %(description)s,
        game = %(game)s,
        category = %(category)s,
        structure = %(structure)s,
        rounds = %(rounds)s,
        top_cut = %(top_cut)s,
        max_players = %(max_players)s,
        entry_fee = %(entry_fee)s,
        starts_at = %(starts_at)s,
        ends_at = %(ends_at)s,
        registration_closes_at = %(registration_closes_at)s
    WHERE id = %(id)s
"""

UPDATE_TOURNAMENT_STATUS = """
    UPDATE tournament
    SET status = %(status)s
    WHERE id = %(id)s
"""
