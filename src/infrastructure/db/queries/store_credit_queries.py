"""
@module: store credit queries
"""

from infrastructure.db.queries.shared_fragments import (
    ACTOR_DISPLAY_NAME,
    ACTOR_PROFILE_JOINS,
)

# Written by the transaction that closes a tournament, where the amount is
# always a grant and the guarded version below would have nothing to guard.
# Unguarded on purpose: a close that silently skipped a cashback row would owe
# a player money with no trace of the omission anywhere.
CREATE_STORE_CREDIT_ENTRY = """
    INSERT INTO store_credit_entry (
        company_id,
        player_id,
        amount_cents,
        reason,
        note,
        created_by,
        tournament_id,
        created_at
    )
    VALUES (
        %(company_id)s,
        %(player_id)s,
        %(amount_cents)s,
        %(reason)s,
        %(note)s,
        %(created_by)s,
        %(tournament_id)s,
        %(created_at)s
    )
    RETURNING id
"""

# The movement the counter keys in, with the rule that the balance never goes
# below zero written into the statement itself rather than only checked before
# it. The service reads the balance first, so the refusal the organizer sees
# can name what is actually available; this WHERE is what makes that refusal
# true even when two sales are rung up at the same instant.
#
# Writing nothing is how it refuses: rowcount zero, and the caller answers the
# same 400 it would have answered from the reading.
CREATE_STORE_CREDIT_ENTRY_IF_COVERED = """
    INSERT INTO store_credit_entry (
        company_id,
        player_id,
        amount_cents,
        reason,
        note,
        created_by,
        tournament_id,
        created_at
    )
    SELECT
        %(company_id)s,
        %(player_id)s,
        %(amount_cents)s,
        %(reason)s,
        %(note)s,
        %(created_by)s,
        %(tournament_id)s,
        %(created_at)s
    WHERE COALESCE(
            (
                SELECT SUM(amount_cents)
                FROM store_credit_entry
                WHERE company_id = %(company_id)s
                  AND player_id = %(player_id)s
            ),
            0
          ) + %(amount_cents)s >= 0
    RETURNING id
"""

# Taken inside the transaction that keys a movement in, before the balance is
# read. The guard above reads the sum in the snapshot of its own statement, so
# two redemptions arriving together would both see the balance they started
# from and both fit inside it. Locking the player makes the second one wait
# and add itself up again, after the first one is already a row.
#
# The player and not the company: one row per customer is the narrowest thing
# that serializes a double spend, and locking the store would queue every
# counter of a busy afternoon behind one sale.
LOCK_PLAYER_FOR_CREDIT = """
    SELECT id
    FROM player
    WHERE id = %(player_id)s
    FOR UPDATE
"""

# Which movement of a balance is the last one, which is the whole of the rule
# about undoing: only the last movement of one player at one store can be
# reversed. Read twice on an undo — once to decide, and once inside the lock
# that writes — because between the two a sale can be rung up at the counter.
#
# MAX over the index that starts with the pair, so it is a lookup and not a
# scan of the movements of the chain.
GET_LAST_STORE_CREDIT_ENTRY_ID = """
    SELECT MAX(id) AS last_id
    FROM store_credit_entry
    WHERE company_id = %(company_id)s
      AND player_id = %(player_id)s
"""

GET_STORE_CREDIT_BALANCE = """
    SELECT COALESCE(SUM(amount_cents), 0) AS balance_cents
    FROM store_credit_entry
    WHERE company_id = %(company_id)s
      AND player_id = %(player_id)s
"""

# The whole statement of one player at one store, newest first. The id breaks
# the tie because the close of a tournament writes the cashback and the prize
# of the same player in one transaction, on the same timestamp, and a
# statement whose order changes between two reads is a statement nobody
# trusts.
#
# Who keyed it in is named with ACTOR_DISPLAY_NAME and not with `u.name`: the
# counter reads this statement to ask who put a movement in, and the answer
# has to be the name the rest of the screen gives that person. See
# ACTOR_PROFILE_JOINS for why the account name is not it.
#
# The profile joins hang off the account, which is itself joined on the
# nullable `created_by`: a movement the close of a tournament wrote has nobody
# behind it, every join misses, and the column comes back null exactly as
# before.
_STORE_CREDIT_ENTRY_COLUMNS = f"""
    SELECT
        e.id,
        e.company_id,
        e.player_id,
        e.amount_cents,
        e.reason,
        e.note,
        e.created_by,
        e.tournament_id,
        e.created_at,
        t.name AS tournament_name,
        {ACTOR_DISPLAY_NAME} AS created_by_name
    FROM store_credit_entry e
    LEFT JOIN tournament t ON t.id = e.tournament_id
    LEFT JOIN users u ON u.id = e.created_by""" + ACTOR_PROFILE_JOINS

LIST_STORE_CREDIT_ENTRIES = _STORE_CREDIT_ENTRY_COLUMNS + """
    WHERE e.company_id = %(company_id)s
      AND e.player_id = %(player_id)s
    ORDER BY e.created_at DESC, e.id DESC
"""

GET_STORE_CREDIT_ENTRY_BY_ID = _STORE_CREDIT_ENTRY_COLUMNS + """
    WHERE e.id = %(id)s
"""

# The wallet of a player: one row per store they have credit at, with the
# store whole so the screen can say where it is.
#
# Zero is left out, and that is the point of the HAVING. A player who spent
# everything they had at a store is not a customer of that store's credit
# programme any more, and a wallet listing a column of zeroes is a wallet
# nobody reads. The statement of that store is still there to be opened
# directly, so nothing is lost.
#
# Every selected column is repeated in the GROUP BY instead of leaning on the
# primary keys: the address arrives through a LEFT JOIN, and a company with no
# address row would group by a null a.id, where the functional dependency
# Postgres allows no longer holds.
LIST_STORE_CREDIT_BALANCES_BY_PLAYER = """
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
        a.longitude,
        SUM(e.amount_cents) AS balance_cents
    FROM store_credit_entry e
    JOIN company c ON c.id = e.company_id
    LEFT JOIN address a ON a.id = c.address_id
    WHERE e.player_id = %(player_id)s
    GROUP BY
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
    HAVING SUM(e.amount_cents) <> 0
    ORDER BY c.name, c.id
"""

# The same balances read from behind the counter, by player instead of by
# store, for the organizer typing a name to find who is standing in front of
# them.
#
# Zero stays in here, unlike the wallet. The organizer is looking somebody up
# to ring up a sale, and "this player has nothing left" is the answer they
# need: dropping the row would make a spent balance indistinguishable from a
# name that was typed wrong.
#
# A null pattern means no search box was filled in, which lists everybody the
# store has ever credited. Written as a single statement with the filter
# optional, rather than two queries, so there is one definition of who counts
# as a customer of this store.
SEARCH_STORE_CREDIT_BALANCES_BY_COMPANY = """
    SELECT
        p.id AS player_id,
        p.name AS player_name,
        SUM(e.amount_cents) AS balance_cents
    FROM store_credit_entry e
    JOIN player p ON p.id = e.player_id
    WHERE e.company_id = %(company_id)s
      AND (%(pattern)s IS NULL OR p.name ILIKE %(pattern)s)
    GROUP BY p.id, p.name
    ORDER BY p.name, p.id
"""
