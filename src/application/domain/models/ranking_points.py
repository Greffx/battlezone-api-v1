"""
@module: ranking points domain
"""

from decimal import ROUND_HALF_UP, Decimal

from pydantic import BaseModel

from application.domain.enums.tournament_category import TournamentCategory

# What each placement is worth before the category is taken into account. The
# ranking pays the top five, so these keys are also the range a placement may
# be in: MIN_PLACEMENT and MAX_PLACEMENT read it instead of repeating it, and
# the placement column of registration is checked against them.
PLACEMENT_BASE_POINTS: dict[int, int] = {
    1: 100,
    2: 70,
    3: 50,
    4: 35,
    5: 25,
}

MIN_PLACEMENT = min(PLACEMENT_BASE_POINTS)
MAX_PLACEMENT = max(PLACEMENT_BASE_POINTS)

# How much the category multiplies the base by. A regional is worth three
# league nights, and a casual night is worth half of one: the weight is what
# keeps a season of casual games from outranking a regional.
#
# Decimal, not float: the weights are read as written, and 1.5 and 0.5 land
# on exact halves that have to round the same way every time.
CATEGORY_WEIGHT: dict[TournamentCategory, Decimal] = {
    TournamentCategory.REGIONAL: Decimal("3.0"),
    TournamentCategory.CUP: Decimal("2.0"),
    TournamentCategory.LEAGUE: Decimal("1.5"),
    TournamentCategory.PRE_RELEASE: Decimal("1.0"),
    TournamentCategory.CASUAL: Decimal("0.5"),
}


# How many players a tournament needs for its placements to be worth ranking
# points. Without a floor a "regional" of two friends would pay 300 points to
# its winner, and the ranking would measure who organizes, not who plays.
#
# Casual has no floor on purpose: it is the category for a weeknight with
# whoever shows up, and it already pays the least.
MIN_PLAYERS_TO_SCORE: dict[TournamentCategory, int] = {
    TournamentCategory.CASUAL: 0,
    TournamentCategory.PRE_RELEASE: 5,
    TournamentCategory.LEAGUE: 5,
    TournamentCategory.CUP: 5,
    TournamentCategory.REGIONAL: 5,
}


def min_players_to_score(category: TournamentCategory) -> int:
    """How many players this category needs before it pays ranking points.

    Args:
        category (TournamentCategory): category of the tournament
    Returns:
        int: minimum number of players, zero when the category has no floor
    """
    return MIN_PLAYERS_TO_SCORE[category]


def scores_ranking_points(category: TournamentCategory, players: int) -> bool:
    """Whether a tournament of this size pays ranking points at all.

    Args:
        category (TournamentCategory): category of the tournament
        players (int): how many players actually took part
    Returns:
        bool: True when the turnout reaches the floor of the category
    """
    return players >= min_players_to_score(category)


class RankingPoints(BaseModel):
    """What one placement is worth in a tournament of a given category.

    It carries no category of its own: the whole table is always read for one
    tournament, and the tournament already says which category it is.
    """

    placement: int
    points: int


def points_for(category: TournamentCategory, placement: int) -> int:
    """Ranking points a placement scores in a tournament of this category.

    The points are the base of the placement times the weight of the
    category, rounded to a whole point. Half a point rounds up, so the 4th
    place of a league night is worth 53 and not 52: the rule reads "round",
    and a tie-breaking rule that rounds halves in two directions depending on
    the number would be impossible to explain to a player.

    Args:
        category (TournamentCategory): category of the tournament
        placement (int): final placement of the player, 1 to 5
    Returns:
        int: points to add to the score of the player
    Raises:
        KeyError: the placement is outside the top five, or the category is
            unknown, both of which are a bug and not an input
    """
    base = PLACEMENT_BASE_POINTS[placement]
    weight = CATEGORY_WEIGHT[category]

    return int((base * weight).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def ranking_table(category: TournamentCategory) -> list[RankingPoints]:
    """Full points table of a tournament of this category, first place first.

    Derived, never stored: changing the table changes what every tournament
    of that category is worth, including the ones already in the database.

    Args:
        category (TournamentCategory): category of the tournament
    Returns:
        list[RankingPoints]: one entry per rewarded placement
    """
    return [
        RankingPoints(placement=placement, points=points_for(category, placement))
        for placement in sorted(PLACEMENT_BASE_POINTS)
    ]
