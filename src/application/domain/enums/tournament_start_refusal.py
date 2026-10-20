"""
@module: tournament start refusal enums
"""
from enum import StrEnum


class TournamentStartRefusal(StrEnum):
    """Why the start of a tournament was refused, as a stable identifier.

    The organizer presses "start" and has to be told which requirement is in
    the way. The API answers in English and the screen is in Portuguese, so
    the sentence cannot be what the screen keys on: these values can be
    switched on, and rewording a message never breaks a client.

    The first four are about the state the tournament is in, which is one
    thing or another and never several at once. The last four are the
    requirements the rule lists, and those can fail together — the refusal
    reports all of them.
    """

    # The tournament was never published, so nobody could have signed up.
    NOT_PUBLISHED = "tournament_not_published"
    # Somebody already started it. The second click of a double click lands
    # here, and nothing was written twice.
    ALREADY_STARTED = "tournament_already_started"
    CANCELLED = "tournament_cancelled"
    FINISHED = "tournament_finished"

    # Sign-ups are still running: the field is not final yet.
    REGISTRATIONS_STILL_OPEN = "registrations_still_open"
    # The hour of the first round has not come.
    BEFORE_START_TIME = "before_start_time"
    # Nobody signed up. There is no tournament to play.
    NO_REGISTRATIONS = "no_registrations"
    # The one that fails in practice, because a single player not turning up
    # is enough. Its details carry how many are missing and who they are.
    REGISTRATIONS_NOT_CHECKED_IN = "registrations_not_checked_in"
