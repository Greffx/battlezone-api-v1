"""
@module: audit queries
"""

from infrastructure.db.queries.shared_fragments import (
    ACTOR_DISPLAY_NAME,
    ACTOR_PROFILE_JOINS,
)

# Written on the cursor that is already changing the record, never on one of
# its own: an entry that says a store was renamed, next to a store that was
# not renamed because the transaction rolled back, is worse than no log at
# all. The id comes back so the undo can answer the entry it just wrote.
CREATE_AUDIT_ENTRY = """
    INSERT INTO audit_entry (
        entity,
        entity_id,
        user_id,
        action,
        field,
        old_value,
        new_value,
        created_at
    )
    VALUES (
        %(entity)s,
        %(entity_id)s,
        %(user_id)s,
        %(action)s,
        %(field)s,
        %(old_value)s,
        %(new_value)s,
        %(created_at)s
    )
    RETURNING id
"""

# The name of whoever did it is joined in every read: the question the screen
# asks is "quem fez isso", and an id answers nothing. An INNER JOIN, because
# `user_id` is mandatory and references `users` — a row with nobody behind it
# cannot exist.
#
# The name itself is ACTOR_DISPLAY_NAME and not `u.name`, because `u.name` is
# the wrong one of the two names this schema keeps. The log is read on the
# same screen whose navbar already names the person out of their profile, and
# an entry that answers "quem fez isso" with an account name the reader has
# never seen does not identify anybody. ACTOR_PROFILE_JOINS says the rest.
_AUDIT_ENTRY_COLUMNS = f"""
    SELECT
        a.id,
        a.entity,
        a.entity_id,
        a.user_id,
        a.action,
        a.field,
        a.old_value,
        a.new_value,
        a.created_at,
        {ACTOR_DISPLAY_NAME} AS user_name
    FROM audit_entry a
    JOIN users u ON u.id = a.user_id""" + ACTOR_PROFILE_JOINS

GET_AUDIT_ENTRY_BY_ID = _AUDIT_ENTRY_COLUMNS + """
    WHERE a.id = %(id)s
"""

# The history of one record, newest first.
#
# Ordered by the id alone and not by `created_at`: the id is the order things
# were written in, and the one thing this screen must not get wrong is which
# entry is the last one — that is what decides where the undo arrow is drawn.
# An edit of three fields writes three rows on the same timestamp, so a sort
# by date would leave their order to the planner.
LIST_AUDIT_ENTRIES_BY_ENTITY = _AUDIT_ENTRY_COLUMNS + """
    WHERE a.entity = %(entity)s
      AND a.entity_id = %(entity_id)s
    ORDER BY a.id DESC
"""

# The same log read across every store of one organizer, deactivated ones
# included — a store that was deactivated is exactly the store whose last
# entry somebody wants to undo, so filtering by `active` would hide the rows
# this screen exists for.
#
# The join to `company` is what makes the answer the organizer's own: an
# entity_id is not a secret, and this is the only place that turns it into
# ownership. It also names the store on every line, which the screen needs
# because the entries of several stores are mixed here.
#
# It names the actor the same way as the read above, through the same
# fragments: the two statements feed the same list on the same screen, and a
# spelling of the rule in only one of them would make the log of one store
# disagree with the log of all of them about who the person is.
LIST_COMPANY_AUDIT_ENTRIES_BY_ORGANIZER = f"""
    SELECT
        a.id,
        a.entity,
        a.entity_id,
        a.user_id,
        a.action,
        a.field,
        a.old_value,
        a.new_value,
        a.created_at,
        {ACTOR_DISPLAY_NAME} AS user_name,
        c.name AS company_name
    FROM audit_entry a
    JOIN users u ON u.id = a.user_id
    JOIN company c ON c.id = a.entity_id""" + ACTOR_PROFILE_JOINS + """
    WHERE a.entity = %(entity)s
      AND c.organizer_id = %(organizer_id)s
    ORDER BY a.id DESC
"""

# Which entry of a record is the last one. Asked again by the undo, after the
# screen already decided to offer it: the listing was read at some point in
# the past, and between that read and the click somebody else may have edited
# the same store. MAX over the index that starts with the pair, so it is a
# lookup and not a scan of the log.
GET_LAST_AUDIT_ENTRY_ID = """
    SELECT MAX(id) AS last_id
    FROM audit_entry
    WHERE entity = %(entity)s
      AND entity_id = %(entity_id)s
"""
