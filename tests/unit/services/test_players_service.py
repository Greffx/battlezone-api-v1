"""
@module: test_players_service
"""

from unittest import TestCase
from unittest.mock import MagicMock, call

from datetime import datetime

from application.domain.enums.card_format import CardFormat
from application.domain.enums.card_game import CardGame
from application.domain.enums.customization_kind import CustomizationKind
from application.domain.enums.decklist_section import DecklistSection
from application.domain.enums.item_rarity import ItemRarity
from application.domain.enums.item_source import ItemSource
from application.domain.enums.profile_motion import ProfileMotion
from application.domain.enums.showcase_key import ShowcaseKey
from application.domain.enums.registration_status import RegistrationStatus
from application.domain.enums.tournament_category import TournamentCategory
from application.domain.enums.tournament_status import TournamentStatus
from application.domain.models.customization_item import CustomizationItem
from application.domain.models.decklist import DecklistCard
from application.domain.models.player import Player
from application.domain.models.player_customization import PlayerCustomization, Showcase
from application.domain.models.player_item import PlayerItem
from application.domain.models.saved_decklist import SavedDecklist
from application.domain.models.player_registration import (
    PlayedResult,
    PlayerRegistration,
    TournamentSummary,
)
from application.domain.models.ranking_entry import RankingEntry
from application.domain.models.registration import Registration
from application.domain.models.user import User
from application.domain.models.achievement import Achievement
from application.domain.models.player_profile import (
    PlayerGamePosition,
    PlayerMonthEntry,
    PlayerSearchResult,
)
from application.services.players_service import (
    PLAYER_SEARCH_SIZE,
    PROFILE_HISTORY_SIZE,
    RANKING_SIZE,
    PlayersService,
)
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
    coins=65,
)


class _PlayersServiceTestCase(TestCase):
    """The service with the player, registration and achievement repos mocked."""

    def setUp(self):
        self.repo = MagicMock()
        self.registrations_repo = MagicMock()
        self.achievements_repo = MagicMock()
        self.customization_repo = MagicMock()
        self.customization_repo.get_customization.return_value = None
        self.decklists_repo = MagicMock()
        self.sut = PlayersService(
            repo=self.repo,
            registrations_repo=self.registrations_repo,
            achievements_repo=self.achievements_repo,
            customization_repo=self.customization_repo,
            decklists_repo=self.decklists_repo,
        )


class TestListRanking(_PlayersServiceTestCase):
    """The public ranking is read without a login"""

    def test_the_ranking_comes_from_the_repository_in_order(self):
        """Ordering belongs to the query, not to a sort here"""
        self.repo.list_ranking.return_value = [
            RankingEntry(position=1, player_id=3, name="Daniel", score=200),
            RankingEntry(position=2, player_id=4, name="Ana", score=140),
        ]

        ranking = self.sut.list_ranking()

        self.assertEqual([entry.position for entry in ranking], [1, 2])

    def test_the_ranking_is_capped(self):
        """Nobody reads to the four hundredth place, and the table is wide.

        Asked with nothing filtered, because the overall table is the filtered
        query with both filters left null.
        """
        self.sut.list_ranking()

        self.repo.list_ranking.assert_called_once_with(
            limit=RANKING_SIZE, game=None, state=None
        )

    def test_the_game_filter_reaches_the_repository(self):
        """"Who is best at Magic" is answered by the same sum, narrowed"""
        self.sut.list_ranking(game=CardGame.MAGIC)

        self.repo.list_ranking.assert_called_once_with(
            limit=RANKING_SIZE, game=CardGame.MAGIC, state=None
        )

    def test_the_state_filter_reaches_the_repository(self):
        """The state is the UF of the store that hosted the tournament"""
        self.sut.list_ranking(state="RS")

        self.repo.list_ranking.assert_called_once_with(
            limit=RANKING_SIZE, game=None, state="RS"
        )

    def test_both_filters_travel_together(self):
        """The best Magic player in RS is one query, not an intersection"""
        self.sut.list_ranking(game=CardGame.MAGIC, state="RS")

        self.repo.list_ranking.assert_called_once_with(
            limit=RANKING_SIZE, game=CardGame.MAGIC, state="RS"
        )

    def test_the_ranking_never_carries_a_coin_balance(self):
        """A balance is personal, and this list is read without a login"""
        self.repo.list_ranking.return_value = [
            RankingEntry(position=1, player_id=3, name="Daniel", score=200)
        ]

        self.assertNotIn("coins", self.sut.list_ranking()[0].model_dump())

    def test_nobody_scored_yet_is_an_empty_list(self):
        """A brand new platform has an empty ranking, not an error"""
        self.repo.list_ranking.return_value = []

        self.assertEqual(self.sut.list_ranking(), [])


class TestGetStanding(_PlayersServiceTestCase):
    """What a player reads about their own place"""

    def setUp(self):
        super().setUp()
        self.repo.get_by_user_id.return_value = PLAYER
        self.repo.get_position.return_value = 1

    def test_the_standing_carries_the_score_and_the_position(self):
        """The two numbers the navbar and the ranking screen ask for"""
        standing = self.sut.get_standing(USER)

        self.assertEqual(standing.player_id, 3)
        self.assertEqual(standing.score, 200)
        self.assertEqual(standing.position, 1)

    def test_the_standing_carries_the_coin_balance(self):
        """The only place a balance is reported: its owner reading themselves"""
        standing = self.sut.get_standing(USER)

        self.assertEqual(standing.coins, 65)

    def test_a_player_who_never_earned_a_coin_reads_zero(self):
        """Zero is a balance, and null would be one the shop had to guess at"""
        self.repo.get_by_user_id.return_value = PLAYER.model_copy(
            update={"coins": 0}
        )

        self.assertEqual(self.sut.get_standing(USER).coins, 0)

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


def _played(**overrides) -> PlayerRegistration:
    """Build a finished tournament the player took part in."""
    data = {
        "id": 812,
        "player": PLAYER,
        "tournament_id": 307,
        "status": RegistrationStatus.CONFIRMED,
        "placement": 1,
        "points_awarded": 200,
        "coins_awarded": 45,
        "registered_at": datetime(2026, 10, 1, 9),
    }
    data.update(overrides)

    return PlayerRegistration(
        registration=Registration(**data),
        tournament=TournamentSummary(
            id=data["tournament_id"],
            name="Copa Battlezone de Outubro",
            game=CardGame.MAGIC,
            card_format=CardFormat.MAGIC_STANDARD,
            category=TournamentCategory.CUP,
            entry_fee=1000,
            starts_at=datetime(2026, 10, 3, 8, 43),
            ends_at=datetime(2026, 10, 3, 14, 43),
            registration_closes_at=datetime(2026, 10, 2, 20),
            status=TournamentStatus.FINISHED,
            store_name="teste",
            store_city="Porto Alegre",
            store_state="RS",
        ),
    )


def _result(*, starts_at: datetime, placement, points: int) -> PlayedResult:
    """Build what one played tournament was worth to the player."""
    return PlayedResult(
        starts_at=starts_at, placement=placement, points_awarded=points
    )


class TestGetPublicProfile(_PlayersServiceTestCase):
    """The profile anybody can open from the ranking"""

    def setUp(self):
        super().setUp()
        self.repo.get_by_id.return_value = PLAYER
        self.repo.list_positions.return_value = [
            PlayerGamePosition(game=None, position=1),
            PlayerGamePosition(game=CardGame.MAGIC, position=1),
        ]
        self.registrations_repo.list_played_by_player.return_value = [_played()]
        self.registrations_repo.list_played_results_by_player.return_value = [
            _result(starts_at=datetime(2026, 10, 3, 8, 43), placement=1, points=200)
        ]
        self.achievements_repo.list_by_player.return_value = []

    def test_the_profile_carries_the_totals_and_the_history(self):
        """The whole point of the page: who this player is and what they have
        played. Both halves come from a repository, so the service is only
        asked to put them together and not to compute either."""
        profile = self.sut.get_public_profile(player_id=3)

        self.assertEqual(profile.player_id, 3)
        self.assertEqual(profile.name, "Daniel Zieppe")
        self.assertEqual(profile.score, 200)
        self.assertEqual(profile.wins, 4)
        self.assertEqual(len(profile.history), 1)
        self.assertEqual(profile.history[0].registration.placement, 1)

    def test_the_position_is_read_with_the_query_the_ranking_uses(self):
        """A second way of counting the position would be a second answer, and
        the profile and the ranking would disagree about who leads. The
        existing query is asked instead of the number being recomputed."""
        profile = self.sut.get_public_profile(player_id=3)

        self.assertEqual(profile.position, 1)
        self.repo.list_positions.assert_called_once_with(player_id=3)

    def test_the_overall_position_is_the_one_in_the_list_of_slices(self):
        """The field and the list are one fact read once: the overall place is
        picked out of the slices instead of being asked for a second time, so
        the header and the "Geral #1" line can never print two numbers."""
        self.repo.list_positions.return_value = [
            PlayerGamePosition(game=None, position=7),
            PlayerGamePosition(game=CardGame.MAGIC, position=2),
        ]

        profile = self.sut.get_public_profile(player_id=3)

        self.assertEqual(profile.position, 7)
        self.repo.list_positions.assert_called_once_with(player_id=3)

    def test_the_profile_lists_one_position_per_game_the_player_scored_in(self):
        """The page prints "Geral #1, Magic #1", and each of those is a place
        in the ranking filtered that way. They come from the repository, which
        asks the ranking itself, so the two screens cannot disagree."""
        profile = self.sut.get_public_profile(player_id=3)

        self.assertEqual(
            [(slice_.game, slice_.position) for slice_ in profile.positions],
            [(None, 1), (CardGame.MAGIC, 1)],
        )

    def test_a_player_who_never_scored_has_no_position(self):
        """The ranking lists who has points, so somebody on zero has no place
        in it yet. The profile still answers, which is how the screen can say
        "no points yet" instead of showing nothing."""
        self.repo.list_positions.return_value = []

        profile = self.sut.get_public_profile(player_id=3)

        self.assertIsNone(profile.position)
        self.assertEqual(profile.positions, [])

    def test_the_counters_cover_every_tournament_and_not_the_capped_history(self):
        """The header says how many tournaments somebody played and how many
        ended on a podium. Counting the printed history would make both stop
        at the cap, so they are counted over the uncapped read."""
        self.registrations_repo.list_played_results_by_player.return_value = [
            _result(starts_at=datetime(2026, 1, 10), placement=1, points=200),
            _result(starts_at=datetime(2026, 2, 10), placement=3, points=60),
            _result(starts_at=datetime(2026, 3, 10), placement=4, points=20),
            _result(starts_at=datetime(2026, 4, 10), placement=None, points=0),
        ]

        profile = self.sut.get_public_profile(player_id=3)

        self.assertEqual(profile.tournaments_played, 4)
        self.assertEqual(profile.podiums, 2)
        self.registrations_repo.list_played_results_by_player.assert_called_once_with(
            player_id=3
        )

    def test_a_fourth_place_is_not_a_podium(self):
        """Fourth is the first place nobody stands on, and the counter exists
        to say how often the player got there. Counting every placement would
        make it a second, worse "tournaments played"."""
        self.registrations_repo.list_played_results_by_player.return_value = [
            _result(starts_at=datetime(2026, 3, 10), placement=4, points=20)
        ]

        profile = self.sut.get_public_profile(player_id=3)

        self.assertEqual(profile.tournaments_played, 1)
        self.assertEqual(profile.podiums, 0)

    def test_the_points_curve_accumulates_in_chronological_order(self):
        """The chart draws the climb of a score, so each point has to carry
        everything earned up to that afternoon. Accumulating the rows in any
        other order would plot a career that never happened."""
        self.registrations_repo.list_played_results_by_player.return_value = [
            _result(starts_at=datetime(2026, 1, 10, 9), placement=1, points=200),
            _result(starts_at=datetime(2026, 2, 10, 9), placement=None, points=0),
            _result(starts_at=datetime(2026, 3, 10, 9), placement=2, points=120),
        ]

        profile = self.sut.get_public_profile(player_id=3)

        self.assertEqual(
            [
                (entry.date.isoformat(), entry.points, entry.total)
                for entry in profile.points_over_time
            ],
            [
                ("2026-01-10", 200, 200),
                ("2026-02-10", 0, 200),
                ("2026-03-10", 120, 320),
            ],
        )

    def test_a_player_who_never_played_draws_no_curve(self):
        """Zero tournaments is not a flat line at zero: there is nothing to
        plot, and the screen has to be able to say so."""
        self.registrations_repo.list_played_results_by_player.return_value = []

        profile = self.sut.get_public_profile(player_id=3)

        self.assertEqual(profile.points_over_time, [])
        self.assertEqual(profile.tournaments_played, 0)
        self.assertEqual(profile.podiums, 0)

    def test_the_achievements_come_from_the_table_even_while_it_is_empty(self):
        """Nothing in the platform awards an achievement yet, so the honest
        answer is an empty list. It is read from the table all the same: a
        hard-coded [] would keep showing nothing on the day the first badge is
        written, and a seeded one would claim what nobody earned."""
        profile = self.sut.get_public_profile(player_id=3)

        self.assertEqual(profile.achievements, [])
        self.achievements_repo.list_by_player.assert_called_once_with(player_id=3)

    def test_an_achievement_that_exists_is_carried_as_it_was_stored(self):
        """The day badges are awarded the profile has to show them, with the
        text the row holds and nothing invented around it."""
        self.achievements_repo.list_by_player.return_value = [
            Achievement(
                id=4,
                player_id=3,
                name="Primeira vitoria",
                description="Ganhou o primeiro torneio",
                acquired_at=datetime(2026, 10, 3, 15),
            )
        ]

        profile = self.sut.get_public_profile(player_id=3)

        self.assertEqual(len(profile.achievements), 1)
        self.assertEqual(profile.achievements[0].name, "Primeira vitoria")

    def test_the_history_is_capped(self):
        """Somebody who plays every weekend would otherwise hand every visitor
        years of rows. The profile is read from the top, like the ranking."""
        self.sut.get_public_profile(player_id=3)

        self.registrations_repo.list_played_by_player.assert_called_once_with(
            player_id=3, limit=PROFILE_HISTORY_SIZE
        )

    def test_a_player_who_never_played_is_still_a_profile(self):
        """An account that signed up and never sat down is a real player, and
        the page has to open for them. A 404 here would read as "no such
        person" and would be wrong."""
        self.registrations_repo.list_played_by_player.return_value = []

        profile = self.sut.get_public_profile(player_id=3)

        self.assertEqual(profile.player_id, 3)
        self.assertEqual(profile.history, [])

    def test_a_player_who_does_not_exist_is_a_404(self):
        """The id comes from the URL, so a visitor can type any number. An
        unknown one is an answer and not an empty profile."""
        self.repo.get_by_id.return_value = None

        with self.assertRaises(NotFoundException) as context:
            self.sut.get_public_profile(player_id=999)

        self.assertEqual(context.exception.status_code, 404)

    def test_the_profile_model_carries_no_balance_of_its_own(self):
        """Coins were taken out of every shared payload on purpose: a balance
        is personal and is read by its owner through /players/me. The profile
        model has no field for one, so no mapper can be tempted to fill it."""
        profile = self.sut.get_public_profile(player_id=3)

        self.assertNotIn("coins", profile.model_dump())
        self.assertNotIn("email", profile.model_dump())
        self.assertNotIn("phone", profile.model_dump())


def _month(month: str, points: int, total: int, position: int) -> PlayerMonthEntry:
    """Build one month of a series of the monthly ranking."""
    return PlayerMonthEntry(month=month, points=points, total=total, position=position)


OVERALL_SERIES = [_month("2026-09", 200, 200, 3), _month("2026-10", 0, 200, 4)]
MAGIC_SERIES = [_month("2026-09", 200, 200, 1), _month("2026-10", 0, 200, 2)]


def _possession(possession_id: int, kind: CustomizationKind, variant: str = "") -> PlayerItem:
    """A possession of an item of the champion style."""
    return PlayerItem(
        id=possession_id,
        player_id=3,
        item_id=possession_id * 10,
        variant=variant,
        source=ItemSource.AWARD,
        item=CustomizationItem(
            id=possession_id * 10,
            style_id=1,
            style_slug="champion",
            kind=kind,
            slug=f"award-{kind.value}",
            name="Campeão do Ano",
            rarity=ItemRarity.MYTHIC,
        ),
    )


def _showcases(**visible: bool) -> list[Showcase]:
    """The four sections in the default order, the named ones with their visibility."""
    return [Showcase(key=key, visible=visible.get(key.value, True)) for key in ShowcaseKey]


class TestPublicCustomization(_PlayersServiceTestCase):
    """The page of a player as a visitor sees it: only what was equipped and left visible"""

    def setUp(self):
        super().setUp()
        self.repo.get_by_id.return_value = PLAYER
        self.repo.list_positions.return_value = []
        self.registrations_repo.list_played_by_player.return_value = []
        self.registrations_repo.list_played_results_by_player.return_value = [
            _result(starts_at=datetime(2026, 10, 3, 8, 43), placement=1, points=200),
            _result(starts_at=datetime(2026, 10, 10, 8, 43), placement=5, points=10),
        ]
        self.achievements_repo.list_by_player.return_value = []

    def _saved(self, **overrides) -> PlayerCustomization:
        """The row of the player, with the champion award in the frame."""
        data = {
            "player_id": 3,
            "frame_id": 12,
            "title_id": 14,
            "emblem_ids": [15],
            "bio": "Duelista de domingo",
            "avatar_ext": "webp",
            "dim_percent": 50,
            "motion": ProfileMotion.CALM,
            "accent": 2,
            "showcases": _showcases(),
            "updated_at": datetime(2026, 11, 1, 10),
        }
        data.update(overrides)
        self.customization_repo.get_customization.return_value = PlayerCustomization(**data)
        self.customization_repo.find_owned.return_value = [
            _possession(12, CustomizationKind.FRAME, "2026"),
            _possession(14, CustomizationKind.TITLE),
            _possession(15, CustomizationKind.EMBLEM),
        ]

    def test_the_prestige_is_there_for_who_never_personalized(self):
        """customization is null and prestige is not: the level does not depend on the page"""
        profile = self.sut.get_public_profile(player_id=3)

        self.assertIsNone(profile.customization)
        self.assertEqual(
            (profile.prestige.xp, profile.prestige.level, profile.prestige.level_xp), (245, 3, 45)
        )

    def test_every_slot_and_the_three_emblems_come_each_in_its_own_place(self):
        """Background, border, frame and title are four different items; the emblems are three,
        in the saved order (the third is not cut)"""
        self._saved(
            background_id=11, border_id=13, frame_id=12, title_id=14, emblem_ids=[17, 15, 16]
        )
        self.customization_repo.find_owned.return_value = [
            _possession(11, CustomizationKind.BACKGROUND),
            _possession(12, CustomizationKind.FRAME),
            _possession(13, CustomizationKind.BORDER),
            _possession(14, CustomizationKind.TITLE),
            _possession(15, CustomizationKind.EMBLEM),
            _possession(16, CustomizationKind.EMBLEM),
            _possession(17, CustomizationKind.EMBLEM),
        ]

        equipped = self.sut.get_public_profile(player_id=3).customization.equipped

        self.assertEqual(
            (equipped.background.id, equipped.border.id, equipped.frame.id, equipped.title.id),
            (11, 13, 12, 14),
        )
        self.assertEqual([e.id for e in equipped.emblems], [17, 15, 16])
        self.customization_repo.find_owned.assert_called_once_with(3, [11, 13, 12, 14, 17, 15, 16])

    def test_who_never_personalized_has_none(self):
        """Null, so the screen shows the default; nothing else is read"""
        profile = self.sut.get_public_profile(player_id=3)

        self.assertIsNone(profile.customization)
        self.customization_repo.find_owned.assert_not_called()

    def test_the_equipped_items_come_with_the_year_of_the_award(self):
        """Slots and emblems resolved against the possessions, the variant kept"""
        self._saved()

        custom = self.sut.get_public_profile(player_id=3).customization

        self.assertEqual(custom.equipped.frame.variant, "2026")
        self.assertEqual(custom.equipped.title.item.kind, CustomizationKind.TITLE)
        self.assertIsNone(custom.equipped.background)
        self.assertEqual([e.id for e in custom.equipped.emblems], [15])
        self.assertEqual(
            (custom.bio, custom.has_avatar, custom.dim_percent, custom.motion, custom.accent),
            ("Duelista de domingo", True, 50, ProfileMotion.CALM, 2),
        )
        self.assertEqual(custom.avatar_version, int(datetime(2026, 11, 1, 10).timestamp() * 1000))
        self.customization_repo.find_owned.assert_called_once_with(3, [12, 14, 15])

    def test_only_the_visible_sections_come_in_the_saved_order(self):
        """A hidden section is gone, not marked"""
        self._saved(
            showcases=[
                Showcase(key=ShowcaseKey.RESULTS),
                Showcase(key=ShowcaseKey.STATS, visible=False),
                Showcase(key=ShowcaseKey.EMBLEMS),
                Showcase(key=ShowcaseKey.DECKLIST),
            ]
        )

        custom = self.sut.get_public_profile(player_id=3).customization

        self.assertEqual(
            [entry.key for entry in custom.showcases],
            [ShowcaseKey.RESULTS, ShowcaseKey.EMBLEMS, ShowcaseKey.DECKLIST],
        )

    def test_prestige_is_ten_per_tournament_25_per_podium_and_50_per_win(self):
        """Two played, one podium, wins from the player row (4): 20 + 25 + 200 = 245"""
        self._saved()

        prestige = self.sut.get_public_profile(player_id=3).prestige

        self.assertEqual(
            (prestige.xp, prestige.level, prestige.level_xp, prestige.next_level_xp),
            (245, 3, 45, 100),
        )

    def test_the_favorite_decklist_is_four_cards_and_a_count_never_the_list(self):
        """A visible decklist section shows the decklist of the player, cut"""
        self._saved(favorite_decklist_id=77)
        cards = [
            DecklistCard(
                api_id=f"c{n}", name=f"Card {n}", image_url="", section=DecklistSection.MAIN, qty=4
            )
            for n in range(1, 8)
        ]
        self.decklists_repo.get.return_value = SavedDecklist(
            id=77, player_id=3, game=CardGame.MAGIC, name="Azorius", cards=cards
        )

        favorite = self.sut.get_public_profile(player_id=3).customization.favorite_decklist

        self.decklists_repo.get.assert_called_once_with(77, 3)
        self.assertEqual(
            (favorite.id, favorite.name, favorite.game, favorite.card_count),
            (77, "Azorius", CardGame.MAGIC, 28),
        )
        self.assertEqual([c.id for c in favorite.cards], ["c1", "c2", "c3", "c4"])

    def test_a_hidden_decklist_section_hides_the_favorite_and_does_not_read_it(self):
        """The player chose to hide it: null, and not even a read"""
        self._saved(favorite_decklist_id=77, showcases=_showcases(decklist=False))

        custom = self.sut.get_public_profile(player_id=3).customization

        self.assertIsNone(custom.favorite_decklist)
        self.decklists_repo.get.assert_not_called()

    def test_a_favorite_that_is_gone_is_null(self):
        """The decklist was deleted or is not the player's"""
        self._saved(favorite_decklist_id=77)
        self.decklists_repo.get.return_value = None

        self.assertIsNone(self.sut.get_public_profile(player_id=3).customization.favorite_decklist)

    def test_an_equipped_item_gone_inactive_reads_as_empty(self):
        """find_owned only answers the active ones"""
        self._saved()
        self.customization_repo.find_owned.return_value = [_possession(14, CustomizationKind.TITLE)]

        custom = self.sut.get_public_profile(player_id=3).customization

        self.assertIsNone(custom.equipped.frame)
        self.assertEqual(custom.equipped.emblems, [])
        self.assertIsNotNone(custom.equipped.title)


class TestMonthlyRanking(_PlayersServiceTestCase):
    """The chart of the profile: one series per slice the player is in"""

    def setUp(self):
        super().setUp()
        self.repo.get_by_id.return_value = PLAYER
        self.repo.list_positions.return_value = [
            PlayerGamePosition(game=None, position=4),
            PlayerGamePosition(game=CardGame.MAGIC, position=2),
        ]
        self.repo.list_monthly_ranking.side_effect = lambda player_id, game: (
            MAGIC_SERIES if game == CardGame.MAGIC else OVERALL_SERIES
        )
        self.registrations_repo.list_played_by_player.return_value = []
        self.registrations_repo.list_played_results_by_player.return_value = []
        self.achievements_repo.list_by_player.return_value = []

    def test_one_series_is_read_per_slice_the_player_is_in(self):
        """One statement per slice, and only for the slices the ranking lists
        the player in: a game they never scored at is never asked."""
        self.sut.get_public_profile(player_id=3)

        self.assertEqual(
            self.repo.list_monthly_ranking.call_args_list,
            [call(player_id=3, game=None), call(player_id=3, game=CardGame.MAGIC)],
        )

    def test_the_overall_series_is_all_and_each_game_is_keyed_by_it(self):
        """The overall slice is `all`, and every game the player has points
        in is a key of `games`, carrying the series the repository read."""
        profile = self.sut.get_public_profile(player_id=3)

        self.assertEqual(profile.monthly_ranking.all, OVERALL_SERIES)
        self.assertEqual(profile.monthly_ranking.games, {CardGame.MAGIC: MAGIC_SERIES})

    def test_a_player_on_zero_has_empty_series_and_no_query(self):
        """No slice, no series: `all` empty and no game, without a statement
        sent to find that out."""
        self.repo.list_positions.return_value = []

        profile = self.sut.get_public_profile(player_id=3)

        self.assertEqual(profile.monthly_ranking.all, [])
        self.assertEqual(profile.monthly_ranking.games, {})
        self.repo.list_monthly_ranking.assert_not_called()

    def test_the_points_curve_is_left_as_it_was(self):
        """The monthly series is beside the curve, not in place of it."""
        self.registrations_repo.list_played_results_by_player.return_value = [
            _result(starts_at=datetime(2026, 9, 30, 23, 30), placement=1, points=200)
        ]

        profile = self.sut.get_public_profile(player_id=3)

        self.assertEqual(
            [(entry.date.isoformat(), entry.total) for entry in profile.points_over_time],
            [("2026-09-30", 200)],
        )


class TestSearchByName(_PlayersServiceTestCase):
    """The magnifier in the navbar, which is how anybody finds a profile"""

    def setUp(self):
        super().setUp()
        self.repo.search_by_name.return_value = [
            PlayerSearchResult(player_id=2, name="Daniel Zieppe", score=800, position=1)
        ]

    def test_the_hits_come_from_the_repository_in_order(self):
        """Ordering belongs to the query: sorting again here would be a second
        rule to keep in step with the one the database already applies."""
        results = self.sut.search_by_name("dan")

        self.assertEqual([hit.player_id for hit in results], [2])
        self.assertEqual(results[0].position, 1)

    def test_the_search_is_capped(self):
        """It feeds a dropdown nobody scrolls, and the answer would otherwise
        grow with the platform instead of with what was typed."""
        self.sut.search_by_name("dan")

        self.repo.search_by_name.assert_called_once_with(
            term="dan", limit=PLAYER_SEARCH_SIZE
        )

    def test_nobody_found_is_an_empty_list(self):
        """A name nobody has is an answer, and the box prints "no results"
        from it rather than from an error."""
        self.repo.search_by_name.return_value = []

        self.assertEqual(self.sut.search_by_name("zzz"), [])

    def test_a_hit_carries_no_balance_and_no_contact_data(self):
        """The search answers without a login and the player row holds the
        e-mail, the phone and the coin balance next to the name. The model has
        no field for any of them, so nothing downstream can publish them."""
        hit = self.sut.search_by_name("dan")[0]

        self.assertNotIn("coins", hit.model_dump())
        self.assertNotIn("email", hit.model_dump())
        self.assertNotIn("phone", hit.model_dump())
