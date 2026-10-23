"""
@module: card queries
"""

GET_CARD_SEARCH = """
    SELECT
        searched_at
    FROM card_search
    WHERE game = %(game)s
      AND term = %(term)s
      AND lang = %(lang)s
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
        lang,
        name_en,
        fetched_at
    FROM card
    WHERE game = %(game)s
      AND api_id = %(api_id)s
    ORDER BY lang = 'pt' DESC
    LIMIT 1
"""

# Accented letters and their plain ones, so "relampago" finds "Relâmpago" as the
# APIs do. Upper and lower case both: lower() of an accented capital depends
# on the collation of the database.
_ACCENTED = "ÁÀÂÃÄÉÈÊËÍÌÎÏÓÒÔÕÖÚÙÛÜÇÑáàâãäéèêëíìîïóòôõöúùûüçñ"
_PLAIN = "AAAAAEEEEIIIIOOOOOUUUUCNaaaaaeeeeiiiiooooouuuucn"

_FOLDED_TERM = f"lower(translate(%(term)s, '{_ACCENTED}', '{_PLAIN}'))"

# `term` arrives with LIKE wildcards already escaped, so a "%" typed by the
# player is a percent sign and not "anything". The name matches however it is
# capitalized or accented, and a card stored in Portuguese matches by its
# English name too, as the API that brought it did.
LIST_CARDS_BY_NAME = f"""
    SELECT
        id,
        game,
        api_id,
        name,
        image_url,
        type,
        set_name,
        lang,
        name_en,
        fetched_at
    FROM card
    WHERE game = %(game)s
      AND lang = %(lang)s
      AND (
          lower(translate(name, '{_ACCENTED}', '{_PLAIN}'))
              LIKE '%%' || {_FOLDED_TERM} || '%%' ESCAPE '\\'
          OR lower(translate(name_en, '{_ACCENTED}', '{_PLAIN}'))
              LIKE '%%' || {_FOLDED_TERM} || '%%' ESCAPE '\\'
      )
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
        lang,
        name_en,
        fetched_at
    )
    VALUES (
        %(game)s,
        %(api_id)s,
        %(name)s,
        %(image_url)s,
        %(type)s,
        %(set_name)s,
        %(lang)s,
        %(name_en)s,
        %(fetched_at)s
    )
    ON CONFLICT (game, api_id, lang) DO UPDATE SET
        name = EXCLUDED.name,
        name_en = EXCLUDED.name_en,
        image_url = EXCLUDED.image_url,
        type = EXCLUDED.type,
        set_name = EXCLUDED.set_name,
        fetched_at = EXCLUDED.fetched_at
"""

UPSERT_CARD_SEARCH = """
    INSERT INTO card_search (
        game,
        term,
        lang,
        searched_at
    )
    VALUES (
        %(game)s,
        %(term)s,
        %(lang)s,
        %(searched_at)s
    )
    ON CONFLICT (game, term, lang) DO UPDATE SET
        searched_at = EXCLUDED.searched_at
"""
