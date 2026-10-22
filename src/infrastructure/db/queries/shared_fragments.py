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
