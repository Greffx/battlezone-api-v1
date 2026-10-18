"""
@module: registration queries
"""

# Every read joins the player, so the domain registration always carries the
# person behind it: the organizer list shows the contact data and the waitlist
# notice needs the account to write to.
REGISTRATION_WITH_PLAYER = """
    SELECT
        r.id,
        r.tournament_id,
        r.status,
        r.registered_at,
        r.held_until,
        r.waitlist_notified_at,
        r.waitlist_email_id,

        p.id AS player_id,
        p.user_id AS player_user_id,
        p.name AS player_name,
        p.email AS player_email,
        p.phone AS player_phone,
        p.score AS player_score,
        p.wins AS player_wins,
        p.losses AS player_losses

    FROM registration r

    JOIN player p
        ON p.id = r.player_id
"""

CREATE_REGISTRATION = """
    INSERT INTO registration (
        player_id,
        tournament_id,
        status,
        registered_at
    )
    VALUES (
        %(player_id)s,
        %(tournament_id)s,
        %(status)s,
        %(registered_at)s
    )
    RETURNING id
"""

GET_REGISTRATION_BY_ID = REGISTRATION_WITH_PLAYER + """
    WHERE r.id = %(id)s
"""

GET_REGISTRATION_BY_PLAYER_AND_TOURNAMENT = REGISTRATION_WITH_PLAYER + """
    WHERE r.player_id = %(player_id)s
      AND r.tournament_id = %(tournament_id)s
"""

# Oldest first, because the queue is read in the order people joined it.
LIST_REGISTRATIONS_BY_TOURNAMENT = REGISTRATION_WITH_PLAYER + """
    WHERE r.tournament_id = %(tournament_id)s
      AND (%(status)s IS NULL OR r.status = %(status)s)
    ORDER BY r.registered_at, r.id
"""

LIST_WAITLISTED_REGISTRATIONS = REGISTRATION_WITH_PLAYER + """
    WHERE r.tournament_id = %(tournament_id)s
      AND r.status = 'waitlisted'
    ORDER BY r.registered_at, r.id
"""

# Mirrors Registration.occupies_seat: whoever is confirmed or checked in holds
# a seat, and so does a hold that has not run out yet. An expired hold holds
# nothing, which is why this cannot be a plain status filter.
COUNT_OCCUPIED_SEATS = """
    SELECT COUNT(*) AS total
    FROM registration
    WHERE tournament_id = %(tournament_id)s
      AND (
        status IN ('confirmed', 'checked_in')
        OR (status = 'held' AND held_until > %(now)s)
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
# of a past attempt cannot silence this one.
REACTIVATE_REGISTRATION = """
    UPDATE registration
    SET
        status = %(status)s,
        registered_at = %(registered_at)s,
        held_until = NULL,
        waitlist_notified_at = NULL,
        waitlist_email_id = NULL
    WHERE id = %(id)s
"""

MARK_WAITLIST_NOTIFIED = """
    UPDATE registration
    SET waitlist_notified_at = %(waitlist_notified_at)s
    WHERE id = %(id)s
"""

SET_WAITLIST_EMAIL_ID = """
    UPDATE registration
    SET waitlist_email_id = %(waitlist_email_id)s
    WHERE id = %(id)s
"""
