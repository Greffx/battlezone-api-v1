"""
@module: tournament queries
"""

from infrastructure.db.queries.shared_fragments import occupies_seat

# Every read joins the company and its address, so the domain tournament always
# carries them. The column list and the source are separate constants because
# the public listing has to slot its distance column and the lateral that
# computes it in between, and still share one copy of everything else.
#
# The list ends on a comma: each query closes it with its own distance column.
_TOURNAMENT_COLUMNS = """
    SELECT
        t.id,
        t.name,
        t.description,
        t.game,
        t.category,
        t.structure,
        t.card_format,
        t.rounds,
        t.top_cut,
        t.max_players,
        t.entry_fee,
        t.cashback,
        t.requires_decklist,
        t.allows_waitlist,
        t.starts_at,
        t.ends_at,
        t.registration_closes_at,
        t.status,
        t.created_at,

        seats.occupied_seats,
        queue.waitlisted_count,
        -- Whether any live registration of the tournament sent its decklist: the
        -- organizer screen locks the card format on it. A cancelled one does
        -- not count; if it comes back it owes the list again, checked as it is.
        EXISTS (
            SELECT 1
            FROM registration sent_r
            JOIN decklist sent_d
                ON sent_d.registration_id = sent_r.id
            WHERE sent_r.tournament_id = t.id
              AND sent_r.status <> 'cancelled'
              AND sent_d.submitted_at IS NOT NULL
        ) AS decklist_sent,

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
        a.zip_code,
"""

_TOURNAMENT_SOURCE = f"""
    FROM tournament t

    JOIN company c
        ON c.id = t.company_id

    JOIN address a
        ON a.id = c.address_id

    -- Mirrors COUNT_OCCUPIED_SEATS and Registration.occupies_seat, through
    -- the one fragment both counts read. A lateral
    -- instead of a subquery in the SELECT so the WHERE can filter by it too,
    -- and so a list costs one trip rather than one per row. LOCALTIMESTAMP,
    -- not NOW(), because the column has no timezone and the session already
    -- runs on the platform one.
    LEFT JOIN LATERAL (
        SELECT COUNT(*) AS occupied_seats
        FROM registration r
        WHERE r.tournament_id = t.id
          AND {occupies_seat("LOCALTIMESTAMP")}
    ) seats ON TRUE

    -- Quem espera na fila nao ocupa vaga, entao conta a parte. O numero
    -- diz a posicao de quem entrar agora, que e o que a tela promete.
    LEFT JOIN LATERAL (
        SELECT COUNT(*) AS waitlisted_count
        FROM registration r
        WHERE r.tournament_id = t.id
          AND r.status = 'waitlisted'
    ) queue ON TRUE
"""

# Reads that take no position have no distance to report, and say so instead of
# leaving the column out, so every row the repository builds has the same shape.
_NO_DISTANCE_COLUMN = """
        NULL::double precision AS distance_km
"""

_DISTANCE_COLUMN = """
        geo.distance_km
"""

# Haversine in kilometres between the player and the store, 6371 being the
# Earth radius. No PostGIS needed. It lives in a lateral, like the seat count:
# the SELECT, the WHERE and the ORDER BY all read one column instead of each
# carrying its own copy of the formula, free to drift from the others.
#
# latitude and longitude are NUMERIC and radians() takes a double, hence the
# casts. least and greatest clamp the cosine into the [-1, 1] that acos
# accepts: for a store sitting exactly where the player is, the floating point
# sum lands a hair above 1 and acos answers "input is out of range" instead of 0.
#
# The subquery answers nothing when there is no position to measure from, or
# when the store was never located, so distance_km comes out NULL rather than a
# misleading zero.
_DISTANCE_LATERAL = """
    LEFT JOIN LATERAL (
        SELECT 6371 * acos(
            least(1, greatest(-1,
                cos(radians(%(latitude)s::double precision))
                * cos(radians(a.latitude::double precision))
                * cos(
                    radians(a.longitude::double precision)
                    - radians(%(longitude)s::double precision)
                  )
                + sin(radians(%(latitude)s::double precision))
                * sin(radians(a.latitude::double precision))
            ))
        ) AS distance_km
        WHERE %(latitude)s IS NOT NULL
          AND %(longitude)s IS NOT NULL
          AND a.latitude IS NOT NULL
          AND a.longitude IS NOT NULL
    ) geo ON TRUE
"""

TOURNAMENT_WITH_COMPANY = _TOURNAMENT_COLUMNS + _NO_DISTANCE_COLUMN + _TOURNAMENT_SOURCE

CREATE_TOURNAMENT = """
    INSERT INTO tournament (
        company_id,
        name,
        description,
        game,
        category,
        structure,
        card_format,
        rounds,
        top_cut,
        max_players,
        entry_fee,
        cashback,
        requires_decklist,
        allows_waitlist,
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
        %(card_format)s,
        %(rounds)s,
        %(top_cut)s,
        %(max_players)s,
        %(entry_fee)s,
        %(cashback)s,
        %(requires_decklist)s,
        %(allows_waitlist)s,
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

# Mirrors Tournament.effective_status for the open case: published, company
# active and deadline still ahead. Paging has to happen in SQL, so this one
# condition lives in both places.
_LIST_OPEN_FILTERS = """
    WHERE t.status = 'open'
      AND c.active = TRUE
      AND t.registration_closes_at > %(now)s
      -- Explicit, even though the validation already keeps the deadline at or
      -- before the start: a row edited outside the API must not put a running
      -- or finished tournament back in front of players.
      AND t.starts_at > %(now)s
      -- A full tournament only stays listed when it can still take people on
      -- the waitlist. Without a queue, showing it is offering what is gone.
      AND (t.allows_waitlist = TRUE OR seats.occupied_seats < t.max_players)
      AND (%(game)s IS NULL OR t.game = %(game)s)
      AND (%(city)s IS NULL OR LOWER(a.city) = LOWER(%(city)s))
      -- Nothing to cut without a position: then every distance is NULL and the
      -- radius is ignored. A NULL distance also means a store the geocoder
      -- never located, and that one stays in the result. The missing
      -- coordinate is our gap, not the organizer's, and a tournament that
      -- vanishes from every nearby search without a word is worse than one
      -- listed with an unknown distance, which the client can label or hide.
      AND (
        geo.distance_km IS NULL
        OR %(radius_km)s IS NULL
        OR geo.distance_km <= %(radius_km)s
      )
    -- With a position the nearest store comes first and the start date breaks
    -- ties. Without one every distance is NULL, every row ties, and this is
    -- the plain soonest-first order the endpoint has always answered with.
    -- Either way the stores with no coordinates sort at the end.
    ORDER BY geo.distance_km ASC NULLS LAST, t.starts_at, t.id
    LIMIT %(limit)s
    OFFSET %(offset)s
"""

LIST_OPEN_TOURNAMENTS = (
    _TOURNAMENT_COLUMNS
    + _DISTANCE_COLUMN
    + _TOURNAMENT_SOURCE
    + _DISTANCE_LATERAL
    + _LIST_OPEN_FILTERS
)

# No status filter here on purpose: the status is derived from the clock, so
# filtering the stored column would answer with the wrong set. The service
# filters the result through Tournament.effective_status instead.
LIST_TOURNAMENTS_BY_ORGANIZER = TOURNAMENT_WITH_COMPANY + """
    WHERE c.organizer_id = %(organizer_id)s
      AND (%(company_id)s IS NULL OR t.company_id = %(company_id)s)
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
        card_format = %(card_format)s,
        rounds = %(rounds)s,
        top_cut = %(top_cut)s,
        max_players = %(max_players)s,
        entry_fee = %(entry_fee)s,
        cashback = %(cashback)s,
        requires_decklist = %(requires_decklist)s,
        allows_waitlist = %(allows_waitlist)s,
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

# The status change that closes a tournament, and the guard that makes closing
# it idempotent. The WHERE is what refuses the second call instead of a read
# before the write: two clicks on "finish" would both read "open" and both pay
# the ranking points. The row count says whether this call is the one that
# closed it, and the repository answers nothing when it is not.
FINISH_TOURNAMENT = """
    UPDATE tournament
    SET status = 'finished'
    WHERE id = %(id)s
      AND status NOT IN ('finished', 'cancelled')
"""

# The status change that puts a tournament under way, written the same way the
# close is and for the same reason: two clicks on "start" would both read
# `open` and both pass the validation, and the second one has to write
# nothing. Only a published tournament moves, which is what refuses a draft, a
# cancelled or finished one, and one that is already running — the row count
# says whether this call is the one that started it.
#
# `in_progress` is a stored status from here on. Nothing derives it from the
# clock any more, so this statement is the only way a tournament ever reaches
# it, and the close is the only way out.
START_TOURNAMENT = """
    UPDATE tournament
    SET status = 'in_progress'
    WHERE id = %(id)s
      AND status = 'open'
"""

# Run by the start, on its cursor and only once START_TOURNAMENT moved the
# row: whoever had not paid is out, and gets nothing back because nothing was
# paid. A hold or a payment still inside its deadline goes too — the
# tournament is being played, and a seat waiting for money is not in it.
CANCEL_UNPAID_REGISTRATIONS = """
    UPDATE registration
    SET status = 'cancelled',
        held_until = NULL
    WHERE tournament_id = %(id)s
      AND status IN ('held', 'awaiting_payment')
"""

# Run by the start, on its cursor and only once START_TOURNAMENT moved the
# row: whoever still owes a decklist when the tournament starts is out, and
# gets the entry fee back as credit at the store of the tournament.
#
# One statement and not a read in the service followed by writes, so the rows
# refunded are exactly the rows cancelled here: a list sent in between a read
# and the start could not be refunded and then cancelled anyway. The status in
# the WHERE is the guard of the refund — a cancelled row is never picked again
# — and the conditional start in front of it is the other: a second start
# writes nothing and never reaches this. A free tournament cancels and pays
# nothing, by the entry fee in the WHERE of the insert; the update still runs,
# because Postgres executes a data-modifying WITH whether or not it is read.
REFUND_MISSING_DECKLISTS = """
    WITH cancelled AS (
        UPDATE registration
        SET status = 'cancelled',
            held_until = NULL
        WHERE tournament_id = %(id)s
          AND status = 'requires_decklist'
        RETURNING player_id
    )
    INSERT INTO store_credit_entry (
        company_id,
        player_id,
        amount_cents,
        reason,
        tournament_id,
        created_at
    )
    SELECT
        t.company_id,
        cancelled.player_id,
        t.entry_fee,
        %(reason)s,
        t.id,
        %(created_at)s
    FROM cancelled
    JOIN tournament t
        ON t.id = %(id)s
    WHERE t.entry_fee > 0
"""

# The free tournaments of a store that use up the monthly quota of its plan.
# A draft counts and a cancelled one does not, which is what makes cancelling
# give the slot back. The month comes from `now` of the API, the clock the
# naive created_at was written with.
COUNT_FREE_TOURNAMENTS_BY_COMPANY_IN_MONTH = """
    SELECT COUNT(*) AS total
    FROM tournament
    WHERE company_id = %(company_id)s
      AND entry_fee = 0
      AND status <> 'cancelled'
      AND date_trunc('month', created_at) = date_trunc('month', %(now)s::timestamp)
"""

# Taken by a free creation, single or batch, before it counts the quota. Two
# creations of the same store at the same instant would both count the same
# free slots and both fit; the second one waits here until the first commits,
# then counts again with the first one's tournaments in it.
LOCK_COMPANY = """
    SELECT id
    FROM company
    WHERE id = %(id)s
    FOR UPDATE
"""

# Taken inside the transaction that hands out the seats. Two runs (the job and
# a cancellation) at the same instant both count the seats, and without
# serializing them both would read the same free seat and offer it twice.
# Locking the tournament row makes the second one wait and count again, after
# the first one already wrote its offers.
LOCK_TOURNAMENT = """
    SELECT id
    FROM tournament
    WHERE id = %(id)s
    FOR UPDATE
"""

# The same question (and the same answer, which is why the two statements change
# together), asked under LOCK_TOURNAMENT by the edit that changes the card
# format. The send takes that very lock, so a list cannot be sent between this
# answer and the write that follows it.
HAS_SUBMITTED_DECKLIST = """
    SELECT EXISTS (
        SELECT 1
        FROM registration r
        JOIN decklist d
            ON d.registration_id = r.id
        WHERE r.tournament_id = %(id)s
          AND r.status <> 'cancelled'
          AND d.submitted_at IS NOT NULL
    ) AS sent
"""

# The prizes live in their own table because a prize carries either an amount
# or a description, and never both, and because the set of kinds grows. They
# are read apart from the tournament instead of joined into it: a join would
# repeat the whole tournament row once per prize, and the public listing skips
# them altogether.
_PRIZE_COLUMNS = """
    SELECT
        id,
        tournament_id,
        placement,
        kind,
        amount_cents,
        description
    FROM tournament_prize
"""

LIST_PRIZES_BY_TOURNAMENT = _PRIZE_COLUMNS + """
    WHERE tournament_id = %(tournament_id)s
    ORDER BY placement
"""

# One trip for a whole page of tournaments, so the organizer listing does not
# fire a query per row. The caller groups the rows by tournament_id.
LIST_PRIZES_BY_TOURNAMENTS = _PRIZE_COLUMNS + """
    WHERE tournament_id = ANY(%(tournament_ids)s)
    ORDER BY tournament_id, placement
"""

CREATE_TOURNAMENT_PRIZE = """
    INSERT INTO tournament_prize (
        tournament_id,
        placement,
        kind,
        amount_cents,
        description
    )
    VALUES (
        %(tournament_id)s,
        %(placement)s,
        %(kind)s,
        %(amount_cents)s,
        %(description)s
    )
    RETURNING id
"""

# An edit replaces the whole prize list, so the old rows go first. Both
# statements run on the cursor that writes the tournament, under its commit.
DELETE_TOURNAMENT_PRIZES = """
    DELETE FROM tournament_prize
    WHERE tournament_id = %(tournament_id)s
"""
