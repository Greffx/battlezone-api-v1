"""
@module: test_tournaments_service
"""

from datetime import timedelta
from unittest import TestCase
from unittest.mock import MagicMock

from application.domain.enums.card_format import CardFormat
from application.domain.enums.card_game import CardGame
from application.domain.enums.prize_kind import PrizeKind
from application.domain.enums.refund_reason import RefundReason
from application.domain.enums.refund_status import RefundStatus
from application.domain.enums.subscription_status import SubscriptionStatus
from application.domain.enums.tournament_category import TournamentCategory
from application.domain.enums.tournament_status import TournamentStatus
from application.domain.enums.tournament_structure import TournamentStructure
from application.domain.models.address import Address
from application.domain.models.company import Company
from application.domain.models.deck_rules import CARD_FORMATS
from application.domain.enums.registration_status import RegistrationStatus
from application.domain.enums.store_credit_reason import StoreCreditReason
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
    BaseApiException,
    ConflictException,
    ForbiddenException,
    NotFoundException,
    RepositoryException,
    SubscriptionInactiveException,
    TournamentException,
    UnprocessableException,
)

PAYMENT_ACCOUNT_MISSING = "payment_account_missing"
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
        "card_format": CardFormat.YUGIOH_ADVANCED,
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
        "card_format": CardFormat.YUGIOH_ADVANCED,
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


def _store_credit(placement: int, amount_cents: int) -> TournamentPrize:
    """Build a prize paid as credit to spend at the store."""
    return TournamentPrize(
        placement=placement, kind=PrizeKind.STORE_CREDIT, amount_cents=amount_cents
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


def _under_way(**overrides) -> Tournament:
    """Build a tournament the organizer started, which is the state the
    standings come from.

    The clock of `_played` alone used to be enough to close a tournament, and
    the state of the one being closed is now written in the column: somebody
    pressed start with the field in front of them. The dates stay behind it so
    the fixture is the real thing an organizer closes — an afternoon that was
    played — and not a tournament started into the future.
    """
    return _played(status=TournamentStatus.IN_PROGRESS, **overrides)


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
        self.payment_accounts_service = MagicMock()
        self.payment_accounts_service.refund.return_value = True
        self.refund_notices_service = MagicMock()

        self.companies_service.has_active_company.return_value = True
        self.companies_service.require_own_company.return_value = _company()
        self.subscriptions_service.get_subscription_by_organizer_id.return_value = (
            _subscription()
        )
        self.repo.create.side_effect = lambda tournament: tournament
        self.repo.update.side_effect = lambda tournament: tournament
        self.repo.lock_and_has_submitted_decklist.return_value = False
        self.repo.finish.side_effect = lambda tournament_id, awards, credit_entries: _tournament(
            status=TournamentStatus.FINISHED
        )
        self.registrations_repo.list_by_tournament.return_value = []

        self.sut = TournamentsService(
            repo=self.repo,
            companies_service=self.companies_service,
            subscriptions_service=self.subscriptions_service,
            registrations_repo=self.registrations_repo,
            payment_accounts_service=self.payment_accounts_service,
            refund_notices_service=self.refund_notices_service,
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
        self.companies_service.require_own_company.side_effect = (
            NotFoundException("Company not found.")
        )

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

    def test_create_tournament_tells_the_rules_in_the_order_of_main(self):
        """Card format, then the dates, then the category: what breaks first is told"""
        past = _schedule(days_ahead=-1)
        casual = {"category": TournamentCategory.CASUAL, "requires_decklist": True}
        cases = [
            ({**past, **casual, "card_format": CardFormat.MAGIC_STANDARD}, "is not a card format"),
            ({**past, **casual}, "The tournament must start in the future."),
        ]

        for overrides, told in cases:
            with self.subTest(told=told):
                with self.assertRaises(BaseApiException) as refusal:
                    self.sut.create_tournament(ORGANIZER, **_create_kwargs(**overrides))

                self.assertIn(told, refusal.exception.error_message)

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

    def test_create_round_robin_at_the_floor(self):
        """n-1 rounds is the floor, and the floor itself is accepted"""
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

    def test_create_round_robin_above_the_floor(self):
        """More rounds than the suggestion is the organizer's choice"""
        tournament = self.sut.create_tournament(
            ORGANIZER,
            **_create_kwargs(
                structure=TournamentStructure.ROUND_ROBIN,
                top_cut=None,
                max_players=8,
                rounds=10,
            ),
        )

        self.assertEqual(tournament.rounds, 10)

    def test_create_round_robin_with_an_odd_field(self):
        """An odd field is suggested n rounds so the bye rotates"""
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

    def test_create_round_robin_with_an_odd_field_at_the_floor(self):
        """An odd field still accepts n-1, one round short of the suggestion"""
        tournament = self.sut.create_tournament(
            ORGANIZER,
            **_create_kwargs(
                structure=TournamentStructure.ROUND_ROBIN,
                top_cut=None,
                max_players=7,
                rounds=6,
            ),
        )

        self.assertEqual(tournament.rounds, 6)

    def test_create_round_robin_below_the_floor(self):
        """One round under n-1 is refused, and the message names the floor"""
        with self.assertRaises(TournamentException) as context:
            self.sut.create_tournament(
                ORGANIZER,
                **_create_kwargs(
                    structure=TournamentStructure.ROUND_ROBIN,
                    top_cut=None,
                    max_players=8,
                    rounds=6,
                ),
            )

        self.assertEqual(
            str(context.exception),
            "A round robin with 8 players needs at least 7 rounds.",
        )
        self.repo.create.assert_not_called()

    def test_create_swiss_ignores_the_round_robin_floor(self):
        """The floor is a round robin rule; swiss keeps few rounds"""
        tournament = self.sut.create_tournament(
            ORGANIZER,
            **_create_kwargs(
                structure=TournamentStructure.SWISS,
                top_cut=None,
                max_players=8,
                rounds=3,
            ),
        )

        self.assertEqual(tournament.rounds, 3)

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

    def test_update_tournament_with_an_unusable_plan_is_refused(self):
        """A draft or a published tournament cannot be edited without a usable plan"""
        for status in (TournamentStatus.DRAFT, TournamentStatus.OPEN):
            for plan in (
                SubscriptionStatus.EXPIRED,
                SubscriptionStatus.CANCELLED,
                SubscriptionStatus.PENDING,
            ):
                with self.subTest(tournament=status, plan=plan):
                    self.repo.get_by_id.return_value = _tournament(status=status)
                    self.subscriptions_service.get_subscription_by_organizer_id.return_value = (
                        _subscription(plan)
                    )

                    with self.assertRaises(SubscriptionInactiveException) as raised:
                        self.sut.update_tournament(ORGANIZER, 30, name="Invasao")

                    self.assertEqual(raised.exception.reason, "subscription_inactive")
                    self.repo.update.assert_not_called()

    def test_the_block_says_what_to_do_in_each_state_of_the_plan(self):
        """Never paid asks for the payment; without a plan asks to choose one; else renew"""
        self.repo.get_by_id.return_value = _tournament()
        cases = (
            (
                SubscriptionStatus.PENDING,
                "Seu plano ainda não foi pago. Pague para criar e editar torneios e lojas.",
            ),
            (
                SubscriptionStatus.EXPIRED,
                "Seu plano venceu. Renove para criar e editar torneios e lojas.",
            ),
        )

        for status, message in cases:
            with self.subTest(status=status):
                self.subscriptions_service.get_subscription_by_organizer_id.return_value = (
                    _subscription(status)
                )

                with self.assertRaises(SubscriptionInactiveException) as raised:
                    self.sut.update_tournament(ORGANIZER, 30, name="Invasao")

                self.assertEqual(raised.exception.error_message, message)

        self.subscriptions_service.get_subscription_by_organizer_id.side_effect = (
            SubscriptionInactiveException("none")
        )

        with self.assertRaises(SubscriptionInactiveException) as raised:
            self.sut.update_tournament(ORGANIZER, 30, name="Invasao")

        self.assertEqual(
            raised.exception.error_message,
            "Você ainda não tem um plano. Escolha um plano para criar torneios e lojas.",
        )

    def test_the_art_of_a_tournament_is_an_edit_and_needs_a_plan_that_can_be_used(self):
        """require_editable_tournament is the door of the image route"""
        self.repo.get_by_id.return_value = _tournament()

        self.assertEqual(self.sut.require_editable_tournament(ORGANIZER, 30).id, 30)

        self.subscriptions_service.get_subscription_by_organizer_id.return_value = (
            _subscription(SubscriptionStatus.EXPIRED)
        )

        with self.assertRaises(SubscriptionInactiveException):
            self.sut.require_editable_tournament(ORGANIZER, 30)

    def test_the_art_of_someone_elses_tournament_is_a_404_before_the_plan_is_asked(self):
        """Not owning it is answered first"""
        self.repo.get_by_id.return_value = _tournament(
            company=_company(organizer_id=OTHER_ORGANIZER_ID)
        )

        with self.assertRaises(NotFoundException):
            self.sut.require_editable_tournament(ORGANIZER, 30)

    def test_update_tournament_with_a_plan_past_its_expiry_is_refused(self):
        """Status active is not enough: the expiry counts"""
        subscription = _subscription()
        subscription.expires_at = datetime_utils.now() - timedelta(seconds=1)
        self.subscriptions_service.get_subscription_by_organizer_id.return_value = subscription
        self.repo.get_by_id.return_value = _tournament()

        with self.assertRaises(SubscriptionInactiveException):
            self.sut.update_tournament(ORGANIZER, 30, name="Invasao")

    def test_the_run_of_a_tournament_stays_open_with_an_unusable_plan(self):
        """Cancelling is not an edit: it needs no plan"""
        self.repo.get_by_id.return_value = _tournament(status=TournamentStatus.OPEN)
        self.subscriptions_service.get_subscription_by_organizer_id.return_value = (
            _subscription(SubscriptionStatus.EXPIRED)
        )

        self.sut.cancel_tournament(ORGANIZER, tournament_id=30)

        self.repo.update_status.assert_called_once()

    def test_update_tournament_without_rounds_keeps_them(self):
        """Omitted rounds keep the stored number"""
        self.repo.get_by_id.return_value = _tournament()

        result = self.sut.update_tournament(ORGANIZER, 30, name="Cup do Bairro - Final")

        self.assertEqual(result.rounds, 5)

    def test_update_tournament_with_a_number_of_rounds(self):
        """A number replaces the stored rounds"""
        self.repo.get_by_id.return_value = _tournament()

        result = self.sut.update_tournament(ORGANIZER, 30, rounds=7)

        self.assertEqual(result.rounds, 7)

    def test_update_round_robin_past_the_ceiling_clears_the_rounds(self):
        """With 24 players the floor (23) is above the ceiling (20), so the
        only way out of the edit is to store the rounds blank"""
        self.repo.get_by_id.return_value = _tournament(
            structure=TournamentStructure.ROUND_ROBIN, top_cut=None, max_players=8, rounds=7
        )

        result = self.sut.update_tournament(ORGANIZER, 30, max_players=24, clear_rounds=True)

        self.assertIsNone(result.rounds)
        self.assertIsNone(self.repo.update.call_args.kwargs["tournament"].rounds)

    def test_update_round_robin_past_the_ceiling_keeping_the_rounds_is_refused(self):
        """Without clearing, the stored 7 rounds fall under the new floor"""
        self.repo.get_by_id.return_value = _tournament(
            structure=TournamentStructure.ROUND_ROBIN, top_cut=None, max_players=8, rounds=7
        )

        with self.assertRaises(TournamentException):
            self.sut.update_tournament(ORGANIZER, 30, max_players=24)

        self.repo.update.assert_not_called()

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

    def test_update_locks_the_terms_once_registrations_opened(self):
        """The fee and the list are what players signed up against"""
        for status in (TournamentStatus.OPEN, TournamentStatus.IN_PROGRESS):
            for change in ({"entry_fee": 5000}, {"requires_decklist": True}):
                with self.subTest(status=status, change=change):
                    self.repo.update.reset_mock()
                    self.repo.get_by_id.return_value = _tournament(status=status)

                    with self.assertRaises(ConflictException) as refusal:
                        self.sut.update_tournament(ORGANIZER, 30, **change)

                    self.assertEqual(
                        refusal.exception.reason, "registration_terms_locked"
                    )
                    self.repo.update.assert_not_called()

    def test_update_with_the_same_terms_is_not_a_change(self):
        """A form sending back what is stored edits the rest normally"""
        self.repo.get_by_id.return_value = _tournament(
            status=TournamentStatus.OPEN, requires_decklist=True
        )

        result = self.sut.update_tournament(
            ORGANIZER, 30, name="Novo nome", entry_fee=4000, requires_decklist=True
        )

        self.assertEqual(result.name, "Novo nome")
        self.repo.update.assert_called_once()

    def test_update_of_a_draft_can_change_the_terms(self):
        """Nobody can sign up for a draft, so nothing is locked yet"""
        self.repo.get_by_id.return_value = _tournament()

        result = self.sut.update_tournament(ORGANIZER, 30, entry_fee=5000)

        self.assertEqual(result.entry_fee, 5000)

    def test_update_locks_the_card_format_once_a_decklist_was_sent(self):
        """B3: the lists sent were checked against it: 409 naming cardFormat, nothing
        written, and the lock of the tournament let go"""
        self.repo.lock_and_has_submitted_decklist.return_value = True

        for status in (TournamentStatus.OPEN, TournamentStatus.IN_PROGRESS):
            with self.subTest(status=status):
                self.repo.update.reset_mock()
                self.repo.release.reset_mock()
                self.repo.get_by_id.return_value = _tournament(
                    game=CardGame.MAGIC, card_format=CardFormat.MAGIC_STANDARD, status=status
                )

                with self.assertRaises(ConflictException) as refusal:
                    self.sut.update_tournament(
                        ORGANIZER, 30, card_format=CardFormat.MAGIC_MODERN
                    )

                self.assertEqual(refusal.exception.reason, "registration_terms_locked")
                self.assertEqual(refusal.exception.details, {"fields": ["cardFormat"]})
                self.repo.update.assert_not_called()
                self.repo.release.assert_called_once()

    def test_update_changes_the_card_format_of_a_published_tournament_with_no_decklist_sent(self):
        """B3: published and nobody sent a list yet: the format moves, under the lock
        of the tournament, which the write then releases by committing"""
        order = MagicMock()
        order.attach_mock(self.repo.lock_and_has_submitted_decklist, "lock_and_ask")
        order.attach_mock(self.repo.update, "write")
        order.attach_mock(self.repo.release, "release")
        self.repo.get_by_id.return_value = _tournament(
            game=CardGame.MAGIC, card_format=CardFormat.MAGIC_STANDARD, status=TournamentStatus.OPEN
        )

        result = self.sut.update_tournament(ORGANIZER, 30, card_format=CardFormat.MAGIC_MODERN)

        self.assertEqual(result.card_format, CardFormat.MAGIC_MODERN)
        self.assertEqual([call[0] for call in order.mock_calls], ["lock_and_ask", "write"])
        self.repo.lock_and_has_submitted_decklist.assert_called_once_with(30)

    def test_the_lock_is_taken_before_the_answer_and_the_write(self):
        """B3: the answer to "was a list sent" and the write are both under the lock
        a send takes, so no send passes between them"""
        self.repo.get_by_id.return_value = _tournament(
            game=CardGame.MAGIC, card_format=CardFormat.MAGIC_STANDARD, status=TournamentStatus.OPEN
        )
        seen = []
        self.repo.lock_and_has_submitted_decklist.side_effect = (
            lambda _: seen.append("lock") or False
        )
        self.repo.update.side_effect = lambda tournament: seen.append("write") or tournament

        self.sut.update_tournament(ORGANIZER, 30, card_format=CardFormat.MAGIC_PIONEER)

        self.assertEqual(seen, ["lock", "write"])

    def test_the_tournament_is_not_locked_when_the_format_does_not_change(self):
        """No lock for a draft, for a form sending the stored format back, or for
        a edit that leaves the format out"""
        published = _tournament(status=TournamentStatus.OPEN)
        draft = _tournament(game=CardGame.MAGIC, card_format=CardFormat.MAGIC_STANDARD)
        cases = (
            (published, {"card_format": CardFormat.YUGIOH_ADVANCED}),
            (published, {"name": "Outro nome"}),
            (draft, {"card_format": CardFormat.MAGIC_MODERN}),
        )

        for stored, change in cases:
            with self.subTest(status=stored.status, change=change):
                self.repo.get_by_id.return_value = stored

                self.sut.update_tournament(ORGANIZER, 30, **change)

                self.repo.lock_and_has_submitted_decklist.assert_not_called()

    def test_a_free_tournament_locks_the_format_the_same_way(self):
        """The rule does not depend on the fee"""
        self.repo.lock_and_has_submitted_decklist.return_value = True
        self.repo.get_by_id.return_value = _tournament(
            game=CardGame.MAGIC,
            card_format=CardFormat.MAGIC_STANDARD,
            status=TournamentStatus.OPEN,
            entry_fee=0,
        )

        with self.assertRaises(ConflictException):
            self.sut.update_tournament(ORGANIZER, 30, card_format=CardFormat.MAGIC_MODERN)

        self.repo.lock_and_has_submitted_decklist.assert_called_once_with(30)

    def test_a_refusal_that_took_no_lock_does_not_roll_back(self):
        """Nothing was locked, so nothing is let go: a refusal of the dates, say"""
        self.repo.get_by_id.return_value = _tournament(status=TournamentStatus.OPEN)

        with self.assertRaises(TournamentException):
            self.sut.update_tournament(
                ORGANIZER, 30, ends_at=_tournament().starts_at - timedelta(hours=1)
            )

        self.repo.lock_and_has_submitted_decklist.assert_not_called()
        self.repo.release.assert_not_called()

    def test_the_game_stays_locked_even_with_no_decklist_sent(self):
        """B3: the game locks on publishing for good; the format asked with it is
        free, so only the game is named, and the lock is let go"""
        self.repo.get_by_id.return_value = _tournament(
            game=CardGame.MAGIC, card_format=CardFormat.MAGIC_STANDARD, status=TournamentStatus.OPEN
        )

        with self.assertRaises(ConflictException) as refusal:
            self.sut.update_tournament(
                ORGANIZER, 30, game=CardGame.POKEMON, card_format=CardFormat.POKEMON_STANDARD
            )

        self.assertEqual(refusal.exception.details, {"fields": ["game"]})
        self.repo.update.assert_not_called()
        self.repo.release.assert_called_once()

    def test_any_refusal_after_the_lock_lets_the_lock_go(self):
        """A format of another game (422) after the lock was taken: nothing written,
        the row of the tournament is free again"""
        self.repo.get_by_id.return_value = _tournament(
            game=CardGame.MAGIC, card_format=CardFormat.MAGIC_STANDARD, status=TournamentStatus.OPEN
        )

        with self.assertRaises(UnprocessableException):
            self.sut.update_tournament(ORGANIZER, 30, card_format=CardFormat.POKEMON_STANDARD)

        self.repo.update.assert_not_called()
        self.repo.release.assert_called_once()

    def test_a_write_that_succeeds_does_not_roll_back(self):
        """The write commits and frees the lock itself"""
        self.repo.get_by_id.return_value = _tournament(
            game=CardGame.MAGIC, card_format=CardFormat.MAGIC_STANDARD, status=TournamentStatus.OPEN
        )

        self.sut.update_tournament(ORGANIZER, 30, card_format=CardFormat.MAGIC_MODERN)

        self.repo.release.assert_not_called()

    def test_update_locks_the_game_once_registrations_opened(self):
        """Changing the game would take the format with it: 409 naming game"""
        for status in (TournamentStatus.OPEN, TournamentStatus.IN_PROGRESS):
            with self.subTest(status=status):
                self.repo.update.reset_mock()
                self.repo.get_by_id.return_value = _tournament(status=status)

                with self.assertRaises(ConflictException) as refusal:
                    self.sut.update_tournament(ORGANIZER, 30, game=CardGame.MAGIC)

                self.assertEqual(refusal.exception.reason, "registration_terms_locked")
                self.assertEqual(refusal.exception.details, {"fields": ["game"]})
                self.repo.update.assert_not_called()

    def test_update_locks_the_game_and_the_format_together(self):
        """Both changing, with a list sent: both are named, in the order fee, list, format, game"""
        self.repo.lock_and_has_submitted_decklist.return_value = True
        self.repo.get_by_id.return_value = _tournament(status=TournamentStatus.OPEN)

        with self.assertRaises(ConflictException) as refusal:
            self.sut.update_tournament(
                ORGANIZER,
                30,
                game=CardGame.MAGIC,
                card_format=CardFormat.MAGIC_MODERN,
                entry_fee=5000,
            )

        self.assertEqual(refusal.exception.details, {"fields": ["entryFee", "cardFormat", "game"]})

    def test_update_with_the_same_game_and_format_is_not_a_change(self):
        """A form sending back what is stored edits the rest normally"""
        self.repo.get_by_id.return_value = _tournament(status=TournamentStatus.OPEN)

        result = self.sut.update_tournament(
            ORGANIZER,
            30,
            name="Novo nome",
            game=CardGame.YUGIOH,
            card_format=CardFormat.YUGIOH_ADVANCED,
        )

        self.assertEqual(result.name, "Novo nome")
        self.assertEqual(result.card_format, CardFormat.YUGIOH_ADVANCED)
        self.repo.update.assert_called_once()

    def test_update_of_a_draft_can_change_the_format(self):
        """Nobody signed up yet: a pokemon draft goes from Standard to Expanded"""
        self.repo.get_by_id.return_value = _tournament(
            game=CardGame.POKEMON, card_format=CardFormat.POKEMON_STANDARD
        )

        result = self.sut.update_tournament(ORGANIZER, 30, card_format=CardFormat.POKEMON_EXPANDED)

        self.assertEqual(result.card_format, CardFormat.POKEMON_EXPANDED)

    def test_update_omitting_the_format_keeps_the_stored_one(self):
        """Not sent is keep it, in a draft and in a published tournament"""
        for status in (TournamentStatus.DRAFT, TournamentStatus.OPEN):
            with self.subTest(status=status):
                self.repo.get_by_id.return_value = _tournament(
                    game=CardGame.MAGIC, card_format=CardFormat.MAGIC_LEGACY, status=status
                )

                result = self.sut.update_tournament(ORGANIZER, 30, name="Outro nome")

                self.assertEqual(result.card_format, CardFormat.MAGIC_LEGACY)

    def test_update_of_a_draft_that_changes_the_game_takes_the_default_of_the_new_one(self):
        """Yu-Gi-Oh! to Pokémon with no format: pokemon_standard, not a Yu-Gi-Oh! one"""
        self.repo.get_by_id.return_value = _tournament()

        result = self.sut.update_tournament(ORGANIZER, 30, game=CardGame.POKEMON)

        self.assertEqual(
            (result.game, result.card_format), (CardGame.POKEMON, CardFormat.POKEMON_STANDARD)
        )

    def test_update_of_a_draft_that_changes_the_game_with_a_format_of_the_new_one(self):
        """The format sent wins over the default"""
        self.repo.get_by_id.return_value = _tournament()

        result = self.sut.update_tournament(
            ORGANIZER, 30, game=CardGame.MAGIC, card_format=CardFormat.MAGIC_PIONEER
        )

        self.assertEqual(result.card_format, CardFormat.MAGIC_PIONEER)

    def test_update_of_a_draft_that_changes_the_game_keeps_a_format_the_new_game_also_has(self):
        """Magic Modern stays when the "new" game is Magic again (a draft sent
        back with the same game keeps its format)"""
        self.repo.get_by_id.return_value = _tournament(
            game=CardGame.MAGIC, card_format=CardFormat.MAGIC_MODERN
        )

        result = self.sut.update_tournament(ORGANIZER, 30, game=CardGame.MAGIC)

        self.assertEqual(result.card_format, CardFormat.MAGIC_MODERN)

    def test_update_with_a_format_of_another_game_is_refused(self):
        """422 card_format_not_in_game, with the game and the format; nothing written"""
        self.repo.get_by_id.return_value = _tournament()

        with self.assertRaises(UnprocessableException) as refusal:
            self.sut.update_tournament(ORGANIZER, 30, card_format=CardFormat.MAGIC_MODERN)

        self.assertEqual(refusal.exception.status_code, 422)
        self.assertEqual(refusal.exception.reason, "card_format_not_in_game")
        self.assertEqual(
            refusal.exception.details, {"game": "yugioh", "cardFormat": "magic_modern"}
        )
        self.repo.update.assert_not_called()

    def test_update_with_a_game_and_a_format_that_do_not_match_is_refused(self):
        """The pair is checked, not each alone"""
        self.repo.get_by_id.return_value = _tournament()

        with self.assertRaises(UnprocessableException):
            self.sut.update_tournament(
                ORGANIZER, 30, game=CardGame.POKEMON, card_format=CardFormat.YUGIOH_ADVANCED
            )

    def test_create_takes_every_format_of_the_game_and_only_those(self):
        """Each game accepts its own formats and refuses every other game's"""
        for game, formats in CARD_FORMATS.items():
            for card_format in CardFormat:
                with self.subTest(game=game.value, format=card_format.value):
                    self.repo.create.reset_mock()
                    kwargs = _create_kwargs(game=game, card_format=card_format)

                    if card_format in formats:
                        result = self.sut.create_tournament(ORGANIZER, **kwargs)

                        self.assertEqual(result.card_format, card_format)
                    else:
                        with self.assertRaises(UnprocessableException) as refusal:
                            self.sut.create_tournament(ORGANIZER, **kwargs)

                        self.assertEqual(refusal.exception.reason, "card_format_not_in_game")
                        self.repo.create.assert_not_called()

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

    def test_create_tournament_with_a_store_credit_prize(self):
        """Credit at the store is paid in cents, like money, and is accepted as such"""
        result = self.sut.create_tournament(
            ORGANIZER, **_create_kwargs(prizes=[_store_credit(1, 30000)])
        )

        self.assertEqual(len(result.prizes), 1)
        self.assertEqual(result.prizes[0].kind, PrizeKind.STORE_CREDIT)
        self.assertEqual(result.prizes[0].amount_cents, 30000)
        self.assertIsNone(result.prizes[0].description)

    def test_create_tournament_with_a_store_credit_prize_without_an_amount(self):
        """Credit with no amount is credit for nothing, the same as money"""
        prize = TournamentPrize(placement=1, kind=PrizeKind.STORE_CREDIT)

        with self.assertRaises(TournamentException):
            self.sut.create_tournament(ORGANIZER, **_create_kwargs(prizes=[prize]))

        self.repo.create.assert_not_called()

    def test_create_tournament_with_a_store_credit_prize_carrying_a_description(self):
        """The amount is the whole prize, so a description would be a second one"""
        prize = TournamentPrize(
            placement=1,
            kind=PrizeKind.STORE_CREDIT,
            amount_cents=30000,
            description="Booster box",
        )

        with self.assertRaises(TournamentException):
            self.sut.create_tournament(ORGANIZER, **_create_kwargs(prizes=[prize]))

        self.repo.create.assert_not_called()

    def test_create_tournament_with_a_negative_store_credit_prize(self):
        """A negative amount would charge the winner, credit or not"""
        with self.assertRaises(TournamentException):
            self.sut.create_tournament(
                ORGANIZER, **_create_kwargs(prizes=[_store_credit(1, -1)])
            )

        self.repo.create.assert_not_called()

    def test_create_tournament_with_a_prize_of_every_kind(self):
        """The three kinds live in the same list, each carrying only its own field"""
        result = self.sut.create_tournament(
            ORGANIZER,
            **_create_kwargs(
                prizes=[
                    _money(1, 50000),
                    _store_credit(2, 30000),
                    _product(3, "Booster box de Phantom Nightmare"),
                ]
            ),
        )

        self.assertEqual(
            [prize.kind for prize in result.prizes],
            [PrizeKind.MONEY, PrizeKind.STORE_CREDIT, PrizeKind.PRODUCT],
        )
        self.assertEqual(
            [prize.amount_cents for prize in result.prizes], [50000, 30000, None]
        )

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

    def _no_payment_account(self):
        """Make the store of the tournament have no Mercado Pago account."""
        self.payment_accounts_service.require_account.side_effect = ConflictException(
            "This store has no Mercado Pago account connected.",
            reason=PAYMENT_ACCOUNT_MISSING,
        )

    def test_create_paid_tournament_without_a_payment_account(self):
        """A paid tournament needs a store that can receive the entry fee"""
        self._no_payment_account()

        with self.assertRaises(ConflictException) as refusal:
            self.sut.create_tournament(ORGANIZER, **_create_kwargs())

        self.assertEqual(refusal.exception.reason, PAYMENT_ACCOUNT_MISSING)
        self.payment_accounts_service.require_account.assert_called_once_with(company_id=10)
        self.repo.create.assert_not_called()

    def test_create_free_tournament_without_a_payment_account(self):
        """A free tournament takes no payment, so it needs no account"""
        self._no_payment_account()
        self.subscriptions_service.get_subscription_by_organizer_id.return_value = (
            _subscription()
        )
        self.repo.count_free_by_company_in_month.return_value = 0

        self.sut.create_tournament(ORGANIZER, **_create_kwargs(entry_fee=0))

        self.payment_accounts_service.require_account.assert_not_called()
        self.repo.create.assert_called_once()

    def test_update_to_paid_without_a_payment_account(self):
        """Starting to charge needs the account too"""
        self._no_payment_account()
        self.repo.get_by_id.return_value = _tournament(entry_fee=0)

        with self.assertRaises(ConflictException) as refusal:
            self.sut.update_tournament(ORGANIZER, 30, entry_fee=4000)

        self.assertEqual(refusal.exception.reason, PAYMENT_ACCOUNT_MISSING)
        self.repo.update.assert_not_called()

    def test_update_free_tournament_without_a_payment_account(self):
        """A tournament that stays free is edited without an account"""
        self._no_payment_account()
        self.repo.get_by_id.return_value = _tournament(entry_fee=0)

        self.sut.update_tournament(ORGANIZER, 30, name="Outro nome")

        self.payment_accounts_service.require_account.assert_not_called()
        self.repo.update.assert_called_once()

    def test_publish_paid_tournament_without_a_payment_account(self):
        """A paid draft is not opened by a store that cannot receive the fee"""
        self._no_payment_account()
        self.repo.get_by_id.return_value = _tournament()

        with self.assertRaises(ConflictException) as refusal:
            self.sut.publish_tournament(ORGANIZER, tournament_id=30)

        self.assertEqual(refusal.exception.reason, PAYMENT_ACCOUNT_MISSING)
        self.repo.update_status.assert_not_called()

    def test_publish_free_tournament_without_a_payment_account(self):
        """A free draft opens without an account"""
        self._no_payment_account()
        self.repo.get_by_id.return_value = _tournament(entry_fee=0)

        self.sut.publish_tournament(ORGANIZER, tournament_id=30)

        self.payment_accounts_service.require_account.assert_not_called()
        self.repo.update_status.assert_called_once()

    def test_cancel_refunds_every_paid_seat(self):
        """Every seat paid through Mercado Pago is refunded, with the key of its payment"""
        self.repo.get_by_id.return_value = _tournament(status=TournamentStatus.OPEN)
        self.registrations_repo.list_refundable.return_value = [
            _registration(50, 40, payment_id="111", payment_reference="ref-50"),
            _registration(51, 41, payment_id="222", payment_reference="ref-51"),
        ]

        self.sut.cancel_tournament(ORGANIZER, tournament_id=30)

        self.registrations_repo.list_refundable.assert_called_once_with(tournament_id=30)
        self.assertEqual(
            [call.kwargs for call in self.payment_accounts_service.refund.call_args_list],
            [
                {"company_id": 10, "payment_id": "111", "idempotency_key": "refund-111"},
                {"company_id": 10, "payment_id": "222", "idempotency_key": "refund-222"},
            ],
        )
        self.assertEqual(
            [call.kwargs for call in self.registrations_repo.set_refund.call_args_list],
            [
                {"registration_id": 50, "payment_id": "111",
                 "refund_status": RefundStatus.REFUNDED,
                 "refund_reason": "tournament_cancelled"},
                {"registration_id": 51, "payment_id": "222",
                 "refund_status": RefundStatus.REFUNDED,
                 "refund_reason": "tournament_cancelled"},
            ],
        )

    def test_cancel_refunds_after_the_status_is_stored(self):
        """The cancellation is written first, so a refund can never undo it"""
        order = MagicMock()
        order.attach_mock(self.repo.update_status, "cancel")
        order.attach_mock(self.payment_accounts_service.refund, "refund")
        self.repo.get_by_id.return_value = _tournament(status=TournamentStatus.OPEN)
        self.registrations_repo.list_refundable.return_value = [
            _registration(50, 40, payment_id="111", payment_reference="ref-50"),
        ]

        self.sut.cancel_tournament(ORGANIZER, tournament_id=30)

        self.assertEqual([call[0] for call in order.mock_calls], ["cancel", "refund"])

    def test_cancel_a_failed_refund_does_not_stop_the_others(self):
        """A refund that fails is marked failed and the next one still runs"""
        self.repo.get_by_id.return_value = _tournament(status=TournamentStatus.OPEN)
        self.registrations_repo.list_refundable.return_value = [
            _registration(50, 40, payment_id="111", payment_reference="ref-50"),
            _registration(51, 41, payment_id="222", payment_reference="ref-51"),
        ]
        self.payment_accounts_service.refund.side_effect = [False, True]

        self.sut.cancel_tournament(ORGANIZER, tournament_id=30)

        self.assertEqual(
            [
                call.kwargs["refund_status"]
                for call in self.registrations_repo.set_refund.call_args_list
            ],
            [RefundStatus.FAILED, RefundStatus.REFUNDED],
        )

    def test_cancel_a_failed_write_does_not_stop_the_others(self):
        """The refund outcome failing to be stored leaves the next seat refunded"""
        self.repo.get_by_id.return_value = _tournament(status=TournamentStatus.OPEN)
        self.registrations_repo.list_refundable.return_value = [
            _registration(50, 40, payment_id="111", payment_reference="ref-50"),
            _registration(51, 41, payment_id="222", payment_reference="ref-51"),
        ]
        self.registrations_repo.set_refund.side_effect = [
            RepositoryException("db down"),
            None,
        ]

        self.sut.cancel_tournament(ORGANIZER, tournament_id=30)

        self.assertEqual(self.payment_accounts_service.refund.call_count, 2)

    def test_cancel_tells_only_the_players_whose_refund_went_through(self):
        """Refunded, refunded, failed: the first two are told why, the failed one is not"""
        self.repo.get_by_id.return_value = _tournament(status=TournamentStatus.OPEN)
        paid = [
            _registration(50, 40, payment_id="111", payment_reference="ref-50"),
            _registration(51, 41, payment_id="222", payment_reference="ref-51"),
            _registration(52, 42, payment_id="333", payment_reference="ref-52"),
        ]
        self.registrations_repo.list_refundable.return_value = paid
        self.payment_accounts_service.refund.side_effect = [True, True, False]

        self.sut.cancel_tournament(ORGANIZER, tournament_id=30)

        told = self.refund_notices_service.tell.call_args_list
        self.assertEqual([call.kwargs["registration"] for call in told], paid[:2])
        self.assertEqual(
            {call.kwargs["reason"] for call in told}, {RefundReason.TOURNAMENT_CANCELLED}
        )

    def test_cancel_without_paid_seats_refunds_nothing(self):
        """A tournament nobody paid for cancels with no refund"""
        self.repo.get_by_id.return_value = _tournament(status=TournamentStatus.OPEN)
        self.registrations_repo.list_refundable.return_value = []

        self.sut.cancel_tournament(ORGANIZER, tournament_id=30)

        self.payment_accounts_service.refund.assert_not_called()

    def test_cancel_started_tournament_is_refused(self):
        """A tournament being played cannot be called off mid-round.

        The column is what says it is being played: `in_progress` is written
        by the start route and by nothing else, so this refusal costs one read
        and never depends on the hour the request arrives at.
        """
        self.repo.get_by_id.return_value = _under_way()

        with self.assertRaises(ConflictException):
            self.sut.cancel_tournament(ORGANIZER, tournament_id=30)

        self.repo.update_status.assert_not_called()

    def test_cancel_tournament_whose_dates_passed_still_works(self):
        """An afternoon that was scheduled and never began is called off.

        The end date going by used to refuse this, which left the store that
        found out at six that nobody was coming with a tournament it could
        neither call off nor close — and a field of players unrefunded. The
        organizer never started it, so there is still nothing but a plan to
        undo.
        """
        agora = datetime_utils.now()
        schedule = {
            "starts_at": agora - timedelta(days=3),
            "ends_at": agora - timedelta(days=3) + timedelta(hours=6),
            "registration_closes_at": agora - timedelta(days=4),
        }
        self.repo.get_by_id.return_value = _tournament(
            status=TournamentStatus.OPEN, **schedule
        )

        self.sut.cancel_tournament(ORGANIZER, tournament_id=30)

        self.repo.update_status.assert_called_once_with(
            tournament_id=30, status=TournamentStatus.CANCELLED
        )

    def test_cancel_after_the_deadline_still_works(self):
        """Registrations shut is not the tournament having happened.

        Calling it off the night before, with the list already closed, is
        exactly the case the refund exists for.
        """
        agora = datetime_utils.now()
        schedule = {
            "starts_at": agora + timedelta(hours=5),
            "ends_at": agora + timedelta(hours=11),
            "registration_closes_at": agora - timedelta(hours=1),
        }
        self.repo.get_by_id.return_value = _tournament(
            status=TournamentStatus.OPEN, **schedule
        )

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

    def test_create_tournament_keeps_the_announced_cashback(self):
        """The store credit the organizer advertises is stored as typed"""
        result = self.sut.create_tournament(ORGANIZER, **_create_kwargs(cashback=1000))

        self.assertEqual(result.cashback, 1000)

    def test_create_tournament_without_a_cashback_gives_nothing_back(self):
        """A tournament that advertises nothing back announces zero, never null"""
        result = self.sut.create_tournament(ORGANIZER, **_create_kwargs())

        self.assertEqual(result.cashback, 0)

    def test_update_tournament_changes_the_cashback(self):
        """The organizer may raise or lower what comes back while the tournament is editable"""
        self.repo.get_by_id.return_value = _tournament(cashback=1000)

        result = self.sut.update_tournament(ORGANIZER, 30, cashback=1500)

        self.assertEqual(result.cashback, 1500)

    def test_update_tournament_omitting_the_cashback_keeps_the_stored_one(self):
        """Editing another field must not quietly withdraw the offer"""
        self.repo.get_by_id.return_value = _tournament(cashback=1000)

        result = self.sut.update_tournament(ORGANIZER, 30, name="Cup do Bairro - Final")

        self.assertEqual(result.cashback, 1000)

    def test_update_tournament_can_drop_the_cashback_to_zero(self):
        """Zero is a value and not an omission, so it has to go through"""
        self.repo.get_by_id.return_value = _tournament(cashback=1000)

        result = self.sut.update_tournament(ORGANIZER, 30, cashback=0)

        self.assertEqual(result.cashback, 0)

    def test_the_cashback_leaves_the_entry_fee_alone(self):
        """They are two independent numbers: nothing is deducted from the fee"""
        result = self.sut.create_tournament(
            ORGANIZER, **_create_kwargs(entry_fee=4000, cashback=1000)
        )

        self.assertEqual(result.entry_fee, 4000)
        self.assertEqual(result.cashback, 1000)


class TestFreeTournamentQuota(TestCase):
    """The monthly quota of free tournaments each store gets from the plan"""

    def setUp(self):
        self.repo = MagicMock()
        self.companies_service = MagicMock()
        self.subscriptions_service = MagicMock()

        self.companies_service.has_active_company.return_value = True
        self.companies_service.require_own_company.return_value = _company()
        self._plan(free_tournament_limit=1)
        self.repo.count_free_by_company_in_month.return_value = 0
        self.repo.create.side_effect = lambda tournament: tournament
        self.repo.update.side_effect = lambda tournament: tournament

        self.sut = TournamentsService(
            repo=self.repo,
            companies_service=self.companies_service,
            subscriptions_service=self.subscriptions_service,
            registrations_repo=MagicMock(),
            payment_accounts_service=MagicMock(),
        )

    def _plan(self, free_tournament_limit, name="Básico"):
        """Put the organizer on a plan with this many free tournaments a month."""
        subscription = _subscription()
        subscription.plan = Plan(
            id=1, name=name, price=0, billing_period="monthly",
            free_tournament_limit=free_tournament_limit,
        )
        self.subscriptions_service.get_subscription_by_organizer_id.return_value = (
            subscription
        )

    def test_create_free_tournament_with_room_in_the_month(self):
        """Under the limit the free tournament is created, counted for its store"""
        result = self.sut.create_tournament(ORGANIZER, **_create_kwargs(entry_fee=0))

        self.assertEqual(result.entry_fee, 0)
        self.repo.create.assert_called_once()
        kwargs = self.repo.count_free_by_company_in_month.call_args.kwargs
        self.assertEqual(kwargs["company_id"], 10)
        self.assertEqual(kwargs["moment"].month, datetime_utils.now().month)

    def test_create_free_tournament_locks_the_store_before_counting(self):
        """The count is only good under the lock of the store, as in the batch"""
        calls = MagicMock()
        calls.attach_mock(self.repo.lock_company, "lock")
        calls.attach_mock(self.repo.count_free_by_company_in_month, "count")
        calls.attach_mock(self.repo.create, "create")

        self.sut.create_tournament(ORGANIZER, **_create_kwargs(entry_fee=0))

        self.assertEqual([call[0] for call in calls.mock_calls], ["lock", "count", "create"])
        self.repo.lock_company.assert_called_once_with(company_id=10)
        self.repo.release.assert_not_called()

    def test_create_free_tournament_refused_by_the_quota_releases_the_lock(self):
        """The refusal ends the transaction instead of holding the row of the store"""
        self.repo.count_free_by_company_in_month.return_value = 1

        with self.assertRaises(ConflictException):
            self.sut.create_tournament(ORGANIZER, **_create_kwargs(entry_fee=0))

        self.repo.release.assert_called_once_with()

    def test_create_free_tournament_failing_to_store_releases_the_lock(self):
        """A failure of the write frees the store row too"""
        self.repo.create.side_effect = RepositoryException("boom")

        with self.assertRaises(RepositoryException):
            self.sut.create_tournament(ORGANIZER, **_create_kwargs(entry_fee=0))

        self.repo.release.assert_called_once_with()

    def test_create_paid_tournament_takes_no_lock(self):
        """A paid tournament counts nothing, so it holds no row of the store"""
        self.sut.create_tournament(ORGANIZER, **_create_kwargs(entry_fee=4000))

        self.repo.lock_company.assert_not_called()
        self.repo.release.assert_not_called()

    def test_create_free_tournament_with_the_quota_used_up(self):
        """At the limit the refusal is a 409 the screen can read without the sentence"""
        self.repo.count_free_by_company_in_month.return_value = 1

        with self.assertRaises(ConflictException) as refused:
            self.sut.create_tournament(ORGANIZER, **_create_kwargs(entry_fee=0))

        self.assertEqual(refused.exception.status_code, 409)
        self.assertEqual(refused.exception.reason, "free_tournament_limit_reached")
        self.assertEqual(
            refused.exception.details, {"planName": "Básico", "freeTournamentLimit": 1}
        )
        self.assertIn("Básico", refused.exception.error_message)
        self.repo.create.assert_not_called()

    def test_create_free_tournament_on_normal_takes_two(self):
        """Normal allows a second free tournament and refuses the third"""
        self._plan(free_tournament_limit=2, name="Normal")

        self.repo.count_free_by_company_in_month.return_value = 1
        self.sut.create_tournament(ORGANIZER, **_create_kwargs(entry_fee=0))

        self.repo.count_free_by_company_in_month.return_value = 2
        with self.assertRaises(ConflictException):
            self.sut.create_tournament(ORGANIZER, **_create_kwargs(entry_fee=0))

        self.repo.create.assert_called_once()

    def test_create_free_tournament_on_unlimited_plan(self):
        """A plan with no limit never counts"""
        self._plan(free_tournament_limit=None, name="Gold")

        self.sut.create_tournament(ORGANIZER, **_create_kwargs(entry_fee=0))

        self.repo.count_free_by_company_in_month.assert_not_called()
        self.repo.create.assert_called_once()

    def test_create_paid_tournament_ignores_the_quota(self):
        """A paid tournament is not affected by a used-up quota"""
        self.repo.count_free_by_company_in_month.return_value = 5

        self.sut.create_tournament(ORGANIZER, **_create_kwargs(entry_fee=4000))

        self.repo.count_free_by_company_in_month.assert_not_called()
        self.repo.create.assert_called_once()

    def test_update_paid_to_free_with_the_quota_used_up(self):
        """Turning a paid tournament free takes a slot, so a full month refuses it"""
        self.repo.get_by_id.return_value = _tournament(entry_fee=4000)
        self.repo.count_free_by_company_in_month.return_value = 1

        with self.assertRaises(ConflictException) as refused:
            self.sut.update_tournament(ORGANIZER, 30, entry_fee=0)

        self.assertEqual(refused.exception.reason, "free_tournament_limit_reached")
        self.subscriptions_service.get_subscription_by_organizer_id.assert_called_once_with(
            ORGANIZER_ID
        )
        self.repo.update.assert_not_called()

    def test_update_paid_to_free_with_room_in_the_month(self):
        """Under the limit the tournament becomes free"""
        self.repo.get_by_id.return_value = _tournament(entry_fee=4000)

        result = self.sut.update_tournament(ORGANIZER, 30, entry_fee=0)

        self.assertEqual(result.entry_fee, 0)
        self.assertEqual(
            self.repo.count_free_by_company_in_month.call_args.kwargs["company_id"], 10
        )

    def test_update_paid_to_free_counts_the_month_of_its_creation(self):
        """A paid draft of last month turned free today counts against last month"""
        created_at = datetime_utils.now().replace(microsecond=0) - timedelta(days=40)
        self.repo.get_by_id.return_value = _tournament(entry_fee=4000, created_at=created_at)

        self.sut.update_tournament(ORGANIZER, 30, entry_fee=0)

        self.assertEqual(
            self.repo.count_free_by_company_in_month.call_args.kwargs["moment"], created_at
        )

    def test_update_of_a_free_tournament_does_not_count_itself(self):
        """Editing a tournament that is already free takes no new slot"""
        self.repo.get_by_id.return_value = _tournament(entry_fee=0)
        self.repo.count_free_by_company_in_month.return_value = 1

        result = self.sut.update_tournament(ORGANIZER, 30, name="Cup Gratuita")

        self.assertEqual(result.name, "Cup Gratuita")
        self.repo.count_free_by_company_in_month.assert_not_called()

    def test_update_free_to_paid_ignores_the_quota(self):
        """Charging an entry fee frees a slot and is never refused by the quota"""
        self.repo.get_by_id.return_value = _tournament(entry_fee=0)
        self.repo.count_free_by_company_in_month.return_value = 1

        result = self.sut.update_tournament(ORGANIZER, 30, entry_fee=2000)

        self.assertEqual(result.entry_fee, 2000)
        self.repo.count_free_by_company_in_month.assert_not_called()


class _FinishTournamentTestCase(TestCase):
    """A tournament that has been played, ready to be closed.

    `tournament_overrides` is what the suite needs the stored tournament to say
    beyond having happened — the announced cashback, for the suite about the
    credit it hands out.

    Five active players, because that is the turnout floor a cup needs before
    it pays anything: without them every one of these tests would be measuring
    the floor instead of the table it is asking about.
    """

    tournament_overrides: dict = {}

    def setUp(self):
        self.repo = MagicMock()
        self.registrations_repo = MagicMock()
        self.subscriptions_service = MagicMock()

        self.subscriptions_service.get_subscription_by_organizer_id.return_value = (
            _subscription()
        )
        self.repo.get_by_id.return_value = _under_way(**self.tournament_overrides)
        self.repo.finish.side_effect = lambda tournament_id, awards, credit_entries: (
            _played(status=TournamentStatus.FINISHED)
        )
        self.registrations_repo.list_by_tournament.return_value = [
            _registration(50 + i, 40 + i) for i in range(5)
        ]

        self.achievements_service = MagicMock()
        self.sut = TournamentsService(
            repo=self.repo,
            companies_service=MagicMock(),
            subscriptions_service=self.subscriptions_service,
            registrations_repo=self.registrations_repo,
            payment_accounts_service=MagicMock(),
            achievements_service=self.achievements_service,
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
        """The awards the service handed to the repository, whole field."""
        return self.repo.finish.call_args.kwargs["awards"]


class TestFinishTournament(_FinishTournamentTestCase):
    """Closing a tournament: the standings, the points and the one-way door"""

    def _placed(self) -> list:
        """Only the awards that carry a placement, in the order they arrived."""
        return [award for award in self._awards() if award.placement is not None]

    def test_finishing_pays_the_points_of_the_category(self):
        """A cup doubles the base, so first place is worth 200"""
        self._finish((50, 1), (51, 2))

        placed = self._placed()
        self.assertEqual([award.registration_id for award in placed], [50, 51])
        self.assertEqual([award.player_id for award in placed], [40, 41])
        self.assertEqual([award.placement for award in placed], [1, 2])
        self.assertEqual([award.points for award in placed], [200, 140])

    def test_the_whole_active_field_is_priced_and_not_only_the_podium(self):
        """Coins are paid for playing, so everybody who played gets a row"""
        self._finish((50, 1), (51, 2))

        awards = self._awards()
        self.assertEqual([award.registration_id for award in awards], [50, 51, 52, 53, 54])
        self.assertEqual(
            [award.placement for award in awards], [1, 2, None, None, None]
        )
        self.assertEqual([award.points for award in awards], [200, 140, 0, 0, 0])

    def test_the_points_follow_the_category_of_the_tournament(self):
        """The same standings in a regional are worth three times the base"""
        self.repo.get_by_id.return_value = _under_way(
            category=TournamentCategory.REGIONAL
        )

        self._finish((50, 1), (51, 5))

        self.assertEqual([award.points for award in self._placed()], [300, 75])

    def test_finishing_answers_the_stored_tournament(self):
        """The screen reloads from the answer, so it has to be the stored one"""
        result = self._finish((50, 1))

        self.assertEqual(result.status, TournamentStatus.FINISHED)
        self.assertEqual(self.repo.finish.call_args.kwargs["tournament_id"], 30)

    def test_a_partial_list_is_accepted(self):
        """A tournament with three players has no fourth place"""
        self._finish((50, 1), (51, 2), (52, 3))

        self.assertEqual(len(self._placed()), 3)

    def test_an_empty_list_still_closes_the_tournament(self):
        """A tournament nobody scored in is still a tournament that ended"""
        result = self._finish()

        self.assertEqual(self._placed(), [])
        self.assertEqual([award.points for award in self._awards()], [0] * 5)
        self.assertEqual(result.status, TournamentStatus.FINISHED)

    def test_a_started_tournament_whose_dates_passed_still_finishes(self):
        """The rule the organizer asked for: the standings go in the next day.

        Two days after the last round, and the door is still open, because the
        clock never had a say in closing it either: what opened it was the
        start, and only typing the standings or calling the tournament off
        shuts it again.
        """
        self.repo.get_by_id.return_value = _under_way(**_played_schedule(hours_ago=48))

        self._finish((50, 1))

        self.repo.finish.assert_called_once()

    def test_a_tournament_nobody_started_cannot_be_finished_however_late(self):
        """The other side of the same change, where the old rule said yes.

        Dates two days behind it and the column still `open`: the afternoon
        was a plan nobody carried out, so there are no standings to type. The
        organizer of a day that really was played starts it first — the batch
        check-in is there to mark the whole field present in one go — and that
        way a tournament reading `finished` always means an afternoon that
        somebody confirmed happened.
        """
        self.repo.get_by_id.return_value = _played(**_played_schedule(hours_ago=48))

        with self.assertRaises(ConflictException):
            self._finish((50, 1))

        self.repo.finish.assert_not_called()

    def test_a_tournament_of_another_organizer_is_not_found(self):
        """A tournament of somebody else answers 404, like the rest of the API"""
        self.repo.get_by_id.return_value = _under_way(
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

        self.assertEqual(self._placed()[0].points, 200)

    def test_a_turnout_below_the_floor_pays_nothing(self):
        """Four players in a cup record their places and score zero.

        Without this, two friends could open a "regional", hand the winner
        300 points and climb the ranking without playing anyone.
        """
        self.registrations_repo.list_by_tournament.return_value = [
            _registration(50 + i, 40 + i) for i in range(4)
        ]

        self._finish((50, 1), (51, 2))

        self.assertEqual([award.points for award in self._awards()], [0, 0, 0, 0])

    def test_a_turnout_below_the_floor_still_records_the_standings(self):
        """The tournament happened: who won is a fact worth keeping"""
        self.registrations_repo.list_by_tournament.return_value = [
            _registration(50 + i, 40 + i) for i in range(4)
        ]

        self._finish((50, 1), (51, 2))

        self.assertEqual([award.placement for award in self._placed()], [1, 2])
        self.repo.finish.assert_called_once()

    def test_casual_has_no_floor(self):
        """A weeknight casual with three people still pays its small points"""
        self.repo.get_by_id.return_value = _under_way(
            category=TournamentCategory.CASUAL
        )
        self.registrations_repo.list_by_tournament.return_value = [
            _registration(50 + i, 40 + i) for i in range(3)
        ]

        self._finish((50, 1))

        self.assertEqual(self._placed()[0].points, 50)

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

        self.assertEqual(self._placed()[0].points, 0)

    def test_the_registrations_are_read_once_for_the_whole_list(self):
        """Five placements are five rows of one read, not five reads"""
        self.registrations_repo.list_by_tournament.return_value = [
            _registration(50 + i, 40 + i) for i in range(5)
        ]

        self._finish((50, 1), (51, 2), (52, 3), (53, 4), (54, 5))

        self.registrations_repo.list_by_tournament.assert_called_once_with(
            tournament_id=30
        )


class TestFinishTournamentAchievements(_FinishTournamentTestCase):
    """After the close commits, the players are counted for the items they earned"""

    def test_the_players_who_played_are_counted_after_the_close(self):
        """One call, with the whole active field and not only the placed"""
        self._finish((50, 1))

        self.achievements_service.grant_for_players.assert_called_once()
        player_ids = self.achievements_service.grant_for_players.call_args.args[0]
        self.assertEqual(sorted(player_ids), sorted(award.player_id for award in self._awards()))
        self.assertEqual(len(player_ids), 5)

    def test_a_failure_in_the_count_does_not_undo_the_close(self):
        """The tournament is closed and answered as such; the error is only logged"""
        self.achievements_service.grant_for_players.side_effect = RuntimeError("db down")

        with self.assertLogs("application.services.tournaments_service", "ERROR"):
            result = self._finish((50, 1))

        self.assertEqual(result.status, TournamentStatus.FINISHED)

    def test_a_tournament_that_was_already_closed_counts_nobody(self):
        """The close that lost the race pays nothing, and so counts nothing"""
        self.repo.finish.side_effect = None
        self.repo.finish.return_value = None

        with self.assertRaises(ConflictException):
            self._finish((50, 1))

        self.achievements_service.grant_for_players.assert_not_called()


class TestFinishRefusalSentences(_FinishTournamentTestCase):
    """Each refusal to close a tournament says which door is shut.

    All three answer 409, so the status code cannot tell them apart and the
    sentence is the whole signal. And the sentences are not interchangeable:
    "it was already closed" and "it never started" are opposite problems, and
    the organizer does opposite things about them — one goes and reads the
    standings that were already paid, the other starts the afternoon that was
    played and types them in.

    Which is why the three guards are pinned here one by one. Drop any of
    them and the question falls through to the next check, which still refuses
    with a 409 — nothing a status assertion would notice — but refuses with
    the wrong explanation.
    """

    def _refusal_sentence(self) -> str:
        """The sentence the refused close answered with."""
        with self.assertRaises(ConflictException) as caught:
            self._finish((50, 1))

        self.repo.finish.assert_not_called()

        return caught.exception.error_message

    def test_a_finished_tournament_is_told_it_was_already_finished(self):
        """Not "it has not started": it started, it ended, and it was paid"""
        self.repo.get_by_id.return_value = _played(status=TournamentStatus.FINISHED)

        self.assertEqual(
            self._refusal_sentence(), "This tournament was already finished."
        )

    def test_a_cancelled_tournament_is_told_it_was_cancelled(self):
        """The afternoon was called off and refunded, which is its own answer"""
        self.repo.get_by_id.return_value = _played(status=TournamentStatus.CANCELLED)

        self.assertEqual(
            self._refusal_sentence(), "A cancelled tournament cannot be finished."
        )

    def test_a_tournament_nobody_started_is_told_to_start_it_first(self):
        """The one refusal with a way out, so it has to name the way out"""
        self.repo.get_by_id.return_value = _played(**_played_schedule(hours_ago=48))

        self.assertEqual(
            self._refusal_sentence(),
            "Only a tournament that has already started can be finished.",
        )


class TestFinishTournamentCoins(_FinishTournamentTestCase):
    """The coins a closing tournament credits, which the profile shop spends"""

    def _coins_by_registration(self) -> dict:
        """What each registration was credited, by registration id."""
        return {award.registration_id: award.coins for award in self._awards()}

    def test_participation_pays_the_weight_of_the_category(self):
        """A cup is worth 10 x 2, before any placement bonus.

        Nobody placed here, and they all still turned up on a Tuesday night,
        so the whole field is credited.
        """
        self._finish()

        self.assertEqual(self._coins_by_registration(), dict.fromkeys(range(50, 55), 20))

    def test_the_placement_bonus_is_added_on_top_of_participation(self):
        """First place in a cup is 20 for playing plus 25 for winning"""
        self._finish((50, 1), (51, 2), (52, 3), (53, 4), (54, 5))

        self.assertEqual(
            self._coins_by_registration(),
            {50: 45, 51: 35, 52: 30, 53: 25, 54: 23},
        )

    def test_the_bonus_is_flat_across_the_categories(self):
        """A regional pays more for playing, and the same 25 for winning"""
        self.repo.get_by_id.return_value = _under_way(
            category=TournamentCategory.REGIONAL
        )

        self._finish((50, 1))

        self.assertEqual(self._coins_by_registration()[50], 55)

    def test_a_casual_night_pays_the_smallest_participation(self):
        """Half the weight, rounded: five coins for turning up"""
        self.repo.get_by_id.return_value = _under_way(category=TournamentCategory.CASUAL)

        self._finish((50, 1))

        self.assertEqual(self._coins_by_registration(), {50: 30, 51: 5, 52: 5,
                                                         53: 5, 54: 5})

    def test_a_turnout_below_the_floor_mints_no_coins_at_all(self):
        """Two friends must not be able to manufacture shop currency"""
        self.registrations_repo.list_by_tournament.return_value = [
            _registration(50, 40),
            _registration(51, 41),
        ]

        self._finish((50, 1), (51, 2))

        self.assertEqual(self._coins_by_registration(), {50: 0, 51: 0})

    def test_casual_has_no_floor_for_coins_either(self):
        """The floor is one rule, read once, and casual is outside it"""
        self.repo.get_by_id.return_value = _under_way(category=TournamentCategory.CASUAL)
        self.registrations_repo.list_by_tournament.return_value = [
            _registration(50, 40),
            _registration(51, 41),
        ]

        self._finish((50, 1))

        self.assertEqual(self._coins_by_registration(), {50: 30, 51: 5})

    def test_whoever_did_not_play_earns_nothing(self):
        """Cancelled, waitlisted and still holding a seat get no row at all"""
        self.registrations_repo.list_by_tournament.return_value = [
            _registration(50 + i, 40 + i) for i in range(5)
        ] + [
            _registration(60, 50, status=RegistrationStatus.CANCELLED),
            _registration(61, 51, status=RegistrationStatus.WAITLISTED),
            _registration(
                62,
                52,
                status=RegistrationStatus.HELD,
                held_until=datetime_utils.now() + timedelta(minutes=10),
            ),
        ]

        self._finish((50, 1))

        self.assertEqual(sorted(self._coins_by_registration()), [50, 51, 52, 53, 54])

    def test_a_checked_in_player_counts_as_having_played(self):
        """Checking in is how a player walks into the tournament"""
        self.registrations_repo.list_by_tournament.return_value = [
            _registration(50, 40, status=RegistrationStatus.CHECKED_IN)
        ] + [_registration(51 + i, 41 + i) for i in range(4)]

        self._finish()

        self.assertEqual(self._coins_by_registration()[50], 20)

class TestStartTournament(TestCase):
    """Putting a tournament under way, which is the only way into `in_progress`

    `in_progress` used to be derived from the clock, so there was nothing to
    test: the hour of the day decided, and a tournament whose start time had
    come was "being played" whether or not anybody had turned up. It is a
    stored status now, written by one deliberate transition, and everything
    below is a requirement of that transition.
    """

    def setUp(self):
        self.repo = MagicMock()
        self.registrations_repo = MagicMock()

        self.repo.get_by_id.return_value = _played()
        self.repo.start.side_effect = lambda tournament_id: _played(
            status=TournamentStatus.IN_PROGRESS
        )
        self.registrations_repo.list_by_tournament.return_value = [
            _registration(50, 40, status=RegistrationStatus.CHECKED_IN),
            _registration(51, 41, status=RegistrationStatus.CHECKED_IN),
        ]

        self.sut = TournamentsService(
            repo=self.repo,
            companies_service=MagicMock(),
            subscriptions_service=MagicMock(),
            registrations_repo=self.registrations_repo,
            payment_accounts_service=MagicMock(),
        )

    def _start(self) -> Tournament:
        """Start the tournament of the logged-in organizer."""
        return self.sut.start_tournament(ORGANIZER, tournament_id=30)

    def _refusal(self) -> ConflictException:
        """The conflict the start answered with."""
        with self.assertRaises(ConflictException) as caught:
            self._start()

        return caught.exception

    def _pending(self, players: int) -> None:
        """Seat `players` confirmed players who have not checked in."""
        self.registrations_repo.list_by_tournament.return_value = [
            _registration(50 + index, 40 + index) for index in range(players)
        ]

    def _refusal_for_an_open_list(self) -> ConflictException:
        """Refuse a tournament whose sign-ups have not closed yet.

        Its start time is necessarily ahead too: the validation keeps the
        deadline at or before the start, so these two requirements can only
        ever fail together, which is exactly why one of them is not enough of
        an answer.
        """
        reference = datetime_utils.now()
        self.repo.get_by_id.return_value = _tournament(
            status=TournamentStatus.OPEN,
            starts_at=reference + timedelta(days=2),
            ends_at=reference + timedelta(days=2, hours=6),
            registration_closes_at=reference + timedelta(days=1),
        )

        return self._refusal()

    def test_starting_with_every_requirement_met(self):
        """The whole point: the organizer says the first round is on, and the
        status is written. Nothing but this route ever writes it, so a
        tournament reading `in_progress` is a tournament somebody started with
        the field complete in front of them."""
        started = self._start()

        self.repo.start.assert_called_once_with(tournament_id=30)
        self.assertEqual(started.status, TournamentStatus.IN_PROGRESS)

    def test_one_player_without_a_check_in_refuses_the_start(self):
        """The requirement that fails in practice: a single player not turning
        up is enough, and the organizer must not be able to start a tournament
        whose field is not the field that is in the store."""
        self.registrations_repo.list_by_tournament.return_value = [
            _registration(50, 40, status=RegistrationStatus.CHECKED_IN),
            _registration(51, 41),
        ]

        refusal = self._refusal()

        self.assertEqual(refusal.reason, "registrations_not_checked_in")
        self.repo.start.assert_not_called()

    def test_the_check_in_refusal_counts_how_many_are_missing(self):
        """A bare "it cannot be started" sends the organizer hunting through
        the list. The count is what makes the message actionable, and it is
        the number the screen prints."""
        self._pending(3)

        details = self._refusal().details

        self.assertEqual(details["pendingCheckIns"], 3)
        self.assertEqual(details["activeRegistrations"], 3)

    def test_the_check_in_refusal_names_the_players(self):
        """A count alone still means reading 32 rows to find three names. The
        payload carries who is missing, with the registration id the screen
        acts on, so it can write the sentence and offer the check-in."""
        self._pending(2)

        details = self._refusal().details

        self.assertEqual(
            details["pendingPlayers"],
            [
                {"registrationId": 50, "playerId": 40, "playerName": "Jogador 40"},
                {"registrationId": 51, "playerId": 41, "playerName": "Jogador 41"},
            ],
        )
        self.assertFalse(details["pendingPlayersTruncated"])

    def test_the_named_players_are_cut_and_the_count_stays_whole(self):
        """A tournament of 64 with half the field absent must not dump 32
        names into an error payload. The list stops at ten and says so; the
        count is always the real total, which is what the screen sums with to
        write "and 22 others"."""
        self._pending(12)

        details = self._refusal().details

        self.assertEqual(details["pendingCheckIns"], 12)
        self.assertEqual(len(details["pendingPlayers"]), 10)
        self.assertTrue(details["pendingPlayersTruncated"])

    def test_the_named_players_keep_the_order_people_signed_up_in(self):
        """The sentence must not reshuffle itself between two clicks, and the
        order it reads in is the order the screen already lists: oldest
        sign-up first, which is the order the query answers in."""
        self._pending(12)

        details = self._refusal().details

        self.assertEqual(
            [player["registrationId"] for player in details["pendingPlayers"]],
            list(range(50, 60)),
        )

    def test_starting_before_the_start_time_is_refused(self):
        """A tournament cannot be under way before its own first round"""
        reference = datetime_utils.now()
        self.repo.get_by_id.return_value = _tournament(
            status=TournamentStatus.OPEN,
            starts_at=reference + timedelta(hours=5),
            ends_at=reference + timedelta(hours=11),
            registration_closes_at=reference - timedelta(hours=1),
        )

        refusal = self._refusal()

        self.assertEqual(refusal.reason, "before_start_time")
        self.assertEqual(refusal.details["reasons"], ["before_start_time"])
        self.repo.start.assert_not_called()

    def test_starting_while_the_registrations_are_open_is_refused(self):
        """The field has to be final before the first round: somebody signing
        up after the start would be joining a tournament already under way."""
        refusal = self._refusal_for_an_open_list()

        self.assertEqual(refusal.reason, "registrations_still_open")
        self.repo.start.assert_not_called()

    def test_every_failing_requirement_is_reported_at_once(self):
        """An organizer told only about the deadline, who then discovers three
        missing check-ins on the next click, has been sent to look twice for
        what one read already knew. The refusal lists them all, and `reason`
        stays the first, so a screen can switch on one value."""
        refusal = self._refusal_for_an_open_list()

        self.assertEqual(
            refusal.details["reasons"],
            ["registrations_still_open", "before_start_time"],
        )

    def test_a_tournament_nobody_signed_up_for_cannot_be_started(self):
        """There is no tournament to play. It is also the case the check-in
        rule would otherwise pass in silence: an empty field has nobody
        missing a check-in, so "everybody checked in" would be true of it."""
        self.registrations_repo.list_by_tournament.return_value = []

        refusal = self._refusal()

        self.assertEqual(refusal.reason, "no_registrations")
        self.repo.start.assert_not_called()

    def test_a_cancelled_registration_does_not_hold_the_start_back(self):
        """Somebody who gave the seat back is not a player of the tournament,
        and waiting for their check-in would mean a tournament can never start
        once one player drops out."""
        self.registrations_repo.list_by_tournament.return_value = [
            _registration(50, 40, status=RegistrationStatus.CHECKED_IN),
            _registration(51, 41, status=RegistrationStatus.CANCELLED),
        ]

        started = self._start()

        self.repo.start.assert_called_once_with(tournament_id=30)
        self.assertEqual(started.status, TournamentStatus.IN_PROGRESS)

    def test_the_queue_is_not_part_of_the_field_either(self):
        """A waitlisted player never had a seat, and a held one never
        confirmed it. `Registration.is_active` is the rule, the same one the
        standings and the seat count read, so the four statuses cannot drift
        apart between screens."""
        self.registrations_repo.list_by_tournament.return_value = [
            _registration(50, 40, status=RegistrationStatus.CHECKED_IN),
            _registration(51, 41, status=RegistrationStatus.WAITLISTED),
            _registration(
                52,
                42,
                status=RegistrationStatus.HELD,
                held_until=datetime_utils.now() + timedelta(minutes=10),
            ),
        ]

        self._start()

        self.repo.start.assert_called_once_with(tournament_id=30)

    def test_a_tournament_of_only_waitlisted_players_has_no_field(self):
        """Nobody holds a seat, so there is nobody to play"""
        self.registrations_repo.list_by_tournament.return_value = [
            _registration(50, 40, status=RegistrationStatus.WAITLISTED)
        ]

        self.assertEqual(self._refusal().reason, "no_registrations")

    def test_a_tournament_of_another_organizer_is_not_found(self):
        """The start is as private as the tournament it belongs to"""
        self.repo.get_by_id.return_value = _played(
            company=_company(organizer_id=OTHER_ORGANIZER_ID)
        )

        with self.assertRaises(NotFoundException):
            self._start()

        self.repo.start.assert_not_called()

    def test_a_missing_tournament_is_not_found(self):
        """Nothing to start"""
        self.repo.get_by_id.return_value = None

        with self.assertRaises(NotFoundException):
            self._start()

    def test_starting_twice_starts_it_once(self):
        """Two clicks on the button cannot put a tournament under way twice.

        The second call is refused by the conditional update and not by the
        read before it: both calls read the same `open` row, which is exactly
        the race the row count is there to settle.
        """
        self.repo.start.side_effect = [
            _played(status=TournamentStatus.IN_PROGRESS),
            None,
        ]

        self._start()
        refusal = self._refusal()

        self.assertEqual(refusal.reason, "tournament_already_started")
        self.assertEqual(self.repo.start.call_count, 2)

    def test_a_tournament_already_under_way_is_refused_before_any_write(self):
        """The ordinary second click, a page reload later: the column already
        says `in_progress`, so the refusal costs nothing."""
        self.repo.get_by_id.return_value = _played(status=TournamentStatus.IN_PROGRESS)

        refusal = self._refusal()

        self.assertEqual(refusal.reason, "tournament_already_started")
        self.repo.start.assert_not_called()

    def test_a_draft_cannot_be_started(self):
        """Nobody could have signed up for it, let alone checked in"""
        self.repo.get_by_id.return_value = _played(status=TournamentStatus.DRAFT)

        self.assertEqual(self._refusal().reason, "tournament_not_published")

    def test_a_cancelled_tournament_cannot_be_started(self):
        """It was called off and everybody was refunded"""
        self.repo.get_by_id.return_value = _played(status=TournamentStatus.CANCELLED)

        self.assertEqual(self._refusal().reason, "tournament_cancelled")

    def test_a_finished_tournament_cannot_be_started(self):
        """The points were already paid"""
        self.repo.get_by_id.return_value = _played(status=TournamentStatus.FINISHED)

        self.assertEqual(self._refusal().reason, "tournament_finished")

    def test_a_state_refusal_carries_no_list_of_requirements(self):
        """A cancelled tournament will not be started today whatever its
        check-ins say, so there is nothing for the organizer to go and fix and
        nothing to list. The screen reads one reason and writes one sentence."""
        self.repo.get_by_id.return_value = _played(status=TournamentStatus.CANCELLED)

        self.assertIsNone(self._refusal().details)

    def test_the_clock_alone_never_puts_a_tournament_in_progress(self):
        """The rule the whole change rests on, read from the service side: the
        tournament of this suite has its start time an hour behind it, every
        player is checked in, and it still reads `closed` until the route is
        called. Before, the clock had already moved it on."""
        self.assertEqual(
            self.repo.get_by_id.return_value.effective_status(),
            TournamentStatus.CLOSED,
        )


class TestFinishTournamentStoreCredit(_FinishTournamentTestCase):
    """The store credit a closing tournament hands out

    Cashback and prizes paid in credit are born here, in the transaction that
    writes the points and the coins, and they are movements of
    `store_credit_entry` rather than a balance anybody keeps. These tests pin
    who gets one, for how much, and which rules of the ranking do not reach
    them.
    """

    tournament_overrides = {"cashback": 1000}

    def _credit_entries(self) -> list:
        """The movements the service handed to the repository."""
        return self.repo.finish.call_args.kwargs["credit_entries"]

    def _by_reason(self, reason: StoreCreditReason) -> list:
        """Only the movements of one reason, in the order they were built."""
        return [entry for entry in self._credit_entries() if entry.reason == reason]

    def test_the_cashback_reaches_everybody_who_played(self):
        """It is a term of the offer, not a reward for finishing well"""
        self._finish((50, 1), (51, 2))

        cashback = self._by_reason(StoreCreditReason.TOURNAMENT_CASHBACK)

        self.assertEqual([entry.player_id for entry in cashback], [40, 41, 42, 43, 44])
        self.assertEqual({entry.amount_cents for entry in cashback}, {1000})

    def test_the_cashback_is_credited_at_the_company_hosting_it(self):
        """The credit is spent over a counter, and this is the counter"""
        self._finish()

        self.assertEqual({entry.company_id for entry in self._credit_entries()}, {10})

    def test_every_movement_names_the_tournament_and_no_author(self):
        """Nobody keyed these in: the closing transaction wrote them"""
        self._finish((50, 1))

        for entry in self._credit_entries():
            self.assertEqual(entry.tournament_id, 30)
            self.assertIsNone(entry.created_by)
            self.assertIsNone(entry.note)

    def test_whoever_did_not_play_gets_no_cashback(self):
        """A cancelled seat was given back, and a queued one never had it"""
        self.registrations_repo.list_by_tournament.return_value = [
            _registration(50 + i, 40 + i) for i in range(5)
        ] + [
            _registration(60, 50, status=RegistrationStatus.CANCELLED),
            _registration(61, 51, status=RegistrationStatus.WAITLISTED),
        ]

        self._finish((50, 1))

        players = {entry.player_id for entry in self._credit_entries()}

        self.assertNotIn(50, players)
        self.assertNotIn(51, players)

    def test_a_tournament_without_cashback_credits_nothing_for_playing(self):
        """Zero is not an offer, and a movement of zero moves nothing"""
        self.repo.get_by_id.return_value = _under_way(cashback=0)

        self._finish((50, 1))

        self.assertEqual(self._credit_entries(), [])

    def test_a_prize_paid_in_credit_goes_to_the_placement_that_won_it(self):
        """The other half of what a close hands out"""
        self.repo.get_by_id.return_value = _under_way(
            cashback=0, prizes=[_store_credit(1, 30000), _store_credit(2, 15000)]
        )

        self._finish((50, 1), (51, 2), (52, 3))

        prizes = self._by_reason(StoreCreditReason.TOURNAMENT_PRIZE)

        self.assertEqual([entry.player_id for entry in prizes], [40, 41])
        self.assertEqual([entry.amount_cents for entry in prizes], [30000, 15000])

    def test_the_prizes_are_built_in_placement_order(self):
        """So the statement of a tournament reads first place first"""
        self.repo.get_by_id.return_value = _under_way(
            cashback=0, prizes=[_store_credit(1, 30000), _store_credit(2, 15000)]
        )

        self._finish((51, 2), (50, 1))

        self.assertEqual(
            [entry.amount_cents for entry in self._credit_entries()], [30000, 15000]
        )

    def test_a_prize_of_money_or_a_product_credits_nothing(self):
        """Those are handed over at the counter, not as credit"""
        self.repo.get_by_id.return_value = _under_way(
            cashback=0, prizes=[_money(1, 30000), _product(2, "Booster box")]
        )

        self._finish((50, 1), (51, 2))

        self.assertEqual(self._credit_entries(), [])

    def test_a_placement_nobody_reached_pays_no_prize(self):
        """A tournament of four players has no fifth place to credit"""
        self.repo.get_by_id.return_value = _under_way(
            cashback=0, prizes=[_store_credit(5, 5000)]
        )

        self._finish((50, 1))

        self.assertEqual(self._credit_entries(), [])

    def test_the_champion_takes_the_cashback_and_the_prize(self):
        """Two movements, because they are two different promises"""
        self.repo.get_by_id.return_value = _under_way(
            cashback=1000, prizes=[_store_credit(1, 30000)]
        )

        self._finish((50, 1))

        mine = [
            entry for entry in self._credit_entries() if entry.player_id == 40
        ]

        self.assertEqual(
            [(entry.reason, entry.amount_cents) for entry in mine],
            [
                (StoreCreditReason.TOURNAMENT_CASHBACK, 1000),
                (StoreCreditReason.TOURNAMENT_PRIZE, 30000),
            ],
        )

    def test_the_turnout_floor_does_not_withhold_the_cashback(self):
        """The floor guards the leaderboard, not money the player paid for.

        Two friends cannot mint ranking points or coins, and that is the whole
        purpose of the floor. Cashback is a term of the offer they paid an
        entry fee against, so withholding it would be the platform keeping
        somebody else's money.
        """
        self.repo.get_by_id.return_value = _under_way(
            cashback=1000, prizes=[_store_credit(1, 30000)]
        )
        self.registrations_repo.list_by_tournament.return_value = [
            _registration(50, 40),
            _registration(51, 41),
        ]

        self._finish((50, 1), (51, 2))

        self.assertEqual(
            [entry.amount_cents for entry in self._credit_entries()],
            [1000, 1000, 30000],
        )
        # And the same close still pays no points and no coins.
        self.assertEqual(
            {award.points for award in self.repo.finish.call_args.kwargs["awards"]},
            {0},
        )

    def test_closing_a_tournament_twice_credits_nobody_twice(self):
        """The conditional status update in the repository is the guard.

        The service always builds the same movements; what makes the close
        idempotent is that a second call writes nothing at all and answers
        None, which lands here as the 409 the organizer sees.
        """
        self.repo.finish.side_effect = None
        self.repo.finish.return_value = None

        with self.assertRaises(ConflictException):
            self._finish((50, 1))
