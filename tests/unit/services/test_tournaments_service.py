"""
@module: test_tournaments_service
"""

from datetime import datetime, timedelta
from unittest import TestCase
from unittest.mock import MagicMock

from application.domain.enums.card_game import CardGame
from application.domain.enums.subscription_status import SubscriptionStatus
from application.domain.enums.tournament_category import TournamentCategory
from application.domain.enums.tournament_status import TournamentStatus
from application.domain.enums.tournament_structure import TournamentStructure
from application.domain.models.address import Address
from application.domain.models.company import Company
from application.domain.models.organizer import Organizer
from application.domain.models.plan import Plan
from application.domain.models.subscription import Subscription
from application.domain.models.tournament import Tournament
from application.services.tournaments_service import TournamentsService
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
    starts_at = datetime.now().replace(microsecond=0) + timedelta(days=days_ahead)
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


def _subscription(status: SubscriptionStatus = SubscriptionStatus.ACTIVE) -> Subscription:
    """Build a subscription of the logged-in organizer."""
    now = datetime.now()
    return Subscription(
        id=1,
        organizer=ORGANIZER,
        plan=Plan(id=1, name="Normal", price=4990, billing_period="monthly"),
        status=status,
        started_at=now,
        expires_at=now + timedelta(days=30),
        created_at=now,
    )


class TestTournamentsService(TestCase):
    """Test TournamentsService class"""

    def setUp(self):
        self.repo = MagicMock()
        self.companies_service = MagicMock()
        self.subscriptions_service = MagicMock()

        self.companies_service.has_active_company.return_value = True
        self.companies_service.require_own_company.return_value = _company()
        self.subscriptions_service.get_subscription_by_organizer_id.return_value = (
            _subscription()
        )
        self.repo.create.side_effect = lambda tournament: tournament
        self.repo.update.side_effect = lambda tournament: tournament

        self.sut = TournamentsService(
            repo=self.repo,
            companies_service=self.companies_service,
            subscriptions_service=self.subscriptions_service,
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

    def test_list_open_turns_the_page_into_an_offset(self):
        """Page 3 of 20 skips the first 40 tournaments"""
        self.repo.list_open.return_value = []

        self.sut.list_open(game=CardGame.MAGIC, city="Porto Alegre", page=3, page_size=20)

        kwargs = self.repo.list_open.call_args.kwargs
        self.assertEqual(kwargs["offset"], 40)
        self.assertEqual(kwargs["limit"], 20)
        self.assertEqual(kwargs["game"], CardGame.MAGIC)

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
        schedule["registration_closes_at"] = datetime.now() - timedelta(minutes=1)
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
            organizer_id=ORGANIZER_ID, company_id=10, status=None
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
        schedule["registration_closes_at"] = datetime.now() - timedelta(minutes=1)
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
