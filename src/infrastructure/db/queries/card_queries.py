"""
@module: card queries
"""

from application.domain.models.card import ACCENTED, PLAIN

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

# The cards of a list at once, the Portuguese row of an id first: the name and
# the picture a decklist keeps come from here.
GET_CARDS_BY_API_IDS = """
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
      AND api_id = ANY(%(api_ids)s)
    ORDER BY api_id, lang = 'pt' DESC
"""

# The fold of Card.matches and Card.rank, in SQL: translate the accents, then
# lower, exactly as `fold` does.
def _folded(column: str) -> str:
    """SQL of a column or parameter with no accents and no capitals."""
    return f"lower(translate({column}, '{ACCENTED}', '{PLAIN}'))"


_FOLDED_TERM = _folded("%(term)s")

# `term` arrives with LIKE wildcards already escaped, so a "%" typed by the
# player is a percent sign and not "anything". The name matches however it is
# capitalized or accented, and a card stored in Portuguese matches by its
# English name too, as the API that brought it did. The order is the key of
# Card.rank: name starting with the term first, then the English name, then
# the id, compared byte by byte (COLLATE "C") as Python compares strings.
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
          {_folded("name")} LIKE '%%' || {_FOLDED_TERM} || '%%' ESCAPE '\\'
          OR {_folded("name_en")} LIKE '%%' || {_FOLDED_TERM} || '%%' ESCAPE '\\'
      )
    ORDER BY
        CASE
            WHEN {_folded("name")} LIKE {_FOLDED_TERM} || '%%' ESCAPE '\\'
              OR {_folded("name_en")} LIKE {_FOLDED_TERM} || '%%' ESCAPE '\\'
            THEN 0
            ELSE 1
        END,
        {_folded("COALESCE(name_en, name)")} COLLATE "C",
        api_id COLLATE "C"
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
