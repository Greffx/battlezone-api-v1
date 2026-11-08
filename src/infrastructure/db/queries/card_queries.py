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
# lower, exactly as `fold` does. The columns `name_fold` and `name_en_fold` (changeSet
# 069) hold it already, generated from `name` and `name_en`, so a search computes it
# for the term only; the trigram indexes (changeSet 070) are on those columns.
def _folded(column: str) -> str:
    """SQL of a column or parameter with no accents and no capitals."""
    return f"lower(translate({column}, '{ACCENTED}', '{PLAIN}'))"


_FOLDED_TERM = _folded("%(term)s")
_FOLDED_EXACT = _folded("%(exact)s")

_CARD_COLUMNS = """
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
        regulation_mark"""

# `term` arrives with LIKE wildcards already escaped, so a "%" typed by the
# player is a percent sign and not "anything". The name matches however it is
# capitalized or accented, and a card stored in Portuguese matches by its
# English name too, as the API that brought it did.
_CONTAINS = f"""
      AND (
          name_fold LIKE '%%' || {_FOLDED_TERM} || '%%' ESCAPE '\\'
          OR name_en_fold LIKE '%%' || {_FOLDED_TERM} || '%%' ESCAPE '\\'
      )"""

# The order is the key of Card.rank: name starting with the term first, then the
# English name, then the id, compared byte by byte (COLLATE "C") as Python compares
# strings. COALESCE of the folds is the fold of COALESCE (the fold of NULL is NULL).
_RANKED = f"""
    ORDER BY
        CASE
            WHEN name_fold LIKE {_FOLDED_TERM} || '%%' ESCAPE '\\'
              OR name_en_fold LIKE {_FOLDED_TERM} || '%%' ESCAPE '\\'
            THEN 0
            ELSE 1
        END,
        COALESCE(name_en_fold, name_fold) COLLATE "C",
        api_id COLLATE "C"
"""

LIST_CARDS_BY_NAME = f"""
    SELECT{_CARD_COLUMNS}
    FROM card
    WHERE game = %(game)s
      AND lang = %(lang)s{_CONTAINS}{_RANKED}    LIMIT %(limit)s
"""

# The same, one card for each name before the cut: the key is the one of `same_card`
# (the English name, else the name), and the card kept is the one with a picture and then
# the lowest id, the same in every page. A name with many rows ("Lightning Bolt" printed
# by a search and again by the catalog) would otherwise use up the 60 of a page and be
# joined into one card only afterwards.
LIST_CARDS_BY_NAME_ONE_PER_NAME = f"""
    SELECT{_CARD_COLUMNS}
    FROM (
        SELECT DISTINCT ON (lower(COALESCE(NULLIF(name_en, ''), name)))
            {_CARD_COLUMNS.strip()}, name_fold, name_en_fold
        FROM card
        WHERE game = %(game)s
          AND lang = %(lang)s{_CONTAINS}
        ORDER BY
            lower(COALESCE(NULLIF(name_en, ''), name)),
            (image_url = ''),
            api_id COLLATE "C"
    ) one_per_name{_RANKED}    LIMIT %(limit)s
"""

# The cards of this exact name (folded), every print of it. The LIKE stays so the
# trigram indexes find the rows; the equality keeps only the name asked for. They all have
# the same search key, so the order is only for the import, which keeps the first of an id:
# the print with a picture, then the lowest id.
LIST_CARDS_NAMED = f"""
    SELECT{_CARD_COLUMNS}
    FROM card
    WHERE game = %(game)s
      AND lang = %(lang)s{_CONTAINS}
      AND (name_fold = {_FOLDED_EXACT} OR name_en_fold = {_FOLDED_EXACT})
    ORDER BY (image_url = ''), api_id COLLATE "C"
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

# The statement timeout of the whole session of the catalog job, set after the lock of a game is
# taken: a lock someone holds on `card` ends a call in an error instead of holding the job and the
# lock of the game. It is the session's (`false`), so it lasts past the commits.
SET_SESSION_STATEMENT_TIMEOUT = "SELECT set_config('statement_timeout', %(ms)s, false)"

# For the delete below, on its own transaction (`true`): the same timeout, and no nested loop. The
# `NOT EXISTS` is an anti-join on the ids of the decklists; with no statistics on a table that just
# grew the planner can choose a nested loop for it, and 20,000 candidates against 60,000 ids took
# 57 s (a hash anti-join takes 0.1 s). A hash is the right plan whatever the sizes.
SET_STATEMENT_TIMEOUT = (
    "SELECT set_config('statement_timeout', %(ms)s, true), "
    "set_config('enable_nestloop', 'off', true)"
)

# The highest id of `card`: a row a load creates has a higher one (`id` is an identity), and one it
# only updates keeps its own.
GET_LAST_CARD_ID = "SELECT COALESCE(MAX(id), 0) AS id FROM card"

# The cards a load no longer brought (not stamped since `before`) and that no decklist has, the
# oldest first and no more than `limit`, and only the ones created after `after_id` (0 for any):
# one load may delete only a share of the language, so a source that answered half of itself does
# not empty the catalog. The `api_id` of a card in a decklist or in a saved decklist is read once,
# in the CTE, and the anti-join probes it for each candidate (`NOT IN` over it took minutes with
# 400,000 ids).
DELETE_STALE_CARDS = """
    WITH in_decklists AS MATERIALIZED (
        SELECT c->>'apiId' AS api_id
        FROM decklist d, jsonb_array_elements(d.cards) c
        UNION
        SELECT c->>'apiId'
        FROM saved_decklist s, jsonb_array_elements(s.cards) c
    ), stale AS (
        SELECT id
        FROM card
        WHERE game = %(game)s
          AND lang = %(lang)s
          AND id > %(after_id)s
          AND fetched_at >= %(since)s
          AND fetched_at < %(before)s
          AND NOT EXISTS (SELECT 1 FROM in_decklists u WHERE u.api_id = card.api_id)
        ORDER BY fetched_at, id
        LIMIT %(limit)s
    )
    DELETE FROM card
    USING stale
    WHERE card.id = stale.id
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
