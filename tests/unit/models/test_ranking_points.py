"""
@module: test_ranking_points
"""

from datetime import timedelta
from unittest import TestCase

from application.domain.enums.card_game import CardGame
from application.domain.enums.tournament_category import TournamentCategory
from application.domain.enums.tournament_status import TournamentStatus
from application.domain.enums.tournament_structure import TournamentStructure
from application.domain.models.address import Address
from application.domain.models.company import Company
from application.domain.models.ranking_points import (
    MAX_PLACEMENT,
    MIN_PLACEMENT,
    PLACEMENT_BASE_POINTS,
    points_for,
)
from application.domain.models.tournament_coins import award_table
from application.domain.models.tournament import Tournament
from utils import datetime_utils

COMPANY = Company(
    id=10,
    organizer_id=7,
    name="Loja Ferro",
    cnpj="12345678000199",
    address=Address(
        street="Av Ipiranga 100", city="Porto Alegre", state="RS", zip_code="90160091"
    ),
)


def _tournament(**overrides) -> Tournament:
    """Build a tournament that already happened."""
    starts_at = datetime_utils.now().replace(microsecond=0) - timedelta(days=2)
    data = {
        "id": 30,
        "company": COMPANY,
        "name": "Cup do Bairro",
        "game": CardGame.YUGIOH,
        "category": TournamentCategory.CUP,
        "structure": TournamentStructure.SWISS,
        "max_players": 32,
        "starts_at": starts_at,
        "ends_at": starts_at + timedelta(hours=6),
        "registration_closes_at": starts_at - timedelta(days=1),
        "status": TournamentStatus.OPEN,
    }
    data.update(overrides)
    return Tournament(**data)


class TestRankingPoints(TestCase):
    """What a placement is worth, which is what the whole ranking rests on"""

    def test_the_base_pays_the_top_five(self):
        """A sixth place has nowhere to come from"""
        self.assertEqual(PLACEMENT_BASE_POINTS, {1: 100, 2: 70, 3: 50, 4: 35, 5: 25})
        self.assertEqual((MIN_PLACEMENT, MAX_PLACEMENT), (1, 5))

    def test_the_category_multiplies_the_base(self):
        """The two examples the rule is written with"""
        self.assertEqual(points_for(TournamentCategory.CUP, 1), 200)
        self.assertEqual(points_for(TournamentCategory.REGIONAL, 5), 75)

    def test_a_regional_is_worth_three_times_the_base(self):
        """Weight 3.0 lands on whole points at every placement"""
        self.assertEqual(
            [points_for(TournamentCategory.REGIONAL, p) for p in range(1, 6)],
            [300, 210, 150, 105, 75],
        )

    def test_a_pre_release_is_the_base_itself(self):
        """Weight 1.0 changes nothing, which is what makes it the reference"""
        self.assertEqual(
            [points_for(TournamentCategory.PRE_RELEASE, p) for p in range(1, 6)],
            [100, 70, 50, 35, 25],
        )

    def test_half_points_round_up(self):
        """52.5 is 53 and 37.5 is 38: "round" cannot mean two things at once"""
        self.assertEqual(points_for(TournamentCategory.LEAGUE, 4), 53)
        self.assertEqual(points_for(TournamentCategory.LEAGUE, 5), 38)

    def test_a_casual_night_is_worth_half(self):
        """Weight 0.5, halves included: 17.5 is 18 and 12.5 is 13"""
        self.assertEqual(
            [points_for(TournamentCategory.CASUAL, p) for p in range(1, 6)],
            [50, 35, 25, 18, 13],
        )

    def test_every_category_pays_something_at_every_placement(self):
        """No weight may round a placement down to nothing"""
        for category in TournamentCategory:
            for placement in PLACEMENT_BASE_POINTS:
                with self.subTest(category=category, placement=placement):
                    self.assertGreater(points_for(category, placement), 0)

    def test_the_points_fall_as_the_placement_grows(self):
        """Finishing higher can never be worth less"""
        for category in TournamentCategory:
            points = [points_for(category, p) for p in range(1, 6)]

            with self.subTest(category=category):
                self.assertEqual(points, sorted(points, reverse=True))

    def test_an_unknown_placement_is_a_bug(self):
        """Nothing outside the top five reaches here: the service refuses it first"""
        with self.assertRaises(KeyError):
            points_for(TournamentCategory.CUP, 6)

    def test_the_table_is_read_first_place_first(self):
        """The order the response and the screen both show it in"""
        table = award_table(TournamentCategory.CUP)

        self.assertEqual([entry.placement for entry in table], [1, 2, 3, 4, 5])
        self.assertEqual([entry.points for entry in table], [200, 140, 100, 70, 50])

    def test_the_tournament_derives_its_own_table(self):
        """The category decides, and nothing about it is stored"""
        tournament = _tournament(category=TournamentCategory.REGIONAL)

        self.assertEqual(
            tournament.ranking_points(), award_table(TournamentCategory.REGIONAL)
        )


class TestTournamentCanBeCancelled(TestCase):
    """When the organizer can still call the tournament off"""

    def test_a_running_tournament_cannot_be_cancelled(self):
        """The players are in the store: what is left is to record the result.

        The stored status is still `open` while a tournament is being played,
        so a check on the column alone would let this through.
        """
        self.assertFalse(_tournament().can_be_cancelled())

    def test_a_tournament_that_already_ended_cannot_be_cancelled(self):
        """Nothing to call off once the end date has passed"""
        starts_at = datetime_utils.now() - timedelta(days=3)
        over = _tournament(
            starts_at=starts_at,
            ends_at=starts_at + timedelta(hours=6),
            registration_closes_at=starts_at - timedelta(days=1),
        )

        self.assertFalse(over.can_be_cancelled())

    def test_a_tournament_still_ahead_can_be_cancelled(self):
        """Calling it off the night before is what the refund exists for"""
        starts_at = datetime_utils.now() + timedelta(days=2)
        ahead = _tournament(
            starts_at=starts_at,
            ends_at=starts_at + timedelta(hours=6),
            registration_closes_at=starts_at - timedelta(days=1),
        )

        self.assertTrue(ahead.can_be_cancelled())

    def test_closed_registrations_still_cancel(self):
        """Registrations shut is not the same as the tournament having happened"""
        starts_at = datetime_utils.now() + timedelta(hours=5)
        closed = _tournament(
            starts_at=starts_at,
            ends_at=starts_at + timedelta(hours=6),
            registration_closes_at=datetime_utils.now() - timedelta(hours=1),
        )

        self.assertEqual(closed.effective_status(), TournamentStatus.CLOSED)
        self.assertTrue(closed.can_be_cancelled())

    def test_a_draft_cancels(self):
        """A draft never reached anybody, and goes away cleanly"""
        starts_at = datetime_utils.now() + timedelta(days=2)
        draft = _tournament(
            status=TournamentStatus.DRAFT,
            starts_at=starts_at,
            ends_at=starts_at + timedelta(hours=6),
            registration_closes_at=starts_at - timedelta(days=1),
        )

        self.assertTrue(draft.can_be_cancelled())

    def test_an_already_cancelled_tournament_does_not_cancel_twice(self):
        """Nothing left to refund"""
        self.assertFalse(
            _tournament(status=TournamentStatus.CANCELLED).can_be_cancelled()
        )

    def test_a_finished_tournament_does_not_cancel(self):
        """The points were already paid"""
        self.assertFalse(
            _tournament(status=TournamentStatus.FINISHED).can_be_cancelled()
        )

    def test_cancelling_and_finishing_never_both_apply(self):
        """One door opens exactly as the other closes.

        The two rules read the same clock from opposite sides, so a tournament
        is either still callable off or already recordable, never both and
        never neither while the column stays open.
        """
        now = datetime_utils.now()
        momentos = [
            now + timedelta(days=2),
            now + timedelta(hours=5),
            now - timedelta(hours=1),
            now - timedelta(days=3),
        ]

        for starts_at in momentos:
            with self.subTest(starts_at=starts_at):
                t = _tournament(
                    starts_at=starts_at,
                    ends_at=starts_at + timedelta(hours=6),
                    registration_closes_at=starts_at - timedelta(days=1),
                )

                self.assertNotEqual(t.can_be_cancelled(), t.can_be_finished())


class TestTournamentCanBeFinished(TestCase):
    """When the organizer is allowed to type the standings in"""

    def test_a_running_tournament_can_be_finished(self):
        """The usual case: the event is on and the standings are known"""
        self.assertTrue(_tournament().can_be_finished())

    def test_a_tournament_whose_dates_passed_can_still_be_finished(self):
        """The standings are typed the next day, not between rounds.

        And the tournament reads `closed` while they are not typed, never
        `finished`: nobody closed it, so the points it owes are still unpaid
        and the door to recording them is exactly what has to stay open.
        """
        ended = datetime_utils.now() - timedelta(days=5)
        tournament = _tournament(
            starts_at=ended, ends_at=ended + timedelta(hours=6)
        )

        self.assertEqual(tournament.effective_status(), TournamentStatus.CLOSED)
        self.assertTrue(tournament.can_be_finished())

    def test_a_started_tournament_can_be_finished(self):
        """The ordinary path now: the organizer started it, so it is being
        played and its standings are the next thing to type. The column says
        so on its own, with no date to read."""
        starts_at = datetime_utils.now() + timedelta(days=4)
        tournament = _tournament(
            status=TournamentStatus.IN_PROGRESS,
            starts_at=starts_at,
            ends_at=starts_at + timedelta(hours=6),
            registration_closes_at=starts_at - timedelta(days=1),
        )

        self.assertTrue(tournament.can_be_finished())
        self.assertFalse(tournament.can_be_cancelled())

    def test_a_draft_has_no_standings(self):
        """Nobody played it, so there is nothing to type"""
        self.assertFalse(_tournament(status=TournamentStatus.DRAFT).can_be_finished())

    def test_an_open_tournament_has_no_standings_yet(self):
        """Registrations are open and the first round has not been played"""
        starts_at = datetime_utils.now() + timedelta(days=10)
        tournament = _tournament(
            starts_at=starts_at,
            ends_at=starts_at + timedelta(hours=6),
            registration_closes_at=starts_at - timedelta(days=1),
        )

        self.assertEqual(tournament.effective_status(), TournamentStatus.OPEN)
        self.assertFalse(tournament.can_be_finished())

    def test_closed_registrations_are_not_a_played_tournament(self):
        """The deadline passed but the tournament has not started"""
        starts_at = datetime_utils.now() + timedelta(hours=2)
        tournament = _tournament(
            starts_at=starts_at,
            ends_at=starts_at + timedelta(hours=6),
            registration_closes_at=datetime_utils.now() - timedelta(hours=1),
        )

        self.assertEqual(tournament.effective_status(), TournamentStatus.CLOSED)
        self.assertFalse(tournament.can_be_finished())

    def test_an_already_finished_tournament_is_done(self):
        """The points were paid once, and the column is what says so"""
        self.assertFalse(
            _tournament(status=TournamentStatus.FINISHED).can_be_finished()
        )

    def test_a_cancelled_tournament_never_happened(self):
        """Cancelling refunds everybody, so there are no standings to pay"""
        self.assertFalse(
            _tournament(status=TournamentStatus.CANCELLED).can_be_finished()
        )

class TestTournamentIsEditable(TestCase):
    """Which tournaments the organizer can still change

    It reads the stored column and nothing else, and the list grew by one
    status with the start: a running tournament used to carry `open` there,
    so it was editable, and it has to stay editable now that it carries
    `in_progress` instead. Otherwise pressing start would quietly take away
    the ability to fix a typo in the description halfway through the day.
    """

    def test_a_draft_is_editable(self):
        """It was never published, so nothing about it is a promise yet"""
        self.assertTrue(_tournament(status=TournamentStatus.DRAFT).is_editable())

    def test_an_open_tournament_is_editable(self):
        """Players are signing up and the organizer can still fix details"""
        self.assertTrue(_tournament(status=TournamentStatus.OPEN).is_editable())

    def test_a_started_tournament_is_still_editable(self):
        """The description of the afternoon can be fixed during it, which is
        what the stored `open` used to allow for exactly this tournament"""
        self.assertTrue(_tournament(status=TournamentStatus.IN_PROGRESS).is_editable())

    def test_a_finished_tournament_is_not_editable(self):
        """The points are paid and the record is history"""
        self.assertFalse(_tournament(status=TournamentStatus.FINISHED).is_editable())

    def test_a_cancelled_tournament_is_not_editable(self):
        """It never happened, and editing it would not change that"""
        self.assertFalse(_tournament(status=TournamentStatus.CANCELLED).is_editable())
