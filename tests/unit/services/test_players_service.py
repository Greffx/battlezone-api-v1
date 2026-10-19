"""
@module: test_players_service
"""

from unittest import TestCase
from unittest.mock import MagicMock

from application.domain.models.player import Player
from application.domain.models.ranking_entry import RankingEntry
from application.domain.models.user import User
from application.services.players_service import RANKING_SIZE, PlayersService
from utils.exceptions.common_exceptions import NotFoundException

USER = User(
    id=7,
    name="Daniel Zieppe",
    phone="51990000000",
    status=True,
    email="jogador@example.com",
)

PLAYER = Player(
    id=3,
    user_id=7,
    name="Daniel Zieppe",
    email="jogador@example.com",
    phone="51990000000",
    score=200,
    wins=4,
)


class TestListRanking(TestCase):
    """The public ranking is read without a login"""

    def setUp(self):
        self.repo = MagicMock()
        self.sut = PlayersService(repo=self.repo)

    def test_the_ranking_comes_from_the_repository_in_order(self):
        """Ordering belongs to the query, not to a sort here"""
        self.repo.list_ranking.return_value = [
            RankingEntry(position=1, player_id=3, name="Daniel", score=200),
            RankingEntry(position=2, player_id=4, name="Ana", score=140),
        ]

        ranking = self.sut.list_ranking()

        self.assertEqual([entry.position for entry in ranking], [1, 2])

    def test_the_ranking_is_capped(self):
        """Nobody reads to the four hundredth place, and the table is wide"""
        self.sut.list_ranking()

        self.repo.list_ranking.assert_called_once_with(limit=RANKING_SIZE)

    def test_nobody_scored_yet_is_an_empty_list(self):
        """A brand new platform has an empty ranking, not an error"""
        self.repo.list_ranking.return_value = []

        self.assertEqual(self.sut.list_ranking(), [])


class TestGetStanding(TestCase):
    """What a player reads about their own place"""

    def setUp(self):
        self.repo = MagicMock()
        self.sut = PlayersService(repo=self.repo)
        self.repo.get_by_user_id.return_value = PLAYER
        self.repo.get_position.return_value = 1

    def test_the_standing_carries_the_score_and_the_position(self):
        """The two numbers the navbar and the ranking screen ask for"""
        standing = self.sut.get_standing(USER)

        self.assertEqual(standing.player_id, 3)
        self.assertEqual(standing.score, 200)
        self.assertEqual(standing.position, 1)

    def test_a_player_who_never_scored_has_no_position(self):
        """The ranking lists who has points, so there is no place to report"""
        self.repo.get_by_user_id.return_value = PLAYER.model_copy(
            update={"score": 0}
        )
        self.repo.get_position.return_value = None

        standing = self.sut.get_standing(USER)

        self.assertIsNone(standing.position)
        self.assertEqual(standing.score, 0)

    def test_an_account_without_a_player_profile_is_a_404(self):
        """An organizer, and anyone who never signed up, has no profile"""
        self.repo.get_by_user_id.return_value = None

        with self.assertRaises(NotFoundException) as context:
            self.sut.get_standing(USER)

        self.assertEqual(context.exception.status_code, 404)

    def test_the_standing_never_carries_contact_data(self):
        """The ranking is public, and the player row holds e-mail and phone"""
        standing = self.sut.get_standing(USER)

        self.assertNotIn("email", standing.model_dump())
        self.assertNotIn("phone", standing.model_dump())
