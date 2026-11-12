"""
@module: registration queries
"""

from infrastructure.db.queries.player_queries import RANKED_PLAYERS
from infrastructure.db.queries.shared_fragments import (
    ACTIVE_REGISTRATION_STATUSES,
    LIVE_PLAYER_ACCOUNT,
    occupies_seat,
)

# Every read joins the player, so the domain registration always carries the
# person behind it: the organizer list shows the contact data and the waitlist
# notice needs the account to write to.
#
# The column list and the source are separate constants because the list a
# player reads of their own registrations slots the tournament summary into
# both, and still shares one copy of everything else.
_REGISTRATION_COLUMNS = """
    SELECT
        r.id,
        r.tournament_id,
        r.status,
        r.placement,
        r.points_awarded,
        r.coins_awarded,
        r.registered_at,
        r.held_until,
        r.waitlist_notified_at,
        r.waitlist_email_id,
        r.waitlist_rules_accepted_at,
        r.payment_reference,
        r.payment_id,
        r.refund_status,
        r.refund_reason,
        r.last_payment_status,
        r.last_payment_id,
        r.last_payment_at,
        r.last_payment_expires_at,
        -- Place in the queue, as the ordering that offers the seats reads it:
        -- registered_at, then id. Only a waitlisted row has one.
        CASE WHEN r.status = 'waitlisted' THEN (
            SELECT COUNT(*) + 1
            FROM registration ahead
            WHERE ahead.tournament_id = r.tournament_id
              AND ahead.status = 'waitlisted'
              AND (ahead.registered_at, ahead.id) < (r.registered_at, r.id)
        ) END AS waitlist_position,

        p.id AS player_id,
        p.user_id AS player_user_id,
        p.name AS player_name,
        p.email AS player_email,
        p.phone AS player_phone,
        p.score AS player_score,
        p.wins AS player_wins,
        p.coins AS player_coins"""

_REGISTRATION_SOURCE = """

    FROM registration r

    JOIN player p
        ON p.id = r.player_id
"""

REGISTRATION_WITH_PLAYER = _REGISTRATION_COLUMNS + _REGISTRATION_SOURCE

CREATE_REGISTRATION = """
    INSERT INTO registration (
        player_id,
        tournament_id,
        status,
        registered_at,
        held_until,
        waitlist_rules_accepted_at
    )
    VALUES (
        %(player_id)s,
        %(tournament_id)s,
        %(status)s,
        %(registered_at)s,
        %(held_until)s,
        %(waitlist_rules_accepted_at)s
    )
    RETURNING id
"""

GET_REGISTRATION_BY_ID = REGISTRATION_WITH_PLAYER + """
    WHERE r.id = %(id)s
"""

# Taken by a payment after the tournament row is locked, so two payments of
# the same seat line up and the second one reads what the first one wrote.
# `OF r` keeps the lock off the player row, which nothing here writes.
LOCK_REGISTRATION = REGISTRATION_WITH_PLAYER + """
    WHERE r.id = %(id)s
    FOR UPDATE OF r
"""

GET_REGISTRATION_BY_PLAYER_AND_TOURNAMENT = REGISTRATION_WITH_PLAYER + """
    WHERE r.player_id = %(player_id)s
      AND r.tournament_id = %(tournament_id)s
"""

# The place the player holds in the public ranking, printed next to their name
# in the list the organizer reads of who signed up ("#41 geral"). It is the
# ranking's own fragment and not a count written again here, so the number on
# this screen is the number the public table and the player's profile show.
_PLAYER_POSITION_COLUMN = """,

        ranked.position AS player_position"""

# A LEFT JOIN, and the whole point of this read being one statement.
#
# Left, because a tournament is a list of who signed up and not a list of who
# has points: most of a field has never placed in anything, and an inner join
# would quietly drop every newcomer from the organizer's own screen. They come
# back with a null position, which is what the ranking honestly says about
# somebody on zero and what the column prints as "sem ranking".
#
# One join and not one read per row: the position of each player used to be
# available only one player at a time, and a tournament of 32 players would
# have been 32 extra queries to draw a single table.
_PLAYER_POSITION_SOURCE = """
    LEFT JOIN (
""" + RANKED_PLAYERS + """
    ) ranked
        ON ranked.player_id = p.id
"""

# When the list of each registration was sent, for the "Ver decklist" button
# of the organizer: a LEFT JOIN, since most registrations have none, and only
# the date, since the cards are read one registration at a time. A cancelled
# registration shows none, the same way it does not lock the card format: the
# player gave the seat up, and the list is not the organizer's to read.
_DECKLIST_SENT_COLUMN = """,

        sent.submitted_at AS decklist_submitted_at"""

_DECKLIST_SENT_SOURCE = """
    LEFT JOIN decklist sent
        ON sent.registration_id = r.id
            AND r.status <> 'cancelled'
"""

# Oldest first, because the queue is read in the order people joined it.
#
# `game` and `state` are the two optional filters of the ranking, riding in
# from the fragment above. They travel as NULL, which is the unfiltered table:
# the position beside a name on this screen is the overall one, the same the
# ranking shows with no filter on.
LIST_REGISTRATIONS_BY_TOURNAMENT = (
    _REGISTRATION_COLUMNS
    + _PLAYER_POSITION_COLUMN
    + _DECKLIST_SENT_COLUMN
    + _REGISTRATION_SOURCE
    + _PLAYER_POSITION_SOURCE
    + _DECKLIST_SENT_SOURCE
    + """
    WHERE r.tournament_id = %(tournament_id)s
      AND (%(status)s IS NULL OR r.status = %(status)s)
    ORDER BY r.registered_at, r.id
"""
)

# The final standings of a tournament, read by every player who sat in it. Only
# what a table of results prints: the place, the public name and the points,
# the same name the ranking shows. Nothing of the account (e-mail, phone) and
# no coins. A registration with no placement did not place; it is not a line.
# Only the active statuses count, the rule of the ranking and of the public
# history, so the three tell the same afternoon. The places are not renumbered:
# a seat cancelled after the closing leaves a gap (1st, 3rd), because a new
# number would be a placement the closing never stored nor paid.
LIST_STANDINGS_BY_TOURNAMENT = f"""
    SELECT
        r.placement,
        p.id AS player_id,
        p.name,
        r.points_awarded

    FROM registration r

    JOIN player p
        ON p.id = r.player_id

    WHERE r.tournament_id = %(tournament_id)s
      AND r.placement IS NOT NULL
      AND r.status IN {ACTIVE_REGISTRATION_STATUSES}
    ORDER BY r.placement, r.id
"""

# What the "my registrations" screen prints about each tournament. It rides
# along with the registration instead of costing one request per row, and it
# stays a summary: a player scanning the list wants the name, when it starts
# and which store it is in, not the whole tournament.
#
# The stored status and the sign-up deadline are not printed: they are the
# two columns Tournament.effective_status needs, so the row can say the
# tournament is being played instead of repeating the `open` in the column.
_TOURNAMENT_SUMMARY_COLUMNS = """,

        t.name AS tournament_name,
        t.game AS tournament_game,
        t.card_format AS tournament_card_format,
        t.category AS tournament_category,
        t.entry_fee AS tournament_entry_fee,
        t.requires_decklist AS tournament_requires_decklist,
        t.starts_at AS tournament_starts_at,
        t.ends_at AS tournament_ends_at,
        t.registration_closes_at AS tournament_registration_closes_at,
        t.status AS tournament_status,

        c.name AS store_name,
        a.city AS store_city,
        a.state AS store_state"""

_TOURNAMENT_SUMMARY_SOURCE = """
    JOIN tournament t
        ON t.id = r.tournament_id

    JOIN company c
        ON c.id = t.company_id

    JOIN address a
        ON a.id = c.address_id
"""

# Where the player left the decklist of each registration, so the card can
# offer to pick it up again. A LEFT JOIN, because most registrations have no
# list, and a count added up here instead of shipping every card of every list
# to answer one number. The count runs over the copies (`qty`) of all sections.
_DECKLIST_SUMMARY_COLUMNS = """,

        d.id AS decklist_id,
        d.updated_at AS decklist_updated_at,
        d.submitted_at AS decklist_submitted_at,
        (
            SELECT COALESCE(SUM((card ->> 'qty')::int), 0)
            FROM jsonb_array_elements(d.cards) AS card
        ) AS decklist_card_count"""

_DECKLIST_SUMMARY_SOURCE = """
    LEFT JOIN decklist d
        ON d.registration_id = r.id
"""

# Latest first, which is the reverse of the organizer list: a player opens the
# screen to find what they just signed up for. Cancelled registrations stay in
# it, because this is the history of the player and not a list of live seats.
LIST_REGISTRATIONS_BY_PLAYER = (
    _REGISTRATION_COLUMNS
    + _TOURNAMENT_SUMMARY_COLUMNS
    + _DECKLIST_SUMMARY_COLUMNS
    + _REGISTRATION_SOURCE
    + _TOURNAMENT_SUMMARY_SOURCE
    + _DECKLIST_SUMMARY_SOURCE
    + """
    WHERE r.player_id = %(player_id)s
    ORDER BY r.registered_at DESC, r.id DESC
"""
)

# What "this player played that tournament" means, in one place.
#
# Only finished tournaments, which is also what the ranking counts: a
# tournament still to be played is not a result, and a history is a record of
# what somebody did. Only registrations that really played, mirroring
# Registration.is_active: a cancelled one gave the seat back, and a waitlisted
# or holding one never sat down.
#
# It is a constant and not three lines copied into each statement for the same
# reason ACTIVE_REGISTRATION_STATUSES is one: the public profile reads these
# registrations twice — once for the rows it prints and once for the counters
# and the points curve it draws — and two spellings of the same rule would let
# the header say "4 tournaments" over a list of three.
_PLAYED_BY_PLAYER_FILTER = f"""
    WHERE r.player_id = %(player_id)s
      AND t.status = 'finished'
      AND r.status IN {ACTIVE_REGISTRATION_STATUSES}
"""

# The public history of a player: the same read as above, narrowed to what a
# visitor is allowed to see. It is built from the same two fragments on
# purpose — a second hand-written SQL would be free to drift from the private
# list, and then the player and the visitor would be told different things
# about the same afternoon.
#
# Ordered by the date of the tournament and not by when the player signed up,
# because a history reads as "what I played, latest first". The id breaks the
# tie so two tournaments on the same day keep a stable order between reads.
LIST_PLAYED_REGISTRATIONS_BY_PLAYER = (
    _REGISTRATION_COLUMNS
    + _TOURNAMENT_SUMMARY_COLUMNS
    + _REGISTRATION_SOURCE
    + _TOURNAMENT_SUMMARY_SOURCE
    + _PLAYED_BY_PLAYER_FILTER
    + """
    ORDER BY t.starts_at DESC, t.id DESC
    LIMIT %(limit)s
"""
)

# The three facts the header and the chart of a profile are made of: when each
# tournament was played, what it paid and where the player finished. Same
# filter as the history above, so the counters can never describe a different
# set of tournaments than the list does.
#
# Three columns and no cap, where the history has a summary of every
# tournament and a LIMIT. The cap exists so a visitor is not handed years of
# rows, but a running total that started halfway through a career would be
# wrong rather than short, and "tournaments played" would stop at fifty. Three
# narrow columns are cheap enough to read whole.
#
# Oldest first, because a points curve is read left to right and the total is
# accumulated in that order. The id breaks the tie, as in the history.
#
# The company and the address are not joined: nothing here is about the store.
# The podium and the running total are counted in Python and not by the
# database, so the two travel with the rule that defines them — a podium is
# the top three of a tournament, which is product knowledge and not SQL.
LIST_PLAYED_RESULTS_BY_PLAYER = (
    """
    SELECT
        t.starts_at,
        r.placement,
        r.points_awarded

    FROM registration r

    JOIN tournament t
        ON t.id = r.tournament_id
"""
    + _PLAYED_BY_PLAYER_FILTER
    + """
    ORDER BY t.starts_at ASC, t.id ASC
"""
)

# The rows a batch check-in names, read before anything is written so the
# service can refuse the whole call over a registration that cannot be checked
# in. The tournament is in the WHERE, not only the ids: a request may not reach
# into another organizer's tournament by guessing registration ids.
#
# Same order as the organizer listing — oldest sign-up first — because these
# rows end up in the answer and in the refusal, and the screen reads them in
# the order it already shows.
LIST_REGISTRATIONS_BY_IDS = REGISTRATION_WITH_PLAYER + """
    WHERE r.tournament_id = %(tournament_id)s
      AND r.id = ANY(%(ids)s)
    ORDER BY r.registered_at, r.id
"""

# The batch check-in itself: one statement for the whole selection, so the
# organizer ticking twelve names gets twelve rows or none.
#
# `status = 'confirmed'` is the guard, and it is what makes the write safe
# rather than merely short. The service already refused the call if any named
# registration was not confirmed, but a player can cancel in between: then the
# row is skipped here, the row count comes back lower than the selection, and
# the repository gives up on the transaction instead of reporting a check-in
# that did not happen.
CHECK_IN_REGISTRATIONS = """
    UPDATE registration
    SET status = 'checked_in'
    WHERE tournament_id = %(tournament_id)s
      AND id = ANY(%(ids)s)
      AND status = 'confirmed'
"""

# Mirrors Registration.occupies_seat: whoever is confirmed or checked in holds
# a seat, and so does a hold or a payment that has not run out yet, and a
# decklist that is not due yet. An expired deadline holds nothing, which is why
# this cannot be a plain status filter. The tournament is joined for its start,
# which is what the decklist is due against.
COUNT_OCCUPIED_SEATS = f"""
    SELECT COUNT(*) AS total
    FROM registration r
    JOIN tournament t
        ON t.id = r.tournament_id
    WHERE r.tournament_id = %(tournament_id)s
      AND {occupies_seat("%(now)s")}
"""

# The checkouts whose deadline passed and that nobody resolved yet. They keep the
# seat until the job asks the gateway, so a sign-up counts them as taken.
COUNT_OVERDUE_CHECKOUTS = """
    SELECT COUNT(*) AS total
    FROM registration
    WHERE tournament_id = %(tournament_id)s
      AND status IN ('held', 'awaiting_payment')
      AND held_until <= %(now)s
      AND payment_reference IS NOT NULL
"""

# The seats the others of a tournament take, which is what a payment about to
# confirm one more has to fit beside: what the sign-up counts as taken, plus
# the checkouts past their deadline that the job has not resolved yet.
COUNT_SEATS_TAKEN_BY_OTHERS = f"""
    SELECT COUNT(*) AS total
    FROM registration r
    JOIN tournament t
        ON t.id = r.tournament_id
    WHERE r.tournament_id = %(tournament_id)s
      AND r.id <> %(registration_id)s
      AND (
        {occupies_seat("%(now)s")}
        OR (
          r.status IN ('held', 'awaiting_payment')
          AND r.held_until <= %(now)s
          AND r.payment_reference IS NOT NULL
        )
      )
"""

COUNT_WAITLISTED_REGISTRATIONS = """
    SELECT COUNT(*) AS total
    FROM registration
    WHERE tournament_id = %(tournament_id)s
      AND status = 'waitlisted'
"""

UPDATE_REGISTRATION_STATUS = """
    UPDATE registration
    SET
        status = %(status)s,
        held_until = %(held_until)s
    WHERE id = %(id)s
"""

# Signing up again reuses the cancelled row, because the unique constraint on
# (player_id, tournament_id) leaves no room for a second one. The queue order
# starts over and the old waitlist notice is dropped, so the anti-spam window
# of a past attempt cannot silence this one. The deadline is the new one, NULL
# unless the player signs up into paying for the seat.
REACTIVATE_REGISTRATION = """
    UPDATE registration
    SET
        status = %(status)s,
        registered_at = %(registered_at)s,
        held_until = %(held_until)s,
        waitlist_rules_accepted_at = %(waitlist_rules_accepted_at)s,
        waitlist_notified_at = NULL,
        waitlist_email_id = NULL,
        payment_reference = NULL,
        payment_id = NULL,
        refund_status = NULL,
        refund_reason = NULL,
        last_payment_status = NULL,
        last_payment_id = NULL,
        last_payment_at = NULL,
        last_payment_expires_at = NULL
    WHERE id = %(id)s
"""

# What the daily reconciliation looks at, in a paid tournament, in five lists, newest first: (a)
# a cancelled registration that never applied a payment and was not refunded, (b) a refund that
# failed, (c) a registration holding a seat that was not refunded, (d) a registration that
# applied a payment and may have been paid a second time, and (e) a seat given back whose
# payment was never refunded. A refunded one (a cancelled tournament) is an expected state and
# is not listed in the first three. The limit of each list is applied by the repository, which
# keeps the ids it left out: a registration of two lists is counted once.
_PAYMENT_CHECK_HEAD = """
    SELECT
        r.id AS registration_id,
        r.tournament_id,
        t.company_id,
        r.status,
        r.payment_reference,
        r.payment_id,
        r.refund_status
    FROM registration r
    JOIN tournament t
        ON t.id = r.tournament_id
    WHERE t.entry_fee > 0
      AND r.registered_at >= %(since)s
"""
_PAYMENT_CHECK_TAIL = """
    ORDER BY r.registered_at DESC, r.id DESC
"""

LIST_CANCELLED_PAYMENT_CHECKS = _PAYMENT_CHECK_HEAD + """
      AND r.status = 'cancelled'
      AND r.payment_id IS NULL
      AND r.refund_status IS NULL
      AND r.payment_reference IS NOT NULL
""" + _PAYMENT_CHECK_TAIL

LIST_FAILED_REFUND_CHECKS = _PAYMENT_CHECK_HEAD + """
      AND r.refund_status = 'failed'
""" + _PAYMENT_CHECK_TAIL

LIST_SEAT_PAYMENT_CHECKS = _PAYMENT_CHECK_HEAD + """
      AND r.status IN ('confirmed', 'checked_in', 'requires_decklist')
      AND r.refund_status IS NULL
""" + _PAYMENT_CHECK_TAIL

# A payment is applied to a seat that is held, or to one given back, refunded or not: no other
# approved payment of a cancelled seat pays anything. A row that only stores a refunded stray
# (awaiting payment) is left out: another approved payment of its reference may be the one
# that pays the seat and the webhook is still on its way.
LIST_DUPLICATE_PAYMENT_CHECKS = _PAYMENT_CHECK_HEAD + """
      AND r.payment_id IS NOT NULL
      AND r.payment_reference IS NOT NULL
      AND r.status IN ('confirmed', 'checked_in', 'requires_decklist', 'cancelled')
""" + _PAYMENT_CHECK_TAIL

# A seat given back whose refund never happened: the process stopped between the cancellation
# and the call to the gateway, or a payment landed while it was being cancelled. A seat the start
# took back for a missing decklist is left out: it keeps its payment and no refund mark, but the
# entry fee already came back as store credit (REFUND_MISSING_DECKLISTS), never as money too.
# One rule for the list and for the refund that reads the row again: a seat of this player in
# this tournament that the start refunded as credit.
_DECKLIST_CREDIT = """
        SELECT 1
        FROM store_credit_entry c
        WHERE c.tournament_id = {tournament_id}
          AND c.player_id = {player_id}
          AND c.reason = 'decklist_refund'
"""

LIST_GIVEN_BACK_PAYMENT_CHECKS = _PAYMENT_CHECK_HEAD + """
      AND r.status = 'cancelled'
      AND r.payment_id IS NOT NULL
      AND r.refund_status IS NULL
      AND NOT EXISTS (""" + _DECKLIST_CREDIT.format(
    tournament_id="r.tournament_id", player_id="r.player_id"
) + """      )
""" + _PAYMENT_CHECK_TAIL

HAS_DECKLIST_CREDIT = "SELECT EXISTS (" + _DECKLIST_CREDIT.format(
    tournament_id="%(tournament_id)s", player_id="%(player_id)s"
) + ") AS found"

# How the webhook finds the registration an approved payment is for.
GET_REGISTRATION_BY_PAYMENT_REFERENCE = REGISTRATION_WITH_PLAYER + """
    WHERE r.payment_reference = %(payment_reference)s
"""

# Written by each checkout: a new reference per preference.
SET_REGISTRATION_PAYMENT_REFERENCE = """
    UPDATE registration
    SET payment_reference = %(payment_reference)s
    WHERE id = %(id)s
"""

# The seat and the payment that paid it land in one statement, so a resent
# notification always finds the payment id next to the paid status.
CONFIRM_REGISTRATION_PAYMENT = """
    UPDATE registration
    SET
        status = %(status)s,
        held_until = NULL,
        payment_id = %(payment_id)s,
        refund_status = NULL,
        refund_reason = NULL
    WHERE id = %(id)s
"""

# What the webhook reported about a payment of the registration. A payment created before the
# one stored does not overwrite it (a webhook of an older checkout arriving late); the same
# payment always does, since the webhook reads its current state from the gateway.
SET_REGISTRATION_PAYMENT_STATE = """
    UPDATE registration
    SET
        last_payment_status = %(status)s,
        last_payment_id = %(payment_id)s,
        last_payment_at = %(created_at)s,
        last_payment_expires_at = %(expires_at)s
    WHERE id = %(id)s
      AND (
        last_payment_id IS NULL
        OR last_payment_id = %(payment_id)s
        OR last_payment_at IS NULL
        OR last_payment_at <= %(created_at)s
      )
"""

# The guard keeps a row that already holds another payment pointing at it: a
# second payment of the same seat is refunded without hiding the first one
# from the refunds of a cancellation.
SET_REGISTRATION_REFUND = """
    UPDATE registration
    SET
        payment_id = %(payment_id)s,
        refund_status = %(refund_status)s,
        refund_reason = %(refund_reason)s
    WHERE id = %(id)s
      AND (payment_id IS NULL OR payment_id = %(payment_id)s)
      AND refund_status IS DISTINCT FROM 'refunded'
"""

# What cancelling a tournament still owes back: paid and not refunded yet, whatever the
# status. A seat given back or taken away is refunded on the spot now; the ones that
# were cancelled before that, and never refunded, are paid back here.
LIST_REFUNDABLE_REGISTRATIONS_BY_TOURNAMENT = REGISTRATION_WITH_PLAYER + """
    WHERE r.tournament_id = %(tournament_id)s
      AND r.payment_id IS NOT NULL
      AND r.refund_status IS NULL
    ORDER BY r.registered_at, r.id
"""

# Written when the organizer closes the tournament, inside the transaction
# that pays the ranking points and the coins. The tournament and the status
# are in the WHERE so the statement cannot place a registration of another
# tournament, or one that stopped being active between the validation and the
# write: the repository reads the row count and gives up on the whole
# transaction.
#
# The placement and the two amounts travel together because they are one
# fact: what this registration earned. The amounts are written even when they
# are zero and even for a player who did not place, so that a registration of
# a finished tournament always states what it paid, instead of leaving "paid
# nothing" and "never closed" sharing the same value.
SET_REGISTRATION_AWARD = f"""
    UPDATE registration
    SET placement = %(placement)s,
        points_awarded = %(points)s,
        coins_awarded = %(coins)s
    WHERE id = %(id)s
      AND tournament_id = %(tournament_id)s
      AND status IN {ACTIVE_REGISTRATION_STATUSES}
"""

SET_WAITLIST_EMAIL_ID = """
    UPDATE registration
    SET waitlist_email_id = %(waitlist_email_id)s
    WHERE id = %(id)s
"""

# The offers whose time ran out: the player lost the turn and leaves the queue.
# The ones named in `keep` have a payment created inside the deadline still alive
# at the gateway, and wait for it to be resolved. One with a checkout open (a
# `payment_reference`) waits `grace` more, for the gateway to index a payment made
# at the last second; one without it ends at `held_until`. `held_until` is kept on
# the cancelled row: it is what tells a late payment that the deadline cost the seat
# (Registration.lost_to_deadline). Run under LOCK_TOURNAMENT, together with the
# count of the free seats.
EXPIRE_OFFERS = """
    UPDATE registration
    SET status = 'cancelled'
    WHERE tournament_id = %(tournament_id)s
      AND status = 'held'
      AND held_until <= %(now)s
      AND (payment_reference IS NULL OR held_until + %(grace)s < %(now)s)
      AND NOT (id = ANY(%(keep)s::bigint[]))
    RETURNING id
"""

# The next in line takes the seats that are free, oldest sign-up first. One
# statement, so the order of the queue and the number of seats are decided
# together; run under LOCK_TOURNAMENT, which is what keeps two runs from
# offering the same seat.
OFFER_SEATS_TO_WAITLIST = """
    UPDATE registration
    SET status = 'held',
        held_until = %(held_until)s,
        waitlist_notified_at = %(now)s
    WHERE id IN (
        SELECT r.id
        FROM registration r

        JOIN player p
            ON p.id = r.player_id
""" + LIVE_PLAYER_ACCOUNT + """
        WHERE r.tournament_id = %(tournament_id)s
          AND r.status = 'waitlisted'
        ORDER BY r.registered_at, r.id
        LIMIT %(seats)s
    )
    RETURNING id
"""

# The payment due that nobody paid: past its deadline, with no live payment at the
# gateway (`keep` lists the ones a payment holds) or with no checkout ever opened, the
# registration leaves for good instead of being asked about again. A row without a
# reference is the player who never clicked "Pagar": nothing to ask, nothing to wait
# for. The same `grace` for a checkout and the same kept `held_until` as EXPIRE_OFFERS.
# Run under LOCK_TOURNAMENT, like EXPIRE_OFFERS.
EXPIRE_ABANDONED_CHECKOUTS = """
    UPDATE registration
    SET status = 'cancelled'
    WHERE tournament_id = %(tournament_id)s
      AND status = 'awaiting_payment'
      AND held_until <= %(now)s
      AND (payment_reference IS NULL OR held_until + %(grace)s < %(now)s)
      AND NOT (id = ANY(%(keep)s::bigint[]))
"""

# What the job walks through: the tournaments with somebody queued or holding an
# offer, or with a payment due past its deadline that the job has to resolve (with or
# without a checkout; one with a checkout is only listed once `grace` has passed, since
# until then the job leaves it alone). Only open ones: a started or cancelled tournament
# offers nothing.
LIST_TOURNAMENTS_WITH_WAITLIST = """
    SELECT t.id
    FROM tournament t
    WHERE t.status = 'open'
      AND EXISTS (
          SELECT 1
          FROM registration r
          WHERE r.tournament_id = t.id
            AND (
              r.status IN ('waitlisted', 'held')
              OR (
                r.status = 'awaiting_payment'
                AND r.held_until <= %(now)s
                AND (r.payment_reference IS NULL OR r.held_until + %(grace)s < %(now)s)
              )
            )
      )
    ORDER BY t.id
"""

# Held by the session of the job, so a second run finds it taken.
TRY_WAITLIST_LOCK = "SELECT pg_try_advisory_lock(%(key)s) AS locked"

RELEASE_WAITLIST_LOCK = "SELECT pg_advisory_unlock(%(key)s) AS released"

# The checkouts whose deadline passed and that nobody resolved: before they are
# let go, the gateway is asked whether a payment created inside the deadline is
# still alive for each of them. Only `held` and `awaiting_payment` have a deadline.
# No grace here on purpose: the ones still inside it are listed too, so the job keeps
# them without asking, and they keep counting as taken (see COUNT_OVERDUE_CHECKOUTS).
LIST_OVERDUE_CHECKOUTS = REGISTRATION_WITH_PLAYER + """
    WHERE r.tournament_id = %(tournament_id)s
      AND r.status IN ('held', 'awaiting_payment')
      AND r.held_until <= %(now)s
      AND r.payment_reference IS NOT NULL
    ORDER BY r.registered_at, r.id
"""

# Of those the gateway is holding, the ones still unresolved: each is a seat that
# no longer counts as occupied (its deadline passed) and still is not free.
COUNT_OVERDUE_AMONG = """
    SELECT COUNT(*) AS total
    FROM registration
    WHERE id = ANY(%(ids)s::bigint[])
      AND status IN ('held', 'awaiting_payment')
      AND held_until <= %(now)s
"""
