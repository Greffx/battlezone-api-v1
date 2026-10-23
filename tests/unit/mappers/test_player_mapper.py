"""
@module: test_player_mapper
"""

from unittest import TestCase

from api.mappers.player_mapper import to_profile_response
from application.domain.enums.card_game import CardGame
from application.domain.models.player_profile import (
    PlayerMonthEntry,
    PlayerMonthlyRanking,
    PlayerProfile,
)

SEPTEMBER = PlayerMonthEntry(month="2026-09", points=200, total=200, position=3)
OCTOBER = PlayerMonthEntry(month="2026-10", points=0, total=200, position=5)


class TestMonthlyRankingResponse(TestCase):
    """The monthly ranking of a profile, as the API answers it"""

    def _response(self, ranking: PlayerMonthlyRanking) -> dict:
        """The `monthlyRanking` of a profile carrying this ranking, as JSON."""
        profile = PlayerProfile(player_id=2, monthly_ranking=ranking)

        return to_profile_response(profile).model_dump(by_alias=True)["monthlyRanking"]

    def test_every_month_is_carried_in_order_with_its_four_fields(self):
        """The month without a tournament is carried like any other: the
        mapper drops nothing and reorders nothing."""
        self.assertEqual(
            self._response(PlayerMonthlyRanking(all=[SEPTEMBER, OCTOBER]))["all"],
            [
                {"month": "2026-09", "points": 200, "total": 200, "position": 3},
                {"month": "2026-10", "points": 0, "total": 200, "position": 5},
            ],
        )

    def test_the_games_are_keyed_by_their_value(self):
        """The same keys `positions` prints, not the enum names."""
        games = self._response(
            PlayerMonthlyRanking(
                all=[OCTOBER],
                games={CardGame.ONE_PIECE: [OCTOBER], CardGame.MAGIC: [SEPTEMBER]},
            )
        )["games"]

        self.assertEqual(sorted(games), ["magic", "one_piece"])
        self.assertEqual(games["magic"][0]["month"], "2026-09")

    def test_a_player_on_zero_answers_two_empty_containers(self):
        """`all: []` and `games: {}`, never a null the chart has to test for."""
        self.assertEqual(
            self._response(PlayerMonthlyRanking()), {"all": [], "games": {}}
        )
