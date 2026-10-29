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
        fetched_at,
        released_on,
        regulation_mark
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
        fetched_at,
        released_on,
        regulation_mark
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
        %(fetched_at)s,
        %(released_on)s,
        %(regulation_mark)s
    )
    ON CONFLICT (game, api_id, lang) DO UPDATE SET
        name = EXCLUDED.name,
        name_en = EXCLUDED.name_en,
        image_url = COALESCE(NULLIF(EXCLUDED.image_url, ''), card.image_url),
        type = EXCLUDED.type,
        set_name = EXCLUDED.set_name,
        fetched_at = EXCLUDED.fetched_at,
        released_on = COALESCE(EXCLUDED.released_on, card.released_on),
        regulation_mark = COALESCE(EXCLUDED.regulation_mark, card.regulation_mark)
"""

UPSERT_CARD_SEARCH = """
    INSERT INTO card_search (
        game,
        term,
        lang,
        searched_at,
        complete
    )
    VALUES (
        %(game)s,
        %(term)s,
        %(lang)s,
        %(searched_at)s,
        %(complete)s
    )
    ON CONFLICT (game, term, lang) DO UPDATE SET
        searched_at = EXCLUDED.searched_at,
        complete = EXCLUDED.complete
"""

# A fresh, complete search of a shorter term that the term holds: every card
# whose name contains the term contains that term too, so it is stored.
EXISTS_COMPLETE_SEARCH_CONTAINED = """
    SELECT
        1 AS found
    FROM card_search
    WHERE game = %(game)s
      AND lang = %(lang)s
      AND complete
      AND searched_at > %(since)s
      AND term <> %(term)s
      AND strpos(%(term)s, term) > 0
    LIMIT 1
"""

GET_CARD_CATALOG = """
    SELECT
        lang,
        synced_at
    FROM card_catalog
    WHERE game = %(game)s
"""

GET_CARD_CATALOG_SIZES = """
    SELECT
        lang,
        cards
    FROM card_catalog
    WHERE game = %(game)s
"""

UPSERT_CARD_CATALOG = """
    INSERT INTO card_catalog (
        game,
        lang,
        synced_at,
        cards
    )
    VALUES (
        %(game)s,
        %(lang)s,
        %(synced_at)s,
        %(cards)s
    )
    ON CONFLICT (game, lang) DO UPDATE SET
        synced_at = EXCLUDED.synced_at,
        cards = EXCLUDED.cards
"""

# Held by the session of the catalog job, so a second run finds it taken.
TRY_CATALOG_LOCK = "SELECT pg_try_advisory_lock(%(key)s) AS locked"

RELEASE_CATALOG_LOCK = "SELECT pg_advisory_unlock(%(key)s) AS released"
