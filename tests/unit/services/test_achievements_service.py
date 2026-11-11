"""
@module: test_achievements_service

AchievementsService and AnnualAwardsService: who is told, who is not, and the window of the
yearly award. The repository is replaced; the counting itself is the SQL, tested in e2e.
"""

from datetime import datetime
from unittest import TestCase
from unittest.mock import MagicMock, patch

from application.domain.enums.achievement_metric import AchievementMetric
from application.domain.enums.customization_kind import CustomizationKind
from application.domain.enums.item_rarity import ItemRarity
from application.domain.enums.notification_type import NotificationType
from application.domain.models.achievement_rule import (
    AchievementProgress,
    ItemUnlock,
    UnlockedItem,
)
from application.domain.models.ranking_entry import RankingEntry
from application.domain.models.user import User
from application.services.achievements_service import AchievementsService
from application.services.annual_awards_service import AnnualAwardsService
from utils.exceptions.common_exceptions import ConflictException, NotFoundException

USER = User(id=9, name="Ash", email="ash@example.com", phone="5551999999999", status=True)


def _unlocked(player_id: int, slug: str, user_id=None) -> UnlockedItem:
    """An item just given to a player."""
    return UnlockedItem(
        player_id=player_id,
        user_id=user_id if user_id is not None else player_id + 100,
        item_id=player_id * 10,
        slug=slug,
        name=slug.title(),
    )


def _progress(**overrides) -> AchievementProgress:
    """The progress of one item."""
    data = {
        "item_id": 1,
        "slug": "title-campeao",
        "style_slug": "champion",
        "kind": CustomizationKind.TITLE,
        "name": "Campeão",
        "rarity": ItemRarity.MYTHIC,
        "metric": AchievementMetric.TOURNAMENTS_WON,
        "target": 5,
        "current": 3,
    }
    data.update(overrides)
    return AchievementProgress(**data)


class TestAchievementsService(TestCase):
    """AchievementsService"""

    def setUp(self):
        self.repo = MagicMock()
        self.players_repo = MagicMock()
        self.notifications = MagicMock()
        self.organizers_service = MagicMock()
        self.organizers_service.get_profile.return_value = None
        self.sut = AchievementsService(
            self.repo,
            players_repo=self.players_repo,
            notifications_service=self.notifications,
            organizers_service=self.organizers_service,
        )

    def test_each_new_item_is_told_with_its_name_and_the_link(self):
        """One bell per item written now, to the user of the player"""
        self.repo.grant.return_value = [
            _unlocked(1, "title-estreante"),
            _unlocked(2, "frame-podio"),
        ]

        result = self.sut.grant_for_players([1, 2])

        self.assertEqual(len(result), 2)
        self.repo.grant.assert_called_once_with([1, 2])
        calls = self.notifications.notify.call_args_list
        self.assertEqual([call.kwargs["user_id"] for call in calls], [101, 102])
        self.assertEqual(calls[0].kwargs["title"], "Você desbloqueou Title-Estreante!")
        self.assertEqual(calls[0].kwargs["notification_type"], NotificationType.COSMETIC_UNLOCKED)
        self.assertEqual(calls[0].kwargs["link"], "/perfil/conquistas")

    def test_nothing_new_tells_nobody(self):
        """The possessions already existed, so the repository answers none"""
        self.repo.grant.return_value = []

        self.assertEqual(self.sut.grant_for_players([1]), [])

        self.notifications.notify.assert_not_called()

    def test_no_players_is_no_work(self):
        """An empty tournament does not even ask"""
        self.assertEqual(self.sut.grant_for_players([]), [])

        self.repo.grant.assert_not_called()

    def test_a_notice_that_fails_does_not_lose_the_others_or_the_item(self):
        """The possession is written first; the next player is still told"""
        self.repo.grant.return_value = [_unlocked(1, "a"), _unlocked(2, "b")]
        self.notifications.notify.side_effect = [RuntimeError("bell down"), None]

        with self.assertLogs("application.services.achievements_service", "ERROR"):
            result = self.sut.grant_for_players([1, 2])

        self.assertEqual(len(result), 2)
        self.assertEqual(self.notifications.notify.call_count, 2)

    def test_the_job_of_the_past_tells_nobody(self):
        """grant_everyone counts everybody and sends no bell"""
        self.repo.grant.return_value = [_unlocked(1, "a")]

        self.assertEqual(len(self.sut.grant_everyone()), 1)

        self.repo.grant.assert_called_once_with(None)
        self.notifications.notify.assert_not_called()

    def test_my_achievements_use_my_player_and_zero_without_one(self):
        """With a player the progress is theirs; with none, the repository gets None"""
        self.players_repo.get_by_user_id.return_value = MagicMock(id=44)
        self.repo.list_progress.return_value = [_progress()]

        self.assertEqual(self.sut.list_my_achievements(USER), [_progress()])
        self.repo.list_progress.assert_called_with(44)

        self.players_repo.get_by_user_id.return_value = None
        self.sut.list_my_achievements(USER)

        self.repo.list_progress.assert_called_with(None)

    def test_an_organizer_gets_404_and_nothing_is_read(self):
        """Same as the shop: an organizer account has no player profile"""
        self.organizers_service.get_profile.return_value = MagicMock()

        with self.assertRaises(NotFoundException):
            self.sut.list_my_achievements(USER)

        self.repo.list_progress.assert_not_called()

    def test_the_unlocks_are_cut_at_the_target_and_full_for_what_is_owned(self):
        """current never passes target; an owned item is full whatever the count says"""
        self.repo.list_progress.return_value = [
            _progress(item_id=1, current=3),
            _progress(item_id=2, current=9),
            _progress(item_id=3, current=0, unlocked=True),
        ]

        unlocks = self.sut.unlocks(5)

        self.repo.list_progress.assert_called_once_with(5)

        self.assertEqual(
            {item_id: unlock.current for item_id, unlock in unlocks.items()}, {1: 3, 2: 5, 3: 5}
        )
        self.assertEqual(
            unlocks[1],
            ItemUnlock(metric=AchievementMetric.TOURNAMENTS_WON, target=5, current=3),
        )
        self.assertTrue(unlocks[3].is_met())
        self.assertFalse(unlocks[1].is_met())

    def test_the_award_notice_says_the_year_and_links_to_the_editor(self):
        """cosmetic_awarded, the sentence of the contract with the year, and /perfil/editar"""
        self.sut.tell_awarded(_unlocked(1, "award-title"), 2026)

        kwargs = self.notifications.notify.call_args.kwargs
        self.assertEqual(kwargs["user_id"], 101)
        self.assertEqual(kwargs["notification_type"], NotificationType.COSMETIC_AWARDED)
        self.assertEqual(
            kwargs["title"], "Você ficou no top 3 do Brasil em 2026 e ganhou o conjunto Campeão!"
        )
        self.assertEqual(kwargs["link"], "/perfil/editar")

    def test_the_year_of_the_notice_is_the_year_of_the_award(self):
        """Another year, another sentence"""
        self.sut.tell_awarded(_unlocked(1, "award-title"), 2031)

        self.assertIn("em 2031 e", self.notifications.notify.call_args.kwargs["title"])

    def test_a_player_with_no_user_is_not_told(self):
        """Nobody to put the bell on"""
        item = _unlocked(1, "a")
        item.user_id = None
        self.repo.grant.return_value = [item]

        self.sut.grant_for_players([1])

        self.notifications.notify.assert_not_called()


@patch("application.services.annual_awards_service.now")
class TestAnnualAwardsService(TestCase):
    """AnnualAwardsService: the window, the winners, the repetition and the dry run"""

    def setUp(self):
        self.repo = MagicMock()
        self.achievements = MagicMock()
        self.sut = AnnualAwardsService(self.repo, achievements_service=self.achievements)
        self.repo.list_top_of_year.return_value = [
            RankingEntry(position=index + 1, player_id=player, name=f"P{player}", score=100)
            for index, player in enumerate((7, 8, 9))
        ]
        self.repo.grant_annual_award.return_value = [
            _unlocked(7, "award-background"),
            _unlocked(7, "award-border"),
            _unlocked(8, "award-background"),
        ]

    def test_the_window_is_the_last_fourteen_days(self, unused_now):
        """18/12 to 31/12"""
        first, last = AnnualAwardsService.window(2026)

        self.assertEqual((first.isoformat(), last.isoformat()), ("2026-12-18", "2026-12-31"))

    def test_outside_the_window_it_refuses_and_writes_nothing(self, mock_now):
        """The day before, the first day of the next year and another year all refuse"""
        for today in (datetime(2026, 12, 17, 23, 59), datetime(2027, 1, 1), datetime(2025, 12, 25)):
            with self.subTest(today=today):
                mock_now.return_value = today

                with self.assertRaises(ConflictException) as refusal:
                    self.sut.run(2026)

                self.assertEqual(refusal.exception.reason, "award_window_closed")
                self.assertEqual(
                    refusal.exception.details, {"from": "2026-12-18", "to": "2026-12-31"}
                )

        self.repo.list_top_of_year.assert_not_called()
        self.repo.grant_annual_award.assert_not_called()

    def test_the_first_and_the_last_day_are_inside(self, mock_now):
        """18/12 and 31/12 are in; the top 3 of the year gets the set"""
        for today in (datetime(2026, 12, 18, 0, 0), datetime(2026, 12, 31, 23, 59)):
            with self.subTest(today=today):
                mock_now.return_value = today
                self.repo.grant_annual_award.reset_mock()

                run = self.sut.run(2026)

                self.repo.list_top_of_year.assert_called_with(2026, 3)
                self.repo.grant_annual_award.assert_called_once_with([7, 8, 9], 2026, dry_run=False)
                self.assertEqual(len(run.granted), 3)

    def test_only_who_received_something_is_told_and_once(self, mock_now):
        """Player 7 got two items and one bell; 9 got nothing new and no bell"""
        mock_now.return_value = datetime(2026, 12, 20)

        run = self.sut.run(2026)

        self.assertEqual(run.notified, [7, 8])
        self.assertEqual(self.achievements.tell_awarded.call_count, 2)

    def test_a_second_run_gives_and_tells_nothing(self, mock_now):
        """The repository answers no row: no bell"""
        mock_now.return_value = datetime(2026, 12, 20)
        self.repo.grant_annual_award.return_value = []

        run = self.sut.run(2026)

        self.assertEqual((run.granted, run.notified), ([], []))
        self.achievements.tell_awarded.assert_not_called()

    def test_a_dry_run_tells_nobody_and_asks_the_repository_not_to_write(self, mock_now):
        """The answer is what a real run would do"""
        mock_now.return_value = datetime(2026, 12, 20)

        run = self.sut.run(2026, dry_run=True)

        self.repo.grant_annual_award.assert_called_once_with([7, 8, 9], 2026, dry_run=True)
        self.achievements.tell_awarded.assert_not_called()
        self.assertEqual((len(run.granted), run.notified), (3, []))

    def test_a_dry_run_works_on_any_day_and_the_real_run_is_still_refused(self, mock_now):
        """On 05/11 the dry run prints the top 3 and writes nothing; the real run is refused"""
        mock_now.return_value = datetime(2026, 11, 5, 10, 0)

        dry = self.sut.run(2026, dry_run=True)

        self.assertEqual([w.player_id for w in dry.winners], [7, 8, 9])
        self.repo.grant_annual_award.assert_called_once_with([7, 8, 9], 2026, dry_run=True)
        self.assertEqual(dry.notified, [])
        self.achievements.tell_awarded.assert_not_called()

        self.repo.grant_annual_award.reset_mock()

        with self.assertRaises(ConflictException):
            self.sut.run(2026)

        self.repo.grant_annual_award.assert_not_called()

    def test_a_year_nobody_scored_in_has_no_winner(self, mock_now):
        """No ranking, no write"""
        mock_now.return_value = datetime(2026, 12, 20)
        self.repo.list_top_of_year.return_value = []

        run = self.sut.run(2026)

        self.assertEqual(run.winners, [])
        self.repo.grant_annual_award.assert_not_called()
