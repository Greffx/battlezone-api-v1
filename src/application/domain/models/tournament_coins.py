"""
@module: tournament coins domain
"""

from decimal import ROUND_HALF_UP, Decimal
from typing import Optional

from application.domain.enums.tournament_category import TournamentCategory
from application.domain.models.ranking_points import (
    CATEGORY_WEIGHT,
    PLACEMENT_BASE_POINTS,
    RankingPoints,
    points_for,
)

# What showing up is worth before the category is taken into account. Coins
# are the currency of the profile shop, so unlike ranking points they are paid
# to everybody who actually played: the shop is a reward for turning up on a
# Tuesday night, not a second leaderboard. A player who finishes last still
# leaves with something.
PARTICIPATION_BASE_COINS = 10

# The weight of the category multiplies participation the same way it
# multiplies ranking points, and on purpose: a regional costs a day and an
# entry fee, a casual night costs neither, and one scale for both economies
# means a change to CATEGORY_WEIGHT never leaves points and coins telling the
# player two different stories about what a category is worth.
#
# Rounded, the table reads: casual 5, pre_release 10, league 15, cup 20,
# regional 30.

# What finishing in the top five adds on top of participation. Flat, not
# weighted: the bonus is the prize for playing well, and keeping it off the
# category scale stops a regional from paying a podium nine times what a
# casual night does. The ranking already carries that difference.
#
# The keys mirror PLACEMENT_BASE_POINTS, because a placement only exists where
# the ranking pays one: there is no sixth place to reward, and a bonus for a
# placement the standings cannot carry would be unreachable. A unit test holds
# the two tables to the same five places.
PLACEMENT_BONUS_COINS: dict[int, int] = {
    1: 25,
    2: 15,
    3: 10,
    4: 5,
    5: 3,
}


def participation_coins(category: TournamentCategory) -> int:
    """Coins every player who took part in a tournament of this category earns.

    The base times the weight of the category, rounded to a whole coin. Half a
    coin rounds up, the same way ranking points round, so the two economies
    never disagree about what a category multiplier does.

    Args:
        category (TournamentCategory): category of the tournament
    Returns:
        int: coins to credit for having played
    Raises:
        KeyError: the category is unknown, which is a bug and not an input
    """
    weight = CATEGORY_WEIGHT[category]

    return int(
        (PARTICIPATION_BASE_COINS * weight).quantize(Decimal(1), rounding=ROUND_HALF_UP)
    )


def placement_bonus_coins(placement: Optional[int]) -> int:
    """Coins a placement adds on top of participation.

    Args:
        placement (Optional[int]): final placement of the player, 1 to 5, or
            None for everybody who played without reaching the top five
    Returns:
        int: bonus coins, zero when the player did not place
    """
    if placement is None:
        return 0

    return PLACEMENT_BONUS_COINS.get(placement, 0)


def coins_for(category: TournamentCategory, placement: Optional[int] = None) -> int:
    """Coins one player takes home from a tournament of this category.

    Participation plus the bonus of the placement, which is why it is a single
    function: the credit written when a tournament closes is one number per
    player, and splitting it in two would invite one of them to be forgotten.

    The caller is responsible for the turnout floor. A tournament below the
    minimum of its category pays nothing at all, and that rule lives in
    `scores_ranking_points`, shared with the ranking: a tournament of two
    friends must not be able to mint currency any more than it can mint
    ranking points.

    Args:
        category (TournamentCategory): category of the tournament
        placement (Optional[int]): final placement, or None when the player
            played without placing
    Returns:
        int: coins to add to the balance of the player
    Raises:
        KeyError: the category is unknown, which is a bug and not an input
    """
    return participation_coins(category) + placement_bonus_coins(placement)


def award_table(category: TournamentCategory) -> list[RankingPoints]:
    """Full award table of a tournament of this category, first place first.

    Points and coins in one table, built here because this is the only module
    that imports both: the registration screen shows a single row per place,
    and a player weighing up a Saturday should not have to add two tables
    together. The coins of a row are the whole award of that place, the
    participation included, which is what the player actually banks.

    Derived, never stored: changing either table changes what every tournament
    of that category is worth, including the ones already in the database.

    It promises nothing about the turnout. A tournament below the floor of its
    category pays neither points nor coins, and `min_players_to_score` is the
    number a screen has to read alongside this table to say so.

    Args:
        category (TournamentCategory): category of the tournament
    Returns:
        list[RankingPoints]: one entry per rewarded placement
    Raises:
        KeyError: the category is unknown, which is a bug and not an input
    """
    return [
        RankingPoints(
            placement=placement,
            points=points_for(category, placement),
            coins=coins_for(category, placement),
        )
        for placement in sorted(PLACEMENT_BASE_POINTS)
    ]
