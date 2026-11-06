"""
@module: player profile domain
"""

from datetime import date
from typing import Optional

from pydantic import BaseModel

from application.domain.enums.card_game import CardGame
from application.domain.models.achievement import Achievement
from application.domain.models.player_registration import PlayerRegistration
from application.domain.models.public_customization import Prestige, PublicCustomization


class PlayerGamePosition(BaseModel):
    """Where a player stands in one slice of the ranking.

    `game` is None for the overall ranking, which is the same slice the
    unfiltered table shows: a profile reads "Geral #38, Yu-Gi-Oh! #12" and
    both numbers are positions in the same sense, so one shape carries both
    rather than an `overall` field beside a list.

    `position` is never None here: a player with no points in a game is not
    in that ranking at all, and the slice is simply left out of the list.
    """

    game: Optional[CardGame] = None
    position: int


class PlayerPointsEntry(BaseModel):
    """One point of the curve a profile draws: a tournament and the total after it.

    `points` is what that tournament paid and `total` is everything the player
    had earned once it was over, so the chart can plot either the steps or the
    climb without summing anything itself.

    The date is the day the tournament was played, not the day the points were
    written: the curve is a history of afternoons at a store, and an organizer
    closing a tournament a week late would otherwise bend it.
    """

    date: date
    points: int = 0
    total: int = 0


class PlayerMonthEntry(BaseModel):
    """Where a player stood at the end of one month, in one slice of the ranking.

    `month` is "YYYY-MM". `points` is what the month paid, `total` what the
    player had by its end, and `position` the place the ranking of that slice
    gave them then. A month without a tournament is an entry all the same,
    with `points` at zero: the position can still fall, because others scored.
    """

    month: str
    points: int = 0
    total: int = 0
    position: int


class PlayerMonthlyRanking(BaseModel):
    """The month-by-month standing of a player: overall, and per game.

    `games` only has the games the player has points in, which are the same
    slices `PlayerProfile.positions` lists. Both empty for somebody on zero.
    """

    all: list[PlayerMonthEntry] = []
    games: dict[CardGame, list[PlayerMonthEntry]] = {}


class PlayerProfile(BaseModel):
    """The public profile of a player: who they are and what they played.

    A model of its own instead of `Player`, for the same reason `RankingEntry`
    is one: this is read without a login, and `Player` carries the e-mail and
    the phone copied from the account. Nothing here is contact data, and
    nothing here is a balance — coins are what the player owns, read by their
    owner alone through `/players/me`.

    `position` is None while the player has not scored, because the ranking
    lists who has points. The score and the record still come, so a profile of
    somebody who has not placed yet reads as a profile and not as an error.

    The history reuses `PlayerRegistration`, which is the same pairing the
    player reads about themselves: one read, one build, one shape. What the
    public profile shows of it is narrower, and the mapper is where that is
    decided.

    There is no city on purpose, even though a player row points at an
    address: every player on the platform has a null one, so a field for it
    would promise a place the profile cannot name. Where somebody plays is
    already readable from the stores in their history, which is a fact and not
    an empty column.
    """

    player_id: int
    name: Optional[str] = None
    score: int = 0
    wins: int = 0
    position: Optional[int] = None
    # Every slice of the ranking the player appears in: the overall one first,
    # then one per game they have points in. Empty for somebody on zero, which
    # is the same thing `position` being None says.
    positions: list[PlayerGamePosition] = []
    # Finished tournaments the player really sat down for: how many they
    # disputed, and how many of those ended on a podium. Counted over every
    # one of them and not over the capped history below, so the header does not
    # stop at fifty.
    tournaments_played: int = 0
    podiums: int = 0
    # The curve of the score, oldest first: one entry per tournament played,
    # each with the day and the running total. Empty for a player who has
    # never played, which draws no chart rather than a flat line at zero.
    points_over_time: list[PlayerPointsEntry] = []
    # The same climb a month at a time, crossed with the place it was worth.
    monthly_ranking: PlayerMonthlyRanking = PlayerMonthlyRanking()
    # Read from the `achievement` table, newest first. Empty today for
    # everybody, because nothing in the platform awards one yet: the list is
    # there so the screen has somewhere to draw them from, and it says nothing
    # the player did not earn.
    achievements: list[Achievement] = []
    # Finished tournaments the player really sat down for, latest first and
    # capped by the service. Empty for an account that exists but never
    # played, which is a valid profile and not a missing one.
    history: list[PlayerRegistration] = []
    # How the player dressed the page, None for who never personalized it (the screen
    # then shows the default).
    customization: Optional[PublicCustomization] = None
    # The level, worked out from the counters above: there for everybody, personalized or not.
    prestige: Prestige = Prestige(level=1, xp=0, level_xp=0)


class PlayerSearchResult(BaseModel):
    """One hit of the player search: enough to list it and to click it.

    A model of its own for the third time, and for the same reason
    `RankingEntry` and `PlayerProfile` are: the search answers without a
    login, and `Player` carries the e-mail and the phone copied from the
    account. Nothing here is contact data, and there is no field for a coin
    balance for a mapper to find.

    `position` is None for a player who has not scored. They are still
    returned: they exist, they have a profile, and the search box is the only
    way anybody will ever reach it.
    """

    player_id: int
    name: Optional[str] = None
    score: int = 0
    position: Optional[int] = None
