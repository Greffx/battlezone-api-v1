"""
@module: shared query fragments

Rules that more than one family of statements has to apply, written once in
SQL and imported by whoever needs them.

They live in a module of their own because of the direction the imports run.
The ranking in `player_queries` is built out of registrations and needs the
rule below; the organizer list in `registration_queries` needs the ranking
fragment to carry a position on each row. With the rule kept inside
`registration_queries`, as it was, those two modules would have to import
each other and nothing would load at all.
"""

from application.domain.models.registration import DECKLIST_LEAD

# Who really played, in SQL: confirmed, or already checked in at the store.
# It is Registration.is_active written for the database, and it is a constant
# rather than a literal in each statement because more than one query needs
# it — the ranking, over in player_queries, needs the very same list.
#
# Spelling the list out once per query is exactly how the two sides came
# apart: the public history of a profile had it and the ranking did not, so a
# tournament a player cancelled disappeared from their history and went on
# paying points in the table. One name, one rule, one place to change it.
ACTIVE_REGISTRATION_STATUSES = "('confirmed', 'checked_in')"

# Only players whose account is still alive, for the statements anyone can read
# without a login: the ranking, the search box and the public profile. A deleted
# account is anonymized, but its player row keeps the score, so without this
# join it would go on placing in the table under the name "Deleted player".
# Every statement that uses it has to call the player table `p`.
LIVE_PLAYER_ACCOUNT = """
        JOIN users live_account
            ON live_account.id = p.user_id
           AND live_account.deleted_at IS NULL
"""

_DECKLIST_LEAD_MINUTES = int(DECKLIST_LEAD.total_seconds() // 60)


def occupies_seat(now: str) -> str:
    """Who takes a seat, in SQL: Registration.occupies_seat for the database.

    Every count of seats reads this one condition — the listing of a
    tournament and the count a sign-up or an offer makes before writing. It
    counts the holds and payments still inside their deadline; a checkout
    past its deadline that nobody resolved yet (a reference to ask the gateway
    about) is added by COUNT_OVERDUE_CHECKOUTS and COUNT_SEATS_TAKEN_BY_OTHERS,
    so the listing of a tournament can show a seat free that the sign-up then
    sends to the queue until the job decides. The deadlines are read at query
    time, which is the whole expiry: nothing rewrites a row when its time runs
    out.

    Args:
        now (str): SQL for the reference time, a placeholder or LOCALTIMESTAMP
    Returns:
        str: condition over `registration r` with its `tournament t` joined
    """
    return f"""(
            r.status IN {ACTIVE_REGISTRATION_STATUSES}
            OR (r.status IN ('held', 'awaiting_payment') AND r.held_until > {now})
            OR (
              r.status = 'requires_decklist'
              AND t.starts_at - INTERVAL '{_DECKLIST_LEAD_MINUTES} minutes' > {now}
            )
          )"""


# The name to put on an action, in SQL: the organizer profile first, then the
# player profile, and only then the account.
#
# The account and the profiles keep separate names in this schema. `player`
# and `organizer` each carry a `name` column of their own, copied from `users`
# when the profile is created instead of read from there, and the two drift
# apart the moment somebody edits one of them. The interface shows the profile
# name everywhere: the navbar writes "Organizador · Matheus" out of
# `organizer.name` while the account behind it is still called "teste". A log
# that answers "quem fez isso" with the account name names somebody the reader
# has never seen, which is the one thing a log of changes cannot do.
#
# The organizer profile comes first because every screen that reads these
# names is a screen behind the counter, where the person is acting as the
# organizer and is named as the organizer in the same layout.
#
# The account is the last resort and not an alternative: not every user has a
# profile, and the column must not come back empty.
#
# Both joins hang off the account, so a statement using them has to have
# `users` joined under the alias `u` — which is the alias every statement that
# needs a name already uses.
ACTOR_PROFILE_JOINS = """
    LEFT JOIN organizer actor_organizer ON actor_organizer.user_id = u.id
    LEFT JOIN player actor_player ON actor_player.user_id = u.id
"""

ACTOR_DISPLAY_NAME = "COALESCE(actor_organizer.name, actor_player.name, u.name)"
