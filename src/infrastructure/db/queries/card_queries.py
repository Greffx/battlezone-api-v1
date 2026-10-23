"""
@module: card queries
"""

GET_CARD_SEARCH = """
    SELECT
        searched_at
    FROM card_search
    WHERE game = %(game)s
      AND term = %(term)s
"""

GET_CARD = """
    SELECT
        id,
        game,
        api_id,
        name,
        image_url,
        type,
        set_name,
        fetched_at
    FROM card
    WHERE game = %(game)s
      AND api_id = %(api_id)s
"""

# `term` arrives with LIKE wildcards already escaped, so a "%" typed by the
# player is a percent sign and not "anything". ILIKE: the name matches however
# it is capitalized.
LIST_CARDS_BY_NAME = """
    SELECT
        id,
        game,
        api_id,
        name,
        image_url,
        type,
        set_name,
        fetched_at
    FROM card
    WHERE game = %(game)s
      AND name ILIKE '%%' || %(term)s || '%%' ESCAPE '\\'
    ORDER BY name, api_id
    LIMIT %(limit)s
"""

UPSERT_CARD = """
    INSERT INTO card (
        game,
        api_id,
        name,
        image_url,
        type,
        set_name,
        fetched_at
    )
    VALUES (
        %(game)s,
        %(api_id)s,
        %(name)s,
        %(image_url)s,
        %(type)s,
        %(set_name)s,
        %(fetched_at)s
    )
    ON CONFLICT (game, api_id) DO UPDATE SET
        name = EXCLUDED.name,
        image_url = EXCLUDED.image_url,
        type = EXCLUDED.type,
        set_name = EXCLUDED.set_name,
        fetched_at = EXCLUDED.fetched_at
"""

UPSERT_CARD_SEARCH = """
    INSERT INTO card_search (
        game,
        term,
        searched_at
    )
    VALUES (
        %(game)s,
        %(term)s,
        %(searched_at)s
    )
    ON CONFLICT (game, term) DO UPDATE SET
        searched_at = EXCLUDED.searched_at
"""
