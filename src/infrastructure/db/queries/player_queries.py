"""
@module: player queries
"""

from infrastructure.db.queries.shared_fragments import (
    ACTIVE_REGISTRATION_STATUSES,
    LIVE_PLAYER_ACCOUNT,
)

PLAYER_EXISTS_BY_USER = """
    SELECT 1
    FROM player
    WHERE user_id = %(user_id)s
    LIMIT 1
"""

GET_PLAYER_BY_USER = """
    SELECT
        id,
        user_id,
        name,
        email,
        phone,
        score,
        wins,
        coins
    FROM player
    WHERE user_id = %(user_id)s
"""

# The public profile of one player, opened by id and without a token. Only
# the four columns a visitor is allowed to read: the e-mail and the phone are
# copied from the account and are nobody else's business, and `coins` is a
# balance its owner reads on their own screen. Selecting them here and
# dropping them later would be one careless mapper away from publishing them.
#
# A player whose account was deleted has no public profile: the join answers
# nothing for them, and the profile is a 404 like any other unknown id.
GET_PLAYER_BY_ID = """
    SELECT
        p.id,
        p.user_id,
        p.name,
        p.score,
        p.wins
    FROM player p
""" + LIVE_PLAYER_ACCOUNT + """
    WHERE p.id = %(id)s
"""

# The same four columns, for the one reader that has to follow money to a player whose account
# was deleted: the store owes the balance whoever the person is now. The row is anonymized, so
# what comes back is "Deleted player" and a score, nothing that says who it was. Public reads
# never use it: they go through GET_PLAYER_BY_ID and its join.
GET_PLAYER_BY_ID_ANY_STATE = """
    SELECT
        id,
        user_id,
        name,
        score,
        wins
    FROM player
    WHERE id = %(id)s
"""

UPDATE_PLAYER_NAME = """
    UPDATE player
    SET name = %(name)s
    WHERE id = %(id)s
"""

CREATE_PLAYER = """
    INSERT INTO player (
        user_id,
        name,
        email,
        phone
    )
    VALUES (
        %(user_id)s,
        %(name)s,
        %(email)s,
        %(phone)s
    )
    RETURNING id
"""

# The totals of a tournament land here, one statement per player who took
# part, inside the transaction that closes it. The sums are done by the
# database and not read-then-written in Python: two tournaments being closed
# at the same instant would otherwise overwrite each other's points.
# Points, coins and title in one statement: all three land for the same player
# in the same transaction, and splitting them would be three round trips for
# one fact.
#
# `wins` counts tournaments won, not matches: nothing in the system records a
# match result, so the only win it can honestly report is a first place.
#
# These three columns are a denormalized cache, not the record of what was
# earned. The record is one row per registration in `points_awarded`, which
# is what the ranking sums, and in `coins_awarded`, which the ranking does
# not read at all. These columns exist because the navbar and the player
# screen read a balance on every page, and the future shop has to check and
# debit coins in a single statement. Only this statement, inside the closing
# transaction, ever adds to them.
ADD_PLAYER_RESULT = """
    UPDATE player
    SET score = score + %(points)s,
        wins = wins + %(wins)s,
        coins = coins + %(coins)s
    WHERE id = %(id)s
"""

# Where the ranking comes from: the awards of every registration of every
# finished tournament, summed per player. Not `player.score`, even for the
# unfiltered ranking — a single total cannot be sliced, and keeping two
# sources would let the "all games" screen and the "Magic" screen disagree
# about who leads.
#
# The joins to tournament, company and address are what make the filters
# possible at all: a tournament knows its game, and the state is the UF of the
# address of the store that hosted it. They are inner joins because every
# tournament has a company and every company an address, so nothing is lost.
#
# `%(game)s IS NULL OR ...` is the same optional-filter shape the public
# tournament listing uses: one query serves the filtered and the unfiltered
# ranking, instead of two that have to be kept in step.
#
# Only finished tournaments count. An award can only be written by the closing
# transaction, so the filter changes no number today; it is here so that a
# tournament reopened or corrected in the future cannot leak into the ranking.
#
# Only registrations that really played, which is the same rule the public
# history of a profile applies, and it is shared with it through
# ACTIVE_REGISTRATION_STATUSES instead of written out again here. A seat given
# back was never disputed: cancelling cannot be a way of keeping the points.
# The two reads used to spell the list out separately and only the history
# had it, so a tournament a player cancelled vanished from their history and
# went on scoring in the ranking — two screens telling two stories about the
# same afternoon.
#
# The filter sits in the WHERE and not beside the SUM, so all three answers of
# this query move together: the points, the wins counted by the FILTER below,
# and the HAVING that decides who is listed at all. A player whose only closed
# tournament was cancelled therefore sums to nothing and drops out of the
# ranking entirely, which is what it already says about anybody who never
# scored.
#
# Coins are deliberately not summed here. A balance belongs to the player who
# earned it, and this query feeds a table anyone can read without a login:
# points and wins say who plays best, which is all a public ranking has to
# say. The balance is read one player at a time, by its owner, off the
# `player` row.
#
# `{cutoff}` is the one hole in it: empty for the ranking of today, and a date
# condition for the ranking as it stood at the end of a month. Both are
# this same statement, so the chart of a profile cannot rank by another rule.
_RANKING_TOTALS_UNTIL = f"""
        SELECT
            p.id AS player_id,
            p.name,
            SUM(r.points_awarded) AS score,
            COUNT(*) FILTER (WHERE r.placement = 1) AS wins
        FROM registration r

        JOIN player p
            ON p.id = r.player_id

        {LIVE_PLAYER_ACCOUNT}

        JOIN tournament t
            ON t.id = r.tournament_id

        JOIN company c
            ON c.id = t.company_id

        JOIN address a
            ON a.id = c.address_id

        WHERE t.status = 'finished'
          AND r.status IN {ACTIVE_REGISTRATION_STATUSES}
          AND (%(game)s IS NULL OR t.game = %(game)s)
          AND (%(state)s IS NULL OR a.state = %(state)s)
          {{cutoff}}
        GROUP BY p.id, p.name
        HAVING SUM(r.points_awarded) > 0
"""

_RANKING_TOTALS = _RANKING_TOTALS_UNTIL.format(cutoff="")

# The same totals cut to one year: the tournaments whose `starts_at` falls in it. The
# column is wall clock time of America/Sao_Paulo (see datetime_utils), so the year is
# read off it as it is and 23:59 of 31/12 is still that year, whatever the server zone.
# Not a public filter: the yearly Champion award reads it (grant_annual_award).
_RANKING_TOTALS_OF_YEAR = _RANKING_TOTALS_UNTIL.format(
    cutoff="AND EXTRACT(YEAR FROM t.starts_at) = %(year)s"
)

# The public ranking. Only players who scored: someone on zero has not placed
# in anything yet, and padding the table with them would bury the ranking.
# With a filter on, "zero" means zero in that game or in that state, which is
# why the HAVING sits inside the totals and not outside them.
#
# ROW_NUMBER, not RANK: two players on the same score get different positions
# rather than a shared one, so the list never shows "3rd" twice and then
# jumps to 5th. Wins break the tie first, and the id last, so the order is
# stable between two reads.
LIST_RANKING = """
    SELECT
        ROW_NUMBER() OVER (
            ORDER BY totals.score DESC, totals.wins DESC, totals.player_id ASC
        ) AS position,
        totals.player_id,
        totals.name,
        totals.score,
        totals.wins
    FROM (
""" + _RANKING_TOTALS + """
    ) totals
    ORDER BY position
    LIMIT %(limit)s
"""

# The overall ranking of one year, from the top: `year` and `limit` are the parameters
# (`game` and `state` are sent as NULL, the overall slice), and the order is the one of
# the listing above, ties included.
LIST_RANKING_OF_YEAR = """
    SELECT
        ROW_NUMBER() OVER (
            ORDER BY totals.score DESC, totals.wins DESC, totals.player_id ASC
        ) AS position,
        totals.player_id,
        totals.name,
        totals.score,
        totals.wins
    FROM (
""" + _RANKING_TOTALS_OF_YEAR + """
    ) totals
    ORDER BY position
    LIMIT %(limit)s
"""

# One player per row, with the place they hold in the overall ranking. The
# window runs over the same totals as the listing, so a position read here is
# the position the table shows.
#
# Public, and the only fragment of the ranking that is: three reads outside
# this module print a position next to a name — the position of one player,
# the search box, and the list the organizer reads of who signed up for their
# tournament. Each of them joins this, instead of counting places of its own,
# so there is exactly one answer to "what place is this player in".
_RANKED_PLAYERS_UNTIL = """
        SELECT
            totals.player_id,
            totals.score,
            ROW_NUMBER() OVER (
                ORDER BY totals.score DESC, totals.wins DESC, totals.player_id ASC
            ) AS position
        FROM (
""" + _RANKING_TOTALS_UNTIL + """
        ) totals
"""

RANKED_PLAYERS = _RANKED_PLAYERS_UNTIL.format(cutoff="")

# The position of one player, counted over the same ordering and the same
# source as the listing above, so the number a player reads about themselves
# matches the table. Answers nothing when the player has not scored.
GET_PLAYER_POSITION = """
    SELECT position
    FROM (
""" + RANKED_PLAYERS + """
    ) ranked
    WHERE ranked.player_id = %(player_id)s
"""

# Where a player stood at the end of every month, from the first month they
# scored in up to the current one: the chart of the profile.
#
# Every month is a row, the ones without a tournament too, because the
# position can fall in a month the player did not play — the others scored.
# generate_series makes the months and the LATERAL ranks each of them through
# RANKED_PLAYERS itself, cut at the first instant of the next month. One
# statement per slice, never one per month.
#
# The month of a tournament is the month of `starts_at`, which is the date the
# points curve of the profile is ordered and drawn by. `<` on the first
# instant of the next month keeps the whole last day inside its month.
#
# The months start at the first tournament the player ever signed up for,
# which is only a lower bound: the months before they scored are dropped by
# the WHERE, because the ranking lists nobody on zero. `total` is their score
# in that ranking, and `points` what it grew by since the month before.
LIST_MONTHLY_RANKING = """
    SELECT
        to_char(months.month, 'YYYY-MM') AS month,
        ranked.score - COALESCE(
            LAG(ranked.score) OVER (ORDER BY months.month), 0
        ) AS points,
        ranked.score AS total,
        ranked.position
    FROM generate_series(
        (
            SELECT date_trunc('month', MIN(t.starts_at))
            FROM registration r
            JOIN tournament t
                ON t.id = r.tournament_id
            WHERE r.player_id = %(player_id)s
        ),
        date_trunc('month', LOCALTIMESTAMP),
        INTERVAL '1 month'
    ) AS months(month)

    CROSS JOIN LATERAL (
""" + _RANKED_PLAYERS_UNTIL.format(
    cutoff="AND t.starts_at < months.month + INTERVAL '1 month'"
) + """
    ) ranked

    WHERE ranked.player_id = %(player_id)s
    ORDER BY months.month
"""

# The search behind the magnifier in the navbar: enough to draw a result row
# and to click through to the profile, and nothing else. No e-mail, no phone
# and no balance — the same three columns every public answer leaves behind.
#
# ILIKE, not unaccent: the extension is available on the server but has never
# been created in this database, and creating one for a search box is a
# migration this does not need. "Daniel" finds Daniel whatever the case;
# "Zieppé" typed without the accent does not, which is the price.
#
# The pattern is built and escaped by the repository, so a name typed with %
# or _ is searched for literally instead of turning into a wildcard. Postgres
# already reads a backslash as the escape character of LIKE, so there is no
# ESCAPE clause to spell out here.
#
# A LEFT JOIN, because a player who never scored still has a profile and still
# has to be findable: they come back with a null position, which is the same
# thing /players/me says about somebody on zero. An inner join would quietly
# hide every newcomer from the only box that can find them.
#
# Ordered by the cached score and then by name: the obvious answer first, and
# a stable order for everybody on zero. The id breaks the last tie so two
# reads of the same query never swap two rows.
SEARCH_PLAYERS_BY_NAME = """
    SELECT
        p.id AS player_id,
        p.name,
        p.score,
        ranked.position
    FROM player p
""" + LIVE_PLAYER_ACCOUNT + """
    LEFT JOIN (
""" + RANKED_PLAYERS + """
    ) ranked
        ON ranked.player_id = p.id

    WHERE p.name ILIKE %(pattern)s
    ORDER BY p.score DESC, p.name ASC, p.id ASC
    LIMIT %(limit)s
"""

# A deleted account keeps its player row, because the registrations, the points
# and the awards hang off its id, but nothing that says who it was: the name
# becomes a label and the contact data goes. Runs on the cursor of the account
# delete, so there is no instant with a deleted user and a named player.
ANONYMIZE_PLAYER_OF_USER = """
    UPDATE player
    SET name = 'Deleted player',
        email = NULL,
        phone = NULL
    WHERE user_id = %(user_id)s
"""
