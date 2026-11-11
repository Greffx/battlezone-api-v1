"""
@module: registered tournament domain
"""

from typing import Optional

from pydantic import BaseModel

from application.domain.models.registration import Registration
from application.domain.models.tournament import Tournament


class TournamentStanding(BaseModel):
    """One line of the final standings of a tournament, as any player reads it.

    Not a `Registration` on purpose: the standings are shown to everybody who
    sat in the tournament, so the model holds the public name and the result
    and nothing of the account behind it — no e-mail, no phone, no coins.
    `name` may be null, like in the ranking: a bad row must not take the
    whole table down.
    """

    placement: int
    player_id: int
    name: Optional[str] = None
    points_awarded: int


class RegisteredTournament(BaseModel):
    """A tournament seen by a player who signed up for it, in any status.

    The tournament, the registration of that player in it and, once it ended,
    the final standings. `standings` is empty before that: a table that is
    still being played is not a result.
    """

    tournament: Tournament
    registration: Registration
    standings: list[TournamentStanding] = []
