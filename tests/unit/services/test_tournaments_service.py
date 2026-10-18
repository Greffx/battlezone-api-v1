"""
@module: test_tournaments_service
"""

from datetime import datetime, timedelta
from unittest import TestCase
from unittest.mock import MagicMock

from application.domain.enums.card_game import CardGame
from application.domain.enums.prize_kind import PrizeKind
from application.domain.enums.subscription_status import SubscriptionStatus
from application.domain.enums.tournament_category import TournamentCategory
from application.domain.enums.tournament_status import TournamentStatus
from application.domain.enums.tournament_structure import TournamentStructure
from application.domain.models.address import Address
from application.domain.models.company import Company
from application.domain.enums.registration_status import RegistrationStatus
from application.domain.models.organizer import Organizer
from application.domain.models.plan import Plan
from application.domain.models.player import Player
from application.domain.models.registration import Registration
from application.domain.models.registration_placement import RegistrationPlacement
from application.domain.models.subscription import Subscription
from application.domain.models.tournament import Tournament
from application.domain.models.tournament_prize import TournamentPrize
from application.services.tournaments_service import TournamentsService
from utils import datetime_utils
from utils.exceptions.common_exceptions import (
    ConflictException,
    ForbiddenException,
    NotFoundException,
    TournamentException,
)

ORGANIZER_ID = 7
OTHER_ORGANIZER_ID = 99
ORGANIZER = Organizer(id=ORGANIZER_ID, user_id=1, name="Matheus", email="matheus@example.com")
ADDRESS = Address(id=3, street="Av Ipiranga 100", city="Porto Alegre", state="RS",
                  zip_code="90160091")


def _company(**overrides) -> Company:
    """Build a company owned by the logged-in organizer."""
    data = {
        "id": 10,
        "organizer_id": ORGANIZER_ID,
        "name": "Loja Ferro",
        "cnpj": "12345678000199",
        "active": True,
        "address": ADDRESS,
    }
    data.update(overrides)
    return Company(**data)


def _schedule(days_ahead: int = 10) -> dict:
    """Build a consistent schedule in the future."""
    starts_at = datetime_utils.now().replace(microsecond=0) + timedelta(days=days_ahead)
    return {
        "starts_at": starts_at,
        "ends_at": starts_at + timedelta(hours=6),
        "registration_closes_at": starts_at - timedelta(days=1),
    }


def _tournament(**overrides) -> Tournament:
    """Build a tournament of the logged-in organizer."""
    data = {
        "id": 30,
        "company": _company(),
        "name": "Cup do Bairro",
        "game": CardGame.YUGIOH,
        "category": TournamentCategory.CUP,
        "structure": TournamentStructure.SWISS_TOP_CUT,
        "rounds": 5,
        "top_cut": 8,
        "max_players": 32,
        "entry_fee": 4000,
        "status": TournamentStatus.DRAFT,
        **_schedule(),
    }
    data.update(overrides)
    return Tournament(**data)


def _create_kwargs(**overrides) -> dict:
    """Build the arguments of a valid create_tournament call."""
    data = {
        "company_id": 10,
        "name": "Cup do Bairro",
        "game": CardGame.YUGIOH,
        "category": TournamentCategory.CUP,
        "structure": TournamentStructure.SWISS_TOP_CUT,
        "rounds": 5,
        "top_cut": 8,
        "max_players": 32,
        "entry_fee": 4000,
        **_schedule(),
    }
    data.update(overrides)
    return data


def _money(placement: int, amount_cents: int) -> TournamentPrize:
    """Build a prize paid in money."""
    return TournamentPrize(
        placement=placement, kind=PrizeKind.MONEY, amount_cents=amount_cents
    )


def _product(placement: int, description: str) -> TournamentPrize:
    """Build a prize handed over as a product."""
    return TournamentPrize(
        placement=placement, kind=PrizeKind.PRODUCT, description=description
    )


def _subscription(status: SubscriptionStatus = SubscriptionStatus.ACTIVE) -> Subscription:
    """Build a subscription of the logged-in organizer."""
    now = datetime_utils.now()
    return Subscription(
        id=1,
        organizer=ORGANIZER,
        plan=Plan(id=1, name="Normal", price=4990, billing_period="monthly"),
        status=status,
        started_at=now,
        expires_at=now + timedelta(days=30),
        created_at=now,
    )


def _played_schedule(hours_ago: int = 1) -> dict:
    """Build the schedule of a tournament that is being played right now."""
    starts_at = datetime_utils.now().replace(microsecond=0) - timedelta(hours=hours_ago)
    return {
        "starts_at": starts_at,
        "ends_at": starts_at + timedelta(hours=6),
        "registration_closes_at": starts_at - timedelta(days=1),
    }


def _played(**overrides) -> Tournament:
    """Build a published tournament whose first round is already behind it."""
    data = {"status": TournamentStatus.OPEN, **_played_schedule()}
    data.update(overrides)
    return _tournament(**data)


def _registration(registration_id: int, player_id: int, **overrides) -> Registration:
    """Build a registration of the tournament being finished."""
    data = {
        "id": registration_id,
        "player": Player(id=player_id, user_id=player_id, name=f"Jogador {player_id}"),
        "tournament_id": 30,
        "status": RegistrationStatus.CONFIRMED,
        "registered_at": datetime_utils.now(),
    }
    data.update(overrides)
    return Registration(**data)


class TestTournamentsService(TestCase):
    """Test TournamentsService class"""

    def setUp(self):
        self.repo = MagicMock()
        self.companies_service = MagicMock()
        self.subscriptions_service = MagicMock()
        self.registrations_repo = MagicMock()

        self.companies_service.has_active_company.return_value = True
        self.companies_service.require_own_company.return_value = _company()
        self.subscriptions_service.get_subscription_by_organizer_id.return_value = (
            _subscription()
        )
        self.repo.create.side_effect = lambda tournament: tournament
        self.repo.update.side_effect = lambda tournament: tournament
        self.repo.finish.side_effect = lambda tournament_id, awards: _tournament(
            status=TournamentStatus.FINISHED
        )
        self.registrations_repo.list_by_tournament.return_value = []

        self.sut = TournamentsService(
            repo=self.repo,
            companies_service=self.companies_service,
            subscriptions_service=self.subscriptions_service,
            registrations_repo=self.registrations_repo,
        )

    def test_create_tournament_starts_as_draft(self):
        """A new tournament is a hidden draft of the chosen company"""
        result = self.sut.create_tournament(ORGANIZER, **_create_kwargs())

        self.assertEqual(result.status, TournamentStatus.DRAFT)
        self.assertEqual(result.company.id, 10)
        self.companies_service.require_own_company.assert_called_once_with(
            organizer=ORGANIZER, company_id=10
        )
        self.repo.create.assert_called_once()

    def test_create_tournament_on_deactivated_company(self):
        """A deactivated store cannot host new tournaments"""
        self.companies_service.require_own_company.return_value = _company(active=False)

        with self.assertRaises(ConflictException):
            self.sut.create_tournament(ORGANIZER, **_create_kwargs())

        self.repo.create.assert_not_called()

    def test_create_tournament_without_any_company(self):
        """An organizer with no active store is told to register one"""
        self.companies_service.has_active_company.return_value = False

        with self.assertRaises(ConflictException):
            self.sut.create_tournament(ORGANIZER, **_create_kwargs())

        self.companies_service.require_own_company.assert_not_called()
        self.repo.create.assert_not_called()

    def test_create_tournament_with_company_of_another_organizer(self):
        """The ownership check of the company service answers 404"""
        self.companies_service.require_own_company.side_effect = NotFoundException("Company not found.")

        with self.assertRaises(NotFoundException):
            self.sut.create_tournament(ORGANIZER, **_create_kwargs())

    def test_create_tournament_with_inactive_subscription(self):
        """An expired subscription blocks creation"""
        self.subscriptions_service.get_subscription_by_organizer_id.return_value = (
            _subscription(SubscriptionStatus.EXPIRED)
        )

        with self.assertRaises(ForbiddenException):
            self.sut.create_tournament(ORGANIZER, **_create_kwargs())

        self.repo.create.assert_not_called()

    def test_create_tournament_in_the_past(self):
        """A tournament cannot start before now"""
        with self.assertRaises(TournamentException):
            self.sut.create_tournament(ORGANIZER, **_create_kwargs(**_schedule(days_ahead=-1)))

    def test_create_tournament_ending_before_start(self):
        """The end must come after the start"""
        schedule = _schedule()
        schedule["ends_at"] = schedule["starts_at"] - timedelta(hours=1)

        with self.assertRaises(TournamentException):
            self.sut.create_tournament(ORGANIZER, **_create_kwargs(**schedule))

    def test_create_tournament_registration_after_start(self):
        """Registrations must close before the tournament starts"""
        schedule = _schedule()
        schedule["registration_closes_at"] = schedule["starts_at"] + timedelta(hours=1)

        with self.assertRaises(TournamentException):
            self.sut.create_tournament(ORGANIZER, **_create_kwargs(**schedule))

    def test_create_swiss_top_cut_without_top_cut(self):
        """Swiss with top cut needs the cut size"""
        with self.assertRaises(TournamentException):
            self.sut.create_tournament(ORGANIZER, **_create_kwargs(top_cut=None))

    def test_create_top_cut_that_is_not_a_bracket_size(self):
        """The top cut has to fill an elimination bracket"""
        with self.assertRaises(TournamentException):
            self.sut.create_tournament(ORGANIZER, **_create_kwargs(top_cut=6))

    def test_create_top_cut_as_large_as_the_player_limit(self):
        """A cut with every player is no cut"""
        with self.assertRaises(TournamentException):
            self.sut.create_tournament(ORGANIZER, **_create_kwargs(top_cut=8, max_players=8))

    def test_create_swiss_with_top_cut_is_refused(self):
        """Plain swiss has no elimination phase"""
        with self.assertRaises(TournamentException):
            self.sut.create_tournament(
                ORGANIZER, **_create_kwargs(structure=TournamentStructure.SWISS, top_cut=8)
            )

    def test_create_round_robin_with_an_even_field(self):
        """Everyone meets the other n-1 players"""
        tournament = self.sut.create_tournament(
            ORGANIZER,
            **_create_kwargs(
                structure=TournamentStructure.ROUND_ROBIN,
                top_cut=None,
                max_players=8,
                rounds=7,
            ),
        )

        self.assertEqual(tournament.rounds, 7)

    def test_create_round_robin_with_an_odd_field(self):
        """An odd field needs one extra round so the bye rotates"""
        tournament = self.sut.create_tournament(
            ORGANIZER,
            **_create_kwargs(
                structure=TournamentStructure.ROUND_ROBIN,
                top_cut=None,
                max_players=7,
                rounds=7,
            ),
        )

        self.assertEqual(tournament.rounds, 7)

    def test_create_round_robin_with_too_few_rounds(self):
        """Stopping early means somebody never played somebody"""
        with self.assertRaises(TournamentException):
            self.sut.create_tournament(
                ORGANIZER,
                **_create_kwargs(
                    structure=TournamentStructure.ROUND_ROBIN,
                    top_cut=None,
                    max_players=8,
                    rounds=4,
                ),
            )

    def test_create_round_robin_without_rounds(self):
        """Leaving the rounds open is allowed, the organizer fills it later"""
        tournament = self.sut.create_tournament(
            ORGANIZER,
            **_create_kwargs(
                structure=TournamentStructure.ROUND_ROBIN,
                top_cut=None,
                max_players=8,
                rounds=None,
            ),
        )

        self.assertIsNone(tournament.rounds)

    def test_create_cup_requiring_a_decklist(self):
        """A cup is competitive, so it can ask players for the list"""
        tournament = self.sut.create_tournament(
            ORGANIZER, **_create_kwargs(requires_decklist=True)
        )

        self.assertTrue(tournament.requires_decklist)

    def test_create_regional_requiring_a_decklist(self):
        """A regional can ask players for the list too"""
        tournament = self.sut.create_tournament(
            ORGANIZER,
            **_create_kwargs(category=TournamentCategory.REGIONAL, requires_decklist=True),
        )

        self.assertTrue(tournament.requires_decklist)

    def test_create_casual_requiring_a_decklist_is_refused(self):
        """A casual night cannot demand a decklist, and the message says who can"""
        with self.assertRaises(TournamentException) as context:
            self.sut.create_tournament(
                ORGANIZER,
                **_create_kwargs(category=TournamentCategory.CASUAL, requires_decklist=True),
            )

        self.assertIn("cup", str(context.exception))
        self.assertIn("regional", str(context.exception))
        self.repo.create.assert_not_called()

    def test_create_casual_without_a_decklist(self):
        """The categories that cannot demand a list are still free to run"""
        tournament = self.sut.create_tournament(
            ORGANIZER, **_create_kwargs(category=TournamentCategory.CASUAL)
        )

        self.assertFalse(tournament.requires_decklist)

    def test_create_league_requiring_a_decklist_is_refused(self):
        """Leagues and pre releases are refused by the same rule"""
        for category in (TournamentCategory.LEAGUE, TournamentCategory.PRE_RELEASE):
            with self.subTest(category=category), self.assertRaises(TournamentException):
                self.sut.create_tournament(
                    ORGANIZER, **_create_kwargs(category=category, requires_decklist=True)
                )

    def test_list_open_turns_the_page_into_an_offset(self):
        """Page 3 of 20 skips the first 40 tournaments"""
        self.repo.list_open.return_value = []

        self.sut.list_open(game=CardGame.MAGIC, city="Porto Alegre", page=3, page_size=20)

        kwargs = self.repo.list_open.call_args.kwargs
        self.assertEqual(kwargs["offset"], 40)
        self.assertEqual(kwargs["limit"], 20)
        self.assertEqual(kwargs["game"], CardGame.MAGIC)

    def test_list_open_forwards_the_position_and_the_radius(self):
        """What the player shared reaches the query that measures distances"""
        self.repo.list_open.return_value = []

        self.sut.list_open(latitude=-30.0165494, longitude=-51.1106630, radius_km=10)

        kwargs = self.repo.list_open.call_args.kwargs
        self.assertEqual(kwargs["latitude"], -30.0165494)
        self.assertEqual(kwargs["longitude"], -51.1106630)
        self.assertEqual(kwargs["radius_km"], 10)

    def test_list_open_without_a_position_asks_for_no_distance(self):
        """The plain listing sends nothing to measure from and no radius"""
        self.repo.list_open.return_value = []

        self.sut.list_open(city="Porto Alegre")

        kwargs = self.repo.list_open.call_args.kwargs
        self.assertIsNone(kwargs["latitude"])
        self.assertIsNone(kwargs["longitude"])
        self.assertIsNone(kwargs["radius_km"])

    def test_list_open_answers_with_the_distance_the_query_measured(self):
        """The distance travels on the tournament, like the occupied seats"""
        self.repo.list_open.return_value = [_tournament(distance_km=1.5657537966966995)]

        result = self.sut.list_open(latitude=-30.0165494, longitude=-51.1106630)

        self.assertEqual(result[0].distance_km, 1.5657537966966995)

    def test_get_open_returns_open_tournament(self):
        """Players see a tournament open for registration"""
        self.repo.get_by_id.return_value = _tournament(status=TournamentStatus.OPEN)

        result = self.sut.get_open(tournament_id=30)

        self.assertEqual(result.id, 30)

    def test_get_open_hides_drafts(self):
        """A draft reads as missing to players"""
        self.repo.get_by_id.return_value = _tournament(status=TournamentStatus.DRAFT)

        with self.assertRaises(NotFoundException):
            self.sut.get_open(tournament_id=30)

    def test_get_open_hides_closed_registration(self):
        """Once the deadline passes, players no longer see the tournament"""
        schedule = _schedule()
        schedule["registration_closes_at"] = datetime_utils.now() - timedelta(minutes=1)
        self.repo.get_by_id.return_value = _tournament(status=TournamentStatus.OPEN, **schedule)

        with self.assertRaises(NotFoundException):
            self.sut.get_open(tournament_id=30)

    def test_get_open_hides_tournament_of_deactivated_company(self):
        """A deactivated store takes its tournaments out of the player screens"""
        self.repo.get_by_id.return_value = _tournament(
            status=TournamentStatus.OPEN, company=_company(active=False)
        )

        with self.assertRaises(NotFoundException):
            self.sut.get_open(tournament_id=30)

    def test_list_my_tournaments_uses_the_logged_organizer(self):
        """Listing never leaks tournaments of other organizers"""
        self.repo.list_by_organizer.return_value = [_tournament()]

        result = self.sut.list_my_tournaments(ORGANIZER, company_id=10)

        self.assertEqual(len(result), 1)
        self.repo.list_by_organizer.assert_called_once_with(
            organizer_id=ORGANIZER_ID, company_id=10
        )

    def test_get_my_tournament_of_another_organizer(self):
        """A tournament of someone else reads as missing"""
        self.repo.get_by_id.return_value = _tournament(
            company=_company(organizer_id=OTHER_ORGANIZER_ID)
        )

        with self.assertRaises(NotFoundException):
            self.sut.get_my_tournament(ORGANIZER, tournament_id=30)

    def test_tournament_of_another_organizer_cannot_be_changed(self):
        """Editing, publishing or cancelling someone else's tournament reads as missing"""
        self.repo.get_by_id.return_value = _tournament(
            company=_company(organizer_id=OTHER_ORGANIZER_ID)
        )
        changes = {
            "update": lambda: self.sut.update_tournament(ORGANIZER, 30, name="Invasao"),
            "publish": lambda: self.sut.publish_tournament(ORGANIZER, tournament_id=30),
            "cancel": lambda: self.sut.cancel_tournament(ORGANIZER, tournament_id=30),
        }

        for action, change in changes.items():
            with self.subTest(action=action), self.assertRaises(NotFoundException):
                change()

        self.repo.update.assert_not_called()
        self.repo.update_status.assert_not_called()

    def test_get_my_tournament_missing(self):
        """An id that does not exist answers 404"""
        self.repo.get_by_id.return_value = None

        with self.assertRaises(NotFoundException):
            self.sut.get_my_tournament(ORGANIZER, tournament_id=404)

    def test_update_tournament_only_changes_given_fields(self):
        """Omitted fields keep the stored value"""
        self.repo.get_by_id.return_value = _tournament()

        result = self.sut.update_tournament(ORGANIZER, 30, name="Cup do Bairro - Final")

        self.assertEqual(result.name, "Cup do Bairro - Final")
        self.assertEqual(result.max_players, 32)
        self.assertEqual(result.top_cut, 8)

    def test_update_tournament_moving_to_swiss_drops_top_cut(self):
        """Leaving swiss with top cut clears the stored cut size"""
        self.repo.get_by_id.return_value = _tournament()

        result = self.sut.update_tournament(ORGANIZER, 30, structure=TournamentStructure.SWISS)

        self.assertIsNone(result.top_cut)

    def test_update_finished_tournament_is_refused(self):
        """Only drafts and open tournaments can change"""
        self.repo.get_by_id.return_value = _tournament(status=TournamentStatus.FINISHED)

        with self.assertRaises(ConflictException):
            self.sut.update_tournament(ORGANIZER, 30, name="Outro nome")

        self.repo.update.assert_not_called()

    def test_update_keeps_a_past_start_valid_when_untouched(self):
        """Editing other fields does not re-check a start that already passed"""
        schedule = _schedule(days_ahead=-1)
        schedule["registration_closes_at"] = schedule["starts_at"] - timedelta(days=1)
        self.repo.get_by_id.return_value = _tournament(status=TournamentStatus.OPEN, **schedule)

        result = self.sut.update_tournament(ORGANIZER, 30, description="Novo texto")

        self.assertEqual(result.description, "Novo texto")

    def test_update_with_inconsistent_dates_is_refused(self):
        """The merged schedule goes through the same validation as creation"""
        stored = _tournament()
        self.repo.get_by_id.return_value = stored

        with self.assertRaises(TournamentException):
            self.sut.update_tournament(ORGANIZER, 30, ends_at=stored.starts_at - timedelta(hours=1))

    def test_update_turning_on_the_decklist(self):
        """A cup can start asking for the list after it was created"""
        self.repo.get_by_id.return_value = _tournament()

        result = self.sut.update_tournament(ORGANIZER, 30, requires_decklist=True)

        self.assertTrue(result.requires_decklist)

    def test_update_keeps_the_stored_decklist_flag(self):
        """Omitting the flag keeps what is stored instead of clearing it"""
        self.repo.get_by_id.return_value = _tournament(requires_decklist=True)

        result = self.sut.update_tournament(ORGANIZER, 30, name="Cup do Bairro - Final")

        self.assertTrue(result.requires_decklist)

    def test_update_turning_off_the_decklist(self):
        """False is a value, not an omission, so it clears the flag"""
        self.repo.get_by_id.return_value = _tournament(requires_decklist=True)

        result = self.sut.update_tournament(ORGANIZER, 30, requires_decklist=False)

        self.assertFalse(result.requires_decklist)

    def test_update_to_a_category_that_cannot_require_a_decklist(self):
        """Moving a tournament that asks for a list to casual is refused"""
        self.repo.get_by_id.return_value = _tournament(requires_decklist=True)

        with self.assertRaises(TournamentException):
            self.sut.update_tournament(ORGANIZER, 30, category=TournamentCategory.CASUAL)

        self.repo.update.assert_not_called()

    def test_create_tournament_with_money_and_product_prizes(self):
        """Both kinds live in the same list, each carrying only its own field"""
        result = self.sut.create_tournament(
            ORGANIZER,
            **_create_kwargs(
                prizes=[
                    _money(1, 50000),
                    _product(2, "Booster box de Phantom Nightmare"),
                ]
            ),
        )

        self.assertEqual(len(result.prizes), 2)
        self.assertEqual(result.prizes[0].kind, PrizeKind.MONEY)
        self.assertEqual(result.prizes[0].amount_cents, 50000)
        self.assertEqual(result.prizes[1].kind, PrizeKind.PRODUCT)
        self.assertEqual(result.prizes[1].description, "Booster box de Phantom Nightmare")

    def test_create_tournament_orders_the_prizes_by_placement(self):
        """Whatever order they arrive in, the first place comes first"""
        result = self.sut.create_tournament(
            ORGANIZER,
            **_create_kwargs(prizes=[_product(3, "Playmat da loja"), _money(1, 50000)]),
        )

        self.assertEqual([prize.placement for prize in result.prizes], [1, 3])

    def test_create_tournament_without_prizes(self):
        """A tournament can hand out nothing, and then the list is empty"""
        result = self.sut.create_tournament(ORGANIZER, **_create_kwargs())

        self.assertEqual(result.prizes, [])

    def test_create_tournament_with_a_money_prize_of_zero(self):
        """Zero is a value the organizer may mean, unlike a missing amount"""
        result = self.sut.create_tournament(
            ORGANIZER, **_create_kwargs(prizes=[_money(1, 0)])
        )

        self.assertEqual(result.prizes[0].amount_cents, 0)

    def test_create_tournament_with_a_money_prize_without_an_amount(self):
        """Money with no amount is a prize of nothing"""
        prize = TournamentPrize(placement=1, kind=PrizeKind.MONEY)

        with self.assertRaises(TournamentException):
            self.sut.create_tournament(ORGANIZER, **_create_kwargs(prizes=[prize]))

        self.repo.create.assert_not_called()

    def test_create_tournament_with_a_negative_money_prize(self):
        """A negative amount would charge the winner"""
        with self.assertRaises(TournamentException):
            self.sut.create_tournament(
                ORGANIZER, **_create_kwargs(prizes=[_money(1, -1)])
            )

        self.repo.create.assert_not_called()

    def test_create_tournament_with_a_money_prize_carrying_a_description(self):
        """The amount is the whole prize, so a description would be a second one"""
        prize = TournamentPrize(
            placement=1,
            kind=PrizeKind.MONEY,
            amount_cents=50000,
            description="Booster box",
        )

        with self.assertRaises(TournamentException):
            self.sut.create_tournament(ORGANIZER, **_create_kwargs(prizes=[prize]))

    def test_create_tournament_with_a_product_prize_without_a_description(self):
        """A product nobody described is a prize nobody can hand over"""
        prize = TournamentPrize(placement=1, kind=PrizeKind.PRODUCT)

        with self.assertRaises(TournamentException):
            self.sut.create_tournament(ORGANIZER, **_create_kwargs(prizes=[prize]))

    def test_create_tournament_with_a_blank_product_description(self):
        """Spaces describe as little as nothing at all"""
        with self.assertRaises(TournamentException):
            self.sut.create_tournament(
                ORGANIZER, **_create_kwargs(prizes=[_product(1, "   ")])
            )

    def test_create_tournament_with_a_product_prize_carrying_an_amount(self):
        """An amount on a product claims money that is not part of the deal"""
        prize = TournamentPrize(
            placement=1,
            kind=PrizeKind.PRODUCT,
            description="Booster box",
            amount_cents=50000,
        )

        with self.assertRaises(TournamentException):
            self.sut.create_tournament(ORGANIZER, **_create_kwargs(prizes=[prize]))

    def test_create_tournament_with_a_placement_past_the_top_five(self):
        """The ranking rules pay five places, so a sixth has nowhere to come from"""
        with self.assertRaises(TournamentException):
            self.sut.create_tournament(
                ORGANIZER, **_create_kwargs(prizes=[_money(6, 1000)])
            )

    def test_create_tournament_with_a_placement_below_the_first(self):
        """There is no zeroth place"""
        with self.assertRaises(TournamentException):
            self.sut.create_tournament(
                ORGANIZER, **_create_kwargs(prizes=[_money(0, 1000)])
            )

    def test_create_tournament_with_two_prizes_for_the_same_placement(self):
        """One placement, one prize: two would answer the same question twice"""
        with self.assertRaises(TournamentException):
            self.sut.create_tournament(
                ORGANIZER,
                **_create_kwargs(prizes=[_money(1, 50000), _product(1, "Booster box")]),
            )

        self.repo.create.assert_not_called()

    def test_update_tournament_replaces_the_prize_list(self):
        """The list that arrives is what the tournament ends up with"""
        self.repo.get_by_id.return_value = _tournament(prizes=[_money(1, 50000)])

        result = self.sut.update_tournament(
            ORGANIZER, 30, prizes=[_product(1, "Booster box de Phantom Nightmare")]
        )

        self.assertEqual(len(result.prizes), 1)
        self.assertEqual(result.prizes[0].kind, PrizeKind.PRODUCT)
        self.assertIsNone(result.prizes[0].amount_cents)

    def test_update_tournament_keeps_the_stored_prizes_when_omitted(self):
        """Not sending the field keeps the prizes that are stored"""
        self.repo.get_by_id.return_value = _tournament(prizes=[_money(1, 50000)])

        result = self.sut.update_tournament(ORGANIZER, 30, name="Cup do Bairro - Final")

        self.assertEqual(len(result.prizes), 1)
        self.assertEqual(result.prizes[0].amount_cents, 50000)

    def test_update_tournament_with_an_empty_list_clears_the_prizes(self):
        """An empty list is a value, not an omission, so it drops them all"""
        self.repo.get_by_id.return_value = _tournament(prizes=[_money(1, 50000)])

        result = self.sut.update_tournament(ORGANIZER, 30, prizes=[])

        self.assertEqual(result.prizes, [])

    def test_update_tournament_with_an_invalid_prize_is_refused(self):
        """The replacement list goes through the same rules as creation"""
        self.repo.get_by_id.return_value = _tournament(prizes=[_money(1, 50000)])

        with self.assertRaises(TournamentException):
            self.sut.update_tournament(ORGANIZER, 30, prizes=[_product(2, "")])

        self.repo.update.assert_not_called()

    def test_publish_draft_opens_it(self):
        """Publishing a draft makes it open for registrations"""
        self.repo.get_by_id.return_value = _tournament()

        self.sut.publish_tournament(ORGANIZER, tournament_id=30)

        self.repo.update_status.assert_called_once_with(
            tournament_id=30, status=TournamentStatus.OPEN
        )

    def test_publish_open_tournament_is_refused(self):
        """Only drafts can be published"""
        self.repo.get_by_id.return_value = _tournament(status=TournamentStatus.OPEN)

        with self.assertRaises(ConflictException):
            self.sut.publish_tournament(ORGANIZER, tournament_id=30)

    def test_publish_after_deadline_is_refused(self):
        """A draft whose deadline already passed cannot open"""
        schedule = _schedule()
        schedule["registration_closes_at"] = datetime_utils.now() - timedelta(minutes=1)
        self.repo.get_by_id.return_value = _tournament(**schedule)

        with self.assertRaises(ConflictException):
            self.sut.publish_tournament(ORGANIZER, tournament_id=30)

        self.repo.update_status.assert_not_called()

    def test_publish_with_inactive_subscription_is_refused(self):
        """An expired subscription blocks publishing"""
        self.repo.get_by_id.return_value = _tournament()
        self.subscriptions_service.get_subscription_by_organizer_id.return_value = (
            _subscription(SubscriptionStatus.CANCELLED)
        )

        with self.assertRaises(ForbiddenException):
            self.sut.publish_tournament(ORGANIZER, tournament_id=30)

    def test_cancel_open_tournament(self):
        """Cancelling keeps the record and marks it as cancelled"""
        self.repo.get_by_id.return_value = _tournament(status=TournamentStatus.OPEN)

        self.sut.cancel_tournament(ORGANIZER, tournament_id=30)

        self.repo.update_status.assert_called_once_with(
            tournament_id=30, status=TournamentStatus.CANCELLED
        )

    def test_cancel_finished_tournament_is_refused(self):
        """A finished tournament stays in the history as it is"""
        self.repo.get_by_id.return_value = _tournament(status=TournamentStatus.FINISHED)

        with self.assertRaises(ConflictException):
            self.sut.cancel_tournament(ORGANIZER, tournament_id=30)

        self.repo.update_status.assert_not_called()


class TestFinishTournament(TestCase):
    """Closing a tournament: the standings, the points and the one-way door"""

    def setUp(self):
        self.repo = MagicMock()
        self.registrations_repo = MagicMock()
        self.subscriptions_service = MagicMock()

        self.subscriptions_service.get_subscription_by_organizer_id.return_value = (
            _subscription()
        )
        self.repo.get_by_id.return_value = _played()
        self.repo.finish.side_effect = lambda tournament_id, awards: _played(
            status=TournamentStatus.FINISHED
        )
        # Cinco inscritos ativos: é o piso que uma `cup` precisa para pagar
        # pontos, e sem ele estes testes mediriam o piso em vez da tabela.
        self.registrations_repo.list_by_tournament.return_value = [
            _registration(50, 40),
            _registration(51, 41),
            _registration(52, 42),
            _registration(53, 43),
            _registration(54, 44),
        ]

        self.sut = TournamentsService(
            repo=self.repo,
            companies_service=MagicMock(),
            subscriptions_service=self.subscriptions_service,
            registrations_repo=self.registrations_repo,
        )

    def _finish(self, *placements: tuple[int, int]) -> Tournament:
        """Finish the tournament with (registration id, placement) pairs."""
        return self.sut.finish_tournament(
            ORGANIZER,
            30,
            placements=[
                RegistrationPlacement(registration_id=registration_id, placement=place)
                for registration_id, place in placements
            ],
        )

    def _awards(self) -> list:
        """The awards the service handed to the repository."""
        return self.repo.finish.call_args.kwargs["awards"]

    def test_finishing_pays_the_points_of_the_category(self):
        """A cup doubles the base, so first place is worth 200"""
        self._finish((50, 1), (51, 2))

        awards = self._awards()
        self.assertEqual([award.registration_id for award in awards], [50, 51])
        self.assertEqual([award.player_id for award in awards], [40, 41])
        self.assertEqual([award.placement for award in awards], [1, 2])
        self.assertEqual([award.points for award in awards], [200, 140])

    def test_the_points_follow_the_category_of_the_tournament(self):
        """The same standings in a regional are worth three times the base"""
        self.repo.get_by_id.return_value = _played(
            category=TournamentCategory.REGIONAL
        )

        self._finish((50, 1), (51, 5))

        self.assertEqual([award.points for award in self._awards()], [300, 75])

    def test_finishing_answers_the_stored_tournament(self):
        """The screen reloads from the answer, so it has to be the stored one"""
        result = self._finish((50, 1))

        self.assertEqual(result.status, TournamentStatus.FINISHED)
        self.assertEqual(self.repo.finish.call_args.kwargs["tournament_id"], 30)

    def test_a_partial_list_is_accepted(self):
        """A tournament with three players has no fourth place"""
        self._finish((50, 1), (51, 2), (52, 3))

        self.assertEqual(len(self._awards()), 3)

    def test_an_empty_list_still_closes_the_tournament(self):
        """A tournament nobody scored in is still a tournament that ended"""
        result = self._finish()

        self.assertEqual(self._awards(), [])
        self.assertEqual(result.status, TournamentStatus.FINISHED)
        # Nobody to resolve, so the registrations are not even read.
        self.registrations_repo.list_by_tournament.assert_not_called()

    def test_a_tournament_whose_dates_passed_can_still_be_finished(self):
        """The rule the organizer asked for: the standings go in the next day"""
        self.repo.get_by_id.return_value = _played(**_played_schedule(hours_ago=48))

        self._finish((50, 1))

        self.repo.finish.assert_called_once()

    def test_a_tournament_of_another_organizer_is_not_found(self):
        """A tournament of somebody else answers 404, like the rest of the API"""
        self.repo.get_by_id.return_value = _played(
            company=_company(organizer_id=OTHER_ORGANIZER_ID)
        )

        with self.assertRaises(NotFoundException):
            self._finish((50, 1))

        self.repo.finish.assert_not_called()

    def test_a_missing_tournament_is_not_found(self):
        """A wrong id is a 404 and never a 500"""
        self.repo.get_by_id.return_value = None

        with self.assertRaises(NotFoundException):
            self._finish((50, 1))

    def test_a_draft_cannot_be_finished(self):
        """Nobody played it, so there is nothing to score"""
        self.repo.get_by_id.return_value = _tournament(status=TournamentStatus.DRAFT)

        with self.assertRaises(ConflictException):
            self._finish((50, 1))

        self.repo.finish.assert_not_called()

    def test_an_open_tournament_cannot_be_finished(self):
        """Registrations are still open: the first round has not happened"""
        self.repo.get_by_id.return_value = _tournament(status=TournamentStatus.OPEN)

        with self.assertRaises(ConflictException):
            self._finish((50, 1))

        self.repo.finish.assert_not_called()

    def test_a_tournament_with_closed_registrations_cannot_be_finished(self):
        """The deadline passing is not the tournament being played"""
        schedule = _schedule(days_ahead=1)
        schedule["registration_closes_at"] = datetime_utils.now() - timedelta(hours=1)
        self.repo.get_by_id.return_value = _tournament(
            status=TournamentStatus.OPEN, **schedule
        )

        with self.assertRaises(ConflictException):
            self._finish((50, 1))

        self.repo.finish.assert_not_called()

    def test_finishing_twice_is_refused(self):
        """The second call answers 409 instead of paying the points again"""
        self.repo.get_by_id.return_value = _played(status=TournamentStatus.FINISHED)

        with self.assertRaises(ConflictException):
            self._finish((50, 1))

        self.repo.finish.assert_not_called()

    def test_a_cancelled_tournament_cannot_be_finished(self):
        """Cancelling refunded everybody: there are no standings to pay"""
        self.repo.get_by_id.return_value = _played(status=TournamentStatus.CANCELLED)

        with self.assertRaises(ConflictException):
            self._finish((50, 1))

        self.repo.finish.assert_not_called()

    def test_losing_the_race_to_another_call_is_refused(self):
        """The guard in the update caught it, so nothing was paid twice"""
        self.repo.finish.side_effect = None
        self.repo.finish.return_value = None

        with self.assertRaises(ConflictException):
            self._finish((50, 1))

    def test_a_placement_past_the_top_five_is_refused(self):
        """The ranking pays five places, so a sixth has no points to give"""
        with self.assertRaises(TournamentException):
            self._finish((50, 6))

        self.repo.finish.assert_not_called()

    def test_a_placement_below_the_first_is_refused(self):
        """Zero and the negatives are not placements"""
        with self.assertRaises(TournamentException):
            self._finish((50, 0))

        self.repo.finish.assert_not_called()

    def test_two_registrations_in_the_same_placement_are_refused(self):
        """Two first places is two answers to who won"""
        with self.assertRaises(TournamentException):
            self._finish((50, 1), (51, 1))

        self.repo.finish.assert_not_called()

    def test_the_same_registration_twice_is_refused(self):
        """One player cannot be first and second at the same time"""
        with self.assertRaises(TournamentException):
            self._finish((50, 1), (50, 2))

        self.repo.finish.assert_not_called()

    def test_the_same_player_in_two_registrations_is_refused(self):
        """Two rows of the same player are still one person on the podium"""
        self.registrations_repo.list_by_tournament.return_value = [
            _registration(50, 40),
            _registration(51, 40),
        ]

        with self.assertRaises(TournamentException):
            self._finish((50, 1), (51, 2))

        self.repo.finish.assert_not_called()

    def test_a_registration_of_another_tournament_is_not_found(self):
        """A registration this tournament never had answers 404"""
        with self.assertRaises(NotFoundException):
            self._finish((999, 1))

        self.repo.finish.assert_not_called()

    def test_a_cancelled_registration_cannot_be_placed(self):
        """Somebody who gave the seat back did not play"""
        self.registrations_repo.list_by_tournament.return_value = [
            _registration(50, 40, status=RegistrationStatus.CANCELLED)
        ]

        with self.assertRaises(ConflictException):
            self._finish((50, 1))

        self.repo.finish.assert_not_called()

    def test_a_waitlisted_registration_cannot_be_placed(self):
        """Waiting in the queue is not playing either"""
        self.registrations_repo.list_by_tournament.return_value = [
            _registration(50, 40, status=RegistrationStatus.WAITLISTED)
        ]

        with self.assertRaises(ConflictException):
            self._finish((50, 1))

    def test_a_held_seat_cannot_be_placed(self):
        """A seat being held was never confirmed"""
        self.registrations_repo.list_by_tournament.return_value = [
            _registration(
                50,
                40,
                status=RegistrationStatus.HELD,
                held_until=datetime_utils.now() + timedelta(minutes=10),
            )
        ]

        with self.assertRaises(ConflictException):
            self._finish((50, 1))

    def test_a_checked_in_player_can_be_placed(self):
        """Checking in is how a player walks into the tournament.

        The other four keep the turnout at the floor of a cup, so what this
        measures is the status being accepted, not the floor.
        """
        self.registrations_repo.list_by_tournament.return_value = [
            _registration(50, 40, status=RegistrationStatus.CHECKED_IN),
            _registration(51, 41),
            _registration(52, 42),
            _registration(53, 43),
            _registration(54, 44),
        ]

        self._finish((50, 1))

        self.assertEqual(self._awards()[0].points, 200)

    def test_a_turnout_below_the_floor_pays_nothing(self):
        """Four players in a cup record their places and score zero.

        Without this, two friends could open a "regional", hand the winner
        300 points and climb the ranking without playing anyone.
        """
        self.registrations_repo.list_by_tournament.return_value = [
            _registration(50 + i, 40 + i) for i in range(4)
        ]

        self._finish((50, 1), (51, 2))

        self.assertEqual([award.points for award in self._awards()], [0, 0])

    def test_a_turnout_below_the_floor_still_records_the_standings(self):
        """The tournament happened: who won is a fact worth keeping"""
        self.registrations_repo.list_by_tournament.return_value = [
            _registration(50 + i, 40 + i) for i in range(4)
        ]

        self._finish((50, 1), (51, 2))

        self.assertEqual([award.placement for award in self._awards()], [1, 2])
        self.repo.finish.assert_called_once()

    def test_casual_has_no_floor(self):
        """A weeknight casual with three people still pays its small points"""
        self.repo.get_by_id.return_value = _played(
            category=TournamentCategory.CASUAL
        )
        self.registrations_repo.list_by_tournament.return_value = [
            _registration(50 + i, 40 + i) for i in range(3)
        ]

        self._finish((50, 1))

        self.assertEqual(self._awards()[0].points, 50)

    def test_cancelled_and_waitlisted_do_not_count_towards_the_floor(self):
        """Somebody who gave up, or never got in, did not play it"""
        self.registrations_repo.list_by_tournament.return_value = [
            _registration(50, 40),
            _registration(51, 41),
            _registration(52, 42, status=RegistrationStatus.CANCELLED),
            _registration(53, 43, status=RegistrationStatus.WAITLISTED),
            _registration(54, 44, status=RegistrationStatus.CANCELLED),
        ]

        self._finish((50, 1))

        self.assertEqual(self._awards()[0].points, 0)

    def test_the_registrations_are_read_once_for_the_whole_list(self):
        """Five placements are five rows of one read, not five reads"""
        self.registrations_repo.list_by_tournament.return_value = [
            _registration(50 + i, 40 + i) for i in range(5)
        ]

        self._finish((50, 1), (51, 2), (52, 3), (53, 4), (54, 5))

        self.registrations_repo.list_by_tournament.assert_called_once_with(
            tournament_id=30
        )
