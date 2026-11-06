"""
@module: achievement rule queries

What a player has done, counted over the finished tournaments they really played
(a `confirmed` or `checked_in` registration), and the items the rules give for it.
One statement counts for one player, for a few or for everybody, and the grant and
the progress read it through the same fragment, so the screen cannot show a count
the grant did not use.
"""

from infrastructure.db.queries.shared_fragments import ACTIVE_REGISTRATION_STATUSES

# `%(player_ids)s` is a list of player ids, or NULL for every player. One row per
# player and metric (and game, for `game_wins`: the other metrics have NULL there),
# and none for a metric the player has at zero.
_METRICS = f"""
    played AS (
        SELECT
            r.player_id,
            t.game,
            t.category,
            r.placement
        FROM registration r

        JOIN tournament t
            ON t.id = r.tournament_id

        WHERE t.status = 'finished'
          AND r.status IN {ACTIVE_REGISTRATION_STATUSES}
          AND (%(player_ids)s::BIGINT[] IS NULL OR r.player_id = ANY(%(player_ids)s::BIGINT[]))
    ),
    metrics AS (
        SELECT player_id, 'tournaments_played' AS metric, NULL::VARCHAR AS game, COUNT(*) AS value
        FROM played
        GROUP BY player_id
        UNION ALL
        SELECT player_id, 'tournaments_won', NULL, COUNT(*)
        FROM played
        WHERE placement = 1
        GROUP BY player_id
        UNION ALL
        SELECT player_id, 'podiums', NULL, COUNT(*)
        FROM played
        WHERE placement BETWEEN 1 AND 3
        GROUP BY player_id
        UNION ALL
        SELECT player_id, 'distinct_games_won', NULL, COUNT(DISTINCT game)
        FROM played
        WHERE placement = 1
        GROUP BY player_id
        UNION ALL
        SELECT player_id, 'regional_won', NULL, COUNT(*)
        FROM played
        WHERE placement = 1 AND category = 'regional'
        GROUP BY player_id
        UNION ALL
        SELECT player_id, 'game_wins', game, COUNT(*)
        FROM played
        WHERE placement = 1
        GROUP BY player_id, game
    )
"""

# Hands every active item whose rule is met to the players asked for. A possession
# that already exists is left alone, and only the rows really written come back, so
# the caller notifies what is new and nothing else.
GRANT_ACHIEVEMENTS = f"""
    WITH {_METRICS},
    earned AS (
        SELECT
            m.player_id,
            rule.item_id
        FROM achievement_rule rule

        JOIN customization_item i
            ON i.id = rule.item_id
           AND i.is_active

        JOIN metrics m
            ON m.metric = rule.metric
           AND m.game IS NOT DISTINCT FROM rule.game

        WHERE m.value >= rule.target
    ),
    inserted AS (
        INSERT INTO player_item (
            player_id,
            item_id,
            variant,
            source,
            price_paid
        )
        SELECT
            player_id,
            item_id,
            '',
            'achievement',
            0
        FROM earned
        ON CONFLICT (player_id, item_id, variant) DO NOTHING
        RETURNING player_id, item_id
    )
    SELECT
        inserted.player_id,
        p.user_id,
        i.id AS item_id,
        i.slug,
        i.name
    FROM inserted

    JOIN player p
        ON p.id = inserted.player_id

    JOIN customization_item i
        ON i.id = inserted.item_id

    ORDER BY inserted.player_id, i.sort_order, i.id
"""

# Every active item with a rule, in the order of the shop, with the count of one
# player. `%(player_ids)s` holds that one id (a player who does not exist yet is an
# empty list: everything at zero). A player_item with an empty variant is the
# achievement; the possession is what says "unlocked", never the count.
LIST_ACHIEVEMENT_PROGRESS = f"""
    WITH {_METRICS}
    SELECT
        i.id AS item_id,
        i.slug,
        s.slug AS style_slug,
        i.kind,
        i.name,
        i.rarity,
        rule.metric,
        rule.target,
        rule.game,
        COALESCE(m.value, 0) AS current,
        pi.id IS NOT NULL AS unlocked,
        pi.acquired_at
    FROM achievement_rule rule

    JOIN customization_item i
        ON i.id = rule.item_id

    JOIN customization_style s
        ON s.id = i.style_id

    LEFT JOIN metrics m
        ON m.metric = rule.metric
       AND m.game IS NOT DISTINCT FROM rule.game

    LEFT JOIN player_item pi
        ON pi.item_id = i.id
       AND pi.variant = ''
       AND pi.player_id = ANY(%(player_ids)s::BIGINT[])

    WHERE i.is_active
    ORDER BY i.sort_order, i.id
"""

# The four items of the yearly Champion award, given with the year in `variant`.
# `%(player_ids)s` are the winners and `%(year)s` the year as text. Only the rows
# really written come back, one per item, so a second run answers nothing.
GRANT_ANNUAL_AWARD = """
    WITH inserted AS (
        INSERT INTO player_item (
            player_id,
            item_id,
            variant,
            source,
            price_paid
        )
        SELECT
            winner.player_id,
            i.id,
            %(year)s,
            'award',
            0
        FROM UNNEST(%(player_ids)s::BIGINT[]) AS winner(player_id)

        CROSS JOIN customization_item i

        WHERE i.slug IN ('award-background', 'award-border', 'award-frame', 'award-title')
        ON CONFLICT (player_id, item_id, variant) DO NOTHING
        RETURNING player_id, item_id
    )
    SELECT
        inserted.player_id,
        p.user_id,
        i.id AS item_id,
        i.slug,
        i.name
    FROM inserted

    JOIN player p
        ON p.id = inserted.player_id

    JOIN customization_item i
        ON i.id = inserted.item_id

    ORDER BY inserted.player_id, i.sort_order, i.id
"""
