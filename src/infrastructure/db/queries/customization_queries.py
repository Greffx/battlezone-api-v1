"""
@module: customization queries

Prices live in the rows of customization_item; nothing here knows one.
"""

_ITEM_COLUMNS = """
        i.id,
        i.style_id,
        s.slug AS style_slug,
        s.name AS style_name,
        s.game,
        s.is_launch,
        i.kind,
        i.slug,
        i.name,
        i.rarity,
        i.price,
        i.is_active,
        i.is_hidden,
        i.sort_order
"""

_ITEM_FROM = """
    FROM customization_item i
    JOIN customization_style s ON s.id = i.style_id
"""

# What the shop lists to one player. A hidden item is listed only to who owns it, and an
# inactive one to nobody. `player_id` is NULL for who has no player row yet.
LIST_CATALOG_ITEMS = f"""
    SELECT {_ITEM_COLUMNS}
    {_ITEM_FROM}
    WHERE i.is_active
      AND (%(kind)s::VARCHAR IS NULL OR i.kind = %(kind)s)
      AND (%(rarity)s::VARCHAR IS NULL OR i.rarity = %(rarity)s)
      AND (
        %(collection)s::VARCHAR IS NULL
        OR (%(collection)s = 'cardgame' AND s.game IS NOT NULL)
        OR (%(collection)s = 'regular' AND s.game IS NULL)
      )
      AND (
        NOT i.is_hidden
        OR EXISTS (
          SELECT 1
          FROM player_item pi
          WHERE pi.item_id = i.id
            AND pi.player_id = %(player_id)s::BIGINT
        )
      )
    ORDER BY s.sort_order, i.sort_order, i.id
"""

GET_CUSTOMIZATION_ITEM = f"""
    SELECT {_ITEM_COLUMNS}
    {_ITEM_FROM}
    WHERE i.id = %(id)s
"""

_OWNED_SELECT = f"""
    SELECT
        pi.id AS player_item_id,
        pi.player_id,
        pi.item_id,
        pi.variant,
        pi.source,
        pi.price_paid,
        pi.acquired_at,
        {_ITEM_COLUMNS}
    FROM player_item pi
    JOIN customization_item i ON i.id = pi.item_id
    JOIN customization_style s ON s.id = i.style_id
    WHERE pi.player_id = %(player_id)s
      AND i.is_active
"""

# The latest year first: of the Champion award a player may own one per year, and the first
# possession of an item is the one a screen equips.
LIST_OWNED_ITEMS = (
    _OWNED_SELECT + "    ORDER BY s.sort_order, i.sort_order, pi.variant DESC, pi.id DESC\n"
)

# A possession the player does own and that is still on sale or equippable. Used to check
# what a save equips: another player's id, or an inactive item, is simply not here.
LIST_OWNED_ITEMS_BY_IDS = _OWNED_SELECT + "      AND pi.id = ANY(%(ids)s)\n"

# The row of the balance, held until the purchase or the save ends: it serializes everything
# that spends the coins or rewrites the equipped items of one player.
LOCK_PLAYER = """
    SELECT
        id,
        coins
    FROM player
    WHERE id = %(id)s
    FOR UPDATE
"""

PLAYER_HAS_ITEM = """
    SELECT 1
    FROM player_item
    WHERE player_id = %(player_id)s
      AND item_id = %(item_id)s
    LIMIT 1
"""

# DO NOTHING instead of a failing INSERT: the UNIQUE is the last guard, and an aborted
# statement would poison the transaction that is still to roll back.
CREATE_PLAYER_ITEM = """
    INSERT INTO player_item (
        player_id,
        item_id,
        variant,
        source,
        price_paid
    )
    VALUES (
        %(player_id)s,
        %(item_id)s,
        %(variant)s,
        %(source)s,
        %(price_paid)s
    )
    ON CONFLICT (player_id, item_id, variant) DO NOTHING
    RETURNING id
"""

# The balance can never go below zero: the guard is part of the statement.
DEBIT_COINS = """
    UPDATE player
    SET coins = coins - %(price)s
    WHERE id = %(id)s
      AND coins >= %(price)s
    RETURNING coins
"""

GET_CUSTOMIZATION = """
    SELECT
        player_id,
        background_id,
        border_id,
        frame_id,
        title_id,
        emblem_ids,
        dim_percent,
        motion,
        accent,
        showcases,
        favorite_decklist_id,
        bio,
        avatar_ext,
        updated_at
    FROM player_customization
    WHERE player_id = %(player_id)s
"""

# The photo (`avatar_ext`) is not rewritten on conflict: it has its own statement, and a save
# of the profile must not undo an upload that landed meanwhile.
SAVE_CUSTOMIZATION = """
    INSERT INTO player_customization (
        player_id,
        background_id,
        border_id,
        frame_id,
        title_id,
        emblem_ids,
        dim_percent,
        motion,
        accent,
        showcases,
        favorite_decklist_id,
        bio,
        avatar_ext,
        updated_at
    )
    VALUES (
        %(player_id)s,
        %(background_id)s,
        %(border_id)s,
        %(frame_id)s,
        %(title_id)s,
        %(emblem_ids)s,
        %(dim_percent)s,
        %(motion)s,
        %(accent)s,
        %(showcases)s,
        %(favorite_decklist_id)s,
        %(bio)s,
        %(avatar_ext)s,
        now()
    )
    ON CONFLICT (player_id) DO UPDATE SET
        background_id = EXCLUDED.background_id,
        border_id = EXCLUDED.border_id,
        frame_id = EXCLUDED.frame_id,
        title_id = EXCLUDED.title_id,
        emblem_ids = EXCLUDED.emblem_ids,
        dim_percent = EXCLUDED.dim_percent,
        motion = EXCLUDED.motion,
        accent = EXCLUDED.accent,
        showcases = EXCLUDED.showcases,
        favorite_decklist_id = EXCLUDED.favorite_decklist_id,
        bio = EXCLUDED.bio,
        updated_at = EXCLUDED.updated_at
"""

# What a deleted account wrote about itself on its profile: the bio (free text, it can carry a
# phone number) and the pointer to the photo. The file goes in the service, after the commit.
ANONYMIZE_PLAYER_CUSTOMIZATION = """
    UPDATE player_customization
    SET bio = NULL,
        avatar_ext = NULL,
        updated_at = now()
    WHERE player_id IN (
        SELECT id
        FROM player
        WHERE user_id = %(user_id)s
    )
"""

# The photo alone: creates the row with the defaults when the player never saved anything.
SAVE_AVATAR_EXT = """
    INSERT INTO player_customization (
        player_id,
        avatar_ext,
        updated_at
    )
    VALUES (
        %(player_id)s,
        %(avatar_ext)s,
        now()
    )
    ON CONFLICT (player_id) DO UPDATE SET
        avatar_ext = EXCLUDED.avatar_ext,
        updated_at = EXCLUDED.updated_at
"""
