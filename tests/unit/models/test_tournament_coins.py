"""
@module: test_tournament_coins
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
    PLACEMENT_BASE_POINTS,
    scores_ranking_points,
)
from application.domain.models.tournament import Tournament
from application.domain.models.tournament_coins import (
    PARTICIPATION_BASE_COINS,
    PLACEMENT_BONUS_COINS,
    award_table,
    coins_for,
    participation_coins,
    placement_bonus_coins,
)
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
    """Build an open tournament of a given category."""
    starts_at = datetime_utils.now().replace(microsecond=0) + timedelta(days=2)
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


class TestParticipationCoins(TestCase):
    """What turning up is worth, which is the whole point of the currency"""

    def test_every_category_pays_its_weight(self):
        """The table the product was specified with, written out in full"""
        expected = {
            TournamentCategory.CASUAL: 5,
            TournamentCategory.PRE_RELEASE: 10,
            TournamentCategory.LEAGUE: 15,
            TournamentCategory.CUP: 20,
            TournamentCategory.REGIONAL: 30,
        }

        for category, coins in expected.items():
            with self.subTest(category=category):
                self.assertEqual(participation_coins(category), coins)

    def test_the_base_is_ten_coins(self):
        """A pre-release weighs 1.0, so it pays the base unchanged"""
        self.assertEqual(PARTICIPATION_BASE_COINS, 10)
        self.assertEqual(
            participation_coins(TournamentCategory.PRE_RELEASE),
            PARTICIPATION_BASE_COINS,
        )

    def test_a_regional_is_worth_six_casual_nights(self):
        """The weight is what keeps a season of casual games in its place"""
        self.assertEqual(
            participation_coins(TournamentCategory.REGIONAL),
            6 * participation_coins(TournamentCategory.CASUAL),
        )

    def test_every_category_pays_a_whole_coin(self):
        """Coins are integers, the same way money here is cents"""
        for category in TournamentCategory:
            with self.subTest(category=category):
                self.assertIsInstance(participation_coins(category), int)
                self.assertGreater(participation_coins(category), 0)

    def test_an_unknown_category_is_a_bug_and_not_an_input(self):
        """A category that is not in the table cannot be priced silently"""
        with self.assertRaises(KeyError):
            participation_coins("blitz")


class TestPlacementBonusCoins(TestCase):
    """The flat bonus the podium takes home on top of participation"""

    def test_the_bonus_pays_the_top_five(self):
        """The table the product was specified with"""
        self.assertEqual(PLACEMENT_BONUS_COINS, {1: 25, 2: 15, 3: 10, 4: 5, 5: 3})

    def test_it_rewards_exactly_the_places_the_ranking_pays(self):
        """A bonus for a sixth place would be unreachable: no such placement"""
        self.assertEqual(set(PLACEMENT_BONUS_COINS), set(PLACEMENT_BASE_POINTS))

    def test_each_place_is_worth_less_than_the_one_above_it(self):
        """A podium that paid the runner-up more would be a bug, not a scale"""
        bonuses = [PLACEMENT_BONUS_COINS[place] for place in sorted(PLACEMENT_BONUS_COINS)]

        self.assertEqual(bonuses, sorted(bonuses, reverse=True))

    def test_nobody_who_did_not_place_takes_a_bonus(self):
        """Most of the field finishes outside the top five"""
        self.assertEqual(placement_bonus_coins(None), 0)

    def test_a_placement_outside_the_table_takes_no_bonus(self):
        """Defence in depth: the standings are validated before they get here"""
        self.assertEqual(placement_bonus_coins(6), 0)


class TestCoinsFor(TestCase):
    """What one player takes home, which is the number that gets written"""

    def test_a_player_who_placed_takes_participation_and_the_bonus(self):
        """First place in a cup is 20 for playing plus 25 for winning"""
        self.assertEqual(coins_for(TournamentCategory.CUP, 1), 45)

    def test_a_player_who_did_not_place_takes_participation_alone(self):
        """Finishing last is still a night spent playing"""
        self.assertEqual(coins_for(TournamentCategory.CUP), 20)
        self.assertEqual(coins_for(TournamentCategory.CUP, None), 20)

    def test_the_whole_table_of_a_cup(self):
        """One place, one number, so the e2e can be read against it"""
        self.assertEqual(
            [coins_for(TournamentCategory.CUP, place) for place in range(1, 6)],
            [45, 35, 30, 25, 23],
        )

    def test_the_bonus_does_not_scale_with_the_category(self):
        """Winning is worth the same 25 everywhere; playing is what differs"""
        for category in TournamentCategory:
            with self.subTest(category=category):
                self.assertEqual(
                    coins_for(category, 1) - participation_coins(category),
                    PLACEMENT_BONUS_COINS[1],
                )

    def test_a_casual_winner_is_worth_less_than_a_regional_participant(self):
        """The category is what the economy is really weighted on"""
        self.assertLess(
            coins_for(TournamentCategory.CASUAL, 1),
            coins_for(TournamentCategory.REGIONAL, 1),
        )


class TestCoinsShareTheRankingFloor(TestCase):
    """The floor is one rule, read from one place by both economies"""

    def test_a_tournament_below_the_floor_pays_no_points_and_so_no_coins(self):
        """Four players in a cup mint nothing: that is the same single check"""
        self.assertFalse(scores_ranking_points(TournamentCategory.CUP, 4))

    def test_the_floor_is_reached_at_five_players(self):
        """At the floor the category pays in full, points and coins alike"""
        self.assertTrue(scores_ranking_points(TournamentCategory.CUP, 5))

    def test_casual_has_no_floor(self):
        """It already pays the least, and it is the category for a weeknight"""
        self.assertTrue(scores_ranking_points(TournamentCategory.CASUAL, 2))


class TestAwardTable(TestCase):
    """What the registration screen reads: one row per place, both economies"""

    def test_a_row_carries_the_points_and_the_coins_of_its_place(self):
        """One row is what the screen draws, so one row has to say both"""
        first = award_table(TournamentCategory.CUP)[0]

        self.assertEqual(first.placement, 1)
        self.assertEqual(first.points, 200)
        self.assertEqual(first.coins, 45)

    def test_the_table_is_still_read_first_place_first(self):
        """The order the response hands it over in, and the screen shows"""
        table = award_table(TournamentCategory.CUP)

        self.assertEqual([entry.placement for entry in table], [1, 2, 3, 4, 5])

    def test_every_category_pays_its_own_coins_per_place(self):
        """The weight multiplies participation while the bonus stays flat.

        Written out per category instead of recomputed, so a change to either
        table fails here instead of travelling to the screen unnoticed.
        """
        expected = {
            TournamentCategory.CASUAL: [30, 20, 15, 10, 8],
            TournamentCategory.PRE_RELEASE: [35, 25, 20, 15, 13],
            TournamentCategory.LEAGUE: [40, 30, 25, 20, 18],
            TournamentCategory.CUP: [45, 35, 30, 25, 23],
            TournamentCategory.REGIONAL: [55, 45, 40, 35, 33],
        }

        for category, coins in expected.items():
            with self.subTest(category=category):
                self.assertEqual(
                    [entry.coins for entry in award_table(category)], coins
                )

    def test_two_categories_differ_by_the_participation_alone(self):
        """The bonus is flat, so the gap between two rows is the weight"""
        cup = award_table(TournamentCategory.CUP)
        regional = award_table(TournamentCategory.REGIONAL)
        gap = participation_coins(TournamentCategory.REGIONAL) - participation_coins(
            TournamentCategory.CUP
        )

        for place, (in_cup, in_regional) in enumerate(zip(cup, regional), start=1):
            with self.subTest(placement=place):
                self.assertEqual(in_regional.coins - in_cup.coins, gap)

    def test_there_is_no_sixth_row_to_read_a_bonus_from(self):
        """A sixth place has no bonus line, which is why the table stops at five"""
        table = award_table(TournamentCategory.REGIONAL)

        self.assertEqual(len(table), 5)
        self.assertNotIn(6, [entry.placement for entry in table])

    def test_the_sixth_place_is_paid_the_participation_and_nothing_else(self):
        """The table says nothing about them, so the screen must say this.

        The row they would read does not exist, and the coins they actually
        bank are the participation of the category.
        """
        self.assertEqual(
            coins_for(TournamentCategory.REGIONAL, 6),
            participation_coins(TournamentCategory.REGIONAL),
        )


class TestTournamentAwards(TestCase):
    """What the tournament itself answers, which is what the mapper reads"""

    def test_the_tournament_derives_its_award_table_from_its_category(self):
        """Nothing about it is stored, so the listing carries it for free"""
        tournament = _tournament(category=TournamentCategory.LEAGUE)

        self.assertEqual(
            tournament.ranking_points(), award_table(TournamentCategory.LEAGUE)
        )

    def test_the_participation_coins_follow_the_category(self):
        """Turning up to a regional is worth six casual nights.

        The screen reads this number next to the table, because a player
        outside the top five would otherwise be told they get nothing.
        """
        expected = {
            TournamentCategory.CASUAL: 5,
            TournamentCategory.PRE_RELEASE: 10,
            TournamentCategory.LEAGUE: 15,
            TournamentCategory.CUP: 20,
            TournamentCategory.REGIONAL: 30,
        }

        for category, coins in expected.items():
            with self.subTest(category=category):
                self.assertEqual(
                    _tournament(category=category).participation_coins(), coins
                )

    def test_the_participation_is_inside_every_row_of_the_table(self):
        """Otherwise the screen would add it twice and promise too much.

        The coins of a place are the whole award, so the bonus is the row
        minus the participation and never the other way round.
        """
        tournament = _tournament(category=TournamentCategory.CUP)

        for entry in tournament.ranking_points():
            with self.subTest(placement=entry.placement):
                self.assertEqual(
                    entry.coins - tournament.participation_coins(),
                    PLACEMENT_BONUS_COINS[entry.placement],
                )

    def test_the_floor_is_reported_next_to_the_awards(self):
        """Neither number is a promise below the turnout floor.

        The tournament already answers the floor, and that is the field a
        screen has to read before it tells anyone what they will be paid.
        """
        tournament = _tournament(category=TournamentCategory.CUP)

        self.assertEqual(tournament.min_players_to_score(), 5)
        self.assertFalse(
            scores_ranking_points(
                tournament.category, tournament.min_players_to_score() - 1
            )
        )
