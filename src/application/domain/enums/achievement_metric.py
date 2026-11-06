"""
@module: achievement metric enums
"""
from enum import StrEnum


class AchievementMetric(StrEnum):
    """
    Enum for what an achievement rule counts, over the finished tournaments a player played
    """

    TOURNAMENTS_PLAYED = "tournaments_played"
    TOURNAMENTS_WON = "tournaments_won"
    PODIUMS = "podiums"
    DISTINCT_GAMES_WON = "distinct_games_won"
    REGIONAL_WON = "regional_won"
    GAME_WINS = "game_wins"
