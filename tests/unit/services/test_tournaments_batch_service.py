"""
@module: test_tournaments_batch_service

The batch creation of pre-release tournaments: one tournament per day, all or
none. The rules of a single day are the ones of create_tournament, so what is
tested here is what the batch adds: the order of the rules, where the refusal
points (`details.dayIndex`), the name, the quota of the whole batch and the
single transaction.
"""

from datetime import datetime, timedelta
from unittest import TestCase
from unittest.mock import MagicMock

from application.domain.enums.card_format import CardFormat
from application.domain.enums.card_game import CardGame
from application.domain.enums.subscription_status import SubscriptionStatus
from application.domain.enums.tournament_category import TournamentCategory
from application.domain.enums.tournament_status import TournamentStatus
from application.domain.enums.tournament_structure import TournamentStructure
from application.domain.models.plan import Plan
from application.domain.models.tournament_day import TournamentDay
from application.services.tournaments_service import TournamentsService
from utils import datetime_utils
from utils.exceptions.common_exceptions import (
    ConflictException,
    ForbiddenException,
    NotFoundException,
    RepositoryException,
    TournamentException,
    UnprocessableException,
)

from tests.unit.services.test_tournaments_service import (
    ORGANIZER,
    _company,
    _money,
    _product,
    _subscription,
)

LIMIT_REACHED = "free_tournament_limit_reached"


def _day(days_ahead: int, hour: int = 14) -> TournamentDay:
    """Build a consistent day of the batch, `days_ahead` days from today."""
    starts_at = datetime_utils.now().replace(
        hour=hour, minute=0, second=0, microsecond=0
    ) + timedelta(days=days_ahead)

    return TournamentDay(
        starts_at=starts_at,
        ends_at=starts_at + timedelta(hours=6),
        registration_closes_at=starts_at - timedelta(minutes=30),
    )


def _kwargs(**overrides) -> dict:
    """Build the arguments of a valid batch of two paid pre-releases."""
    data = {
        "company_id": 10,
        "name": "Pre-release Phantom Nightmare",
        "game": CardGame.YUGIOH,
        "category": TournamentCategory.PRE_RELEASE,
        "structure": TournamentStructure.SWISS,
        "card_format": CardFormat.YUGIOH_ADVANCED,
        "rounds": 4,
        "max_players": 32,
        "entry_fee": 4000,
        "days": [_day(10), _day(11)],
    }
    data.update(overrides)

    return data


class TestCreateTournamentsBatch(TestCase):
    """Test TournamentsService.create_tournaments_batch"""

    def setUp(self):
        self.repo = MagicMock()
        self.companies_service = MagicMock()
        self.subscriptions_service = MagicMock()
        self.payment_accounts_service = MagicMock()

        self.companies_service.has_active_company.return_value = True
        self.companies_service.require_own_company.return_value = _company()
        self.subscriptions_service.get_subscription_by_organizer_id.return_value = (
            _subscription()
        )
        self.repo.create_batch.side_effect = lambda tournaments: tournaments
        self.repo.count_free_by_company_in_month.return_value = 0

        self.sut = TournamentsService(
            repo=self.repo,
            companies_service=self.companies_service,
            subscriptions_service=self.subscriptions_service,
            registrations_repo=MagicMock(),
            payment_accounts_service=self.payment_accounts_service,
        )

    def _plan(self, free_tournament_limit, name="Normal"):
        """Put the organizer on a plan with this many free tournaments a month."""
        subscription = _subscription()
        subscription.plan = Plan(
            id=1, name=name, price=0, billing_period="monthly",
            free_tournament_limit=free_tournament_limit,
        )
        self.subscriptions_service.get_subscription_by_organizer_id.return_value = (
            subscription
        )

    def _refused(self, exception_type, **overrides):
        """Run a batch that has to be refused and return the refusal."""
        with self.assertRaises(exception_type) as refusal:
            self.sut.create_tournaments_batch(ORGANIZER, **_kwargs(**overrides))

        return refusal.exception

    def _assert_nothing_stored(self):
        """No tournament reached the repository."""
        self.repo.create_batch.assert_not_called()

    def test_every_day_becomes_a_draft_of_the_chosen_company(self):
        """One tournament per day, all drafts, each with the dates of its own day"""
        days = [_day(10), _day(12), _day(13)]

        result = self.sut.create_tournaments_batch(ORGANIZER, **_kwargs(days=days))

        self.assertEqual(len(result), 3)
        self.repo.create_batch.assert_called_once()
        for tournament, day in zip(result, days):
            self.assertEqual(tournament.status, TournamentStatus.DRAFT)
            self.assertEqual(tournament.company.id, 10)
            self.assertEqual(tournament.starts_at, day.starts_at)
            self.assertEqual(tournament.ends_at, day.ends_at)
            self.assertEqual(tournament.registration_closes_at, day.registration_closes_at)
            self.assertEqual(tournament.entry_fee, 4000)
            self.assertEqual(tournament.category, TournamentCategory.PRE_RELEASE)

    def test_the_name_carries_the_date_of_the_day_with_an_en_dash(self):
        """`{name} – DD/MM`, with the en dash U+2013 and the day and month padded"""
        days = [
            TournamentDay(
                starts_at=start,
                ends_at=start + timedelta(hours=6),
                registration_closes_at=start - timedelta(hours=1),
            )
            for start in (datetime(2099, 3, 5, 14), datetime(2099, 12, 31, 14))
        ]

        result = self.sut.create_tournaments_batch(
            ORGANIZER, **_kwargs(name="Pre-release", days=days)
        )

        self.assertEqual(
            [t.name for t in result],
            ["Pre-release – 05/03", "Pre-release – 31/12"],
        )

    def test_the_same_day_and_month_in_different_years_repeat_the_name(self):
        """Only `dd/mm` goes in the name, so 15/11 of two years share it, and that is accepted"""
        days = [
            TournamentDay(
                starts_at=start,
                ends_at=start + timedelta(hours=6),
                registration_closes_at=start - timedelta(hours=1),
            )
            for start in (datetime(2098, 11, 15, 14), datetime(2099, 11, 15, 14))
        ]

        result = self.sut.create_tournaments_batch(
            ORGANIZER, **_kwargs(name="Pre-release", days=days)
        )

        self.assertEqual(
            [t.name for t in result], ["Pre-release – 15/11", "Pre-release – 15/11"]
        )
        self.assertEqual([t.starts_at.year for t in result], [2098, 2099])

    def test_a_name_of_247_characters_still_fits_the_column(self):
        """The suffix is 8 characters, which is why the request stops at 247"""
        result = self.sut.create_tournaments_batch(ORGANIZER, **_kwargs(name="N" * 247))

        for tournament in result:
            self.assertEqual(len(tournament.name), 255)

    def test_the_answer_is_ordered_by_start_whatever_the_order_of_the_body(self):
        """The body order decides what is validated first, not what is answered"""
        days = [_day(12), _day(10), _day(11)]

        result = self.sut.create_tournaments_batch(ORGANIZER, **_kwargs(days=days))

        self.assertEqual(
            [t.starts_at for t in result], sorted(day.starts_at for day in days)
        )
        stored = self.repo.create_batch.call_args.kwargs["tournaments"]
        self.assertEqual([t.starts_at for t in stored], [day.starts_at for day in days])

    def test_the_prizes_go_to_every_day_ordered_by_placement(self):
        """Each tournament of the batch pays the same prizes, first place first"""
        prizes = [_product(2, "Booster box"), _money(1, 50000)]

        result = self.sut.create_tournaments_batch(ORGANIZER, **_kwargs(prizes=prizes))

        for tournament in result:
            self.assertEqual([p.placement for p in tournament.prizes], [1, 2])

    def test_the_terms_are_the_same_on_every_day(self):
        """Description, cashback, waitlist and the rest of the terms reach every tournament"""
        result = self.sut.create_tournaments_batch(
            ORGANIZER,
            **_kwargs(
                description="Lancamento", cashback=500, allows_waitlist=True, rounds=3,
                max_players=24, entry_fee=2500, structure=TournamentStructure.SWISS_TOP_CUT,
                top_cut=8,
            ),
        )

        for tournament in result:
            self.assertEqual(tournament.structure, TournamentStructure.SWISS_TOP_CUT)
            self.assertEqual(tournament.top_cut, 8)
            self.assertEqual(tournament.description, "Lancamento")
            self.assertEqual(tournament.cashback, 500)
            self.assertTrue(tournament.allows_waitlist)
            self.assertEqual(tournament.rounds, 3)
            self.assertEqual(tournament.max_players, 24)
            self.assertEqual(tournament.entry_fee, 2500)
            self.assertEqual(tournament.game, CardGame.YUGIOH)
            self.assertEqual(tournament.card_format, CardFormat.YUGIOH_ADVANCED)
            self.assertFalse(tournament.requires_decklist)

    def test_a_pre_release_cannot_require_a_decklist(self):
        """The rule of the category holds for the batch, pointing at no day"""
        refusal = self._refused(TournamentException, requires_decklist=True)

        self.assertIn("decklist", refusal.error_message)
        self.assertIsNone(refusal.details)

    def test_the_batch_is_written_in_one_call(self):
        """One call to the repository, which is what keeps it in one transaction"""
        self.sut.create_tournaments_batch(ORGANIZER, **_kwargs())

        self.assertEqual(self.repo.create_batch.call_count, 1)
        self.repo.create.assert_not_called()

    def test_a_category_other_than_pre_release_is_refused(self):
        """Only the pre-release has the batch"""
        refusal = self._refused(UnprocessableException, category=TournamentCategory.CASUAL)

        self.assertEqual(refusal.status_code, 422)
        self.assertEqual(refusal.reason, "batch_only_for_pre_release")
        self._assert_nothing_stored()

    def test_the_category_is_checked_before_the_days(self):
        """Rule 2 comes before rule 3: a casual batch with repeated days says category"""
        refusal = self._refused(
            UnprocessableException,
            category=TournamentCategory.CASUAL,
            days=[_day(10), _day(10, hour=18)],
        )

        self.assertEqual(refusal.reason, "batch_only_for_pre_release")

    def test_two_days_on_the_same_date_point_at_the_second_one(self):
        """The calendar day decides, not the hour: the second one is the repeated one"""
        refusal = self._refused(
            UnprocessableException, days=[_day(10), _day(11), _day(10, hour=18)]
        )

        self.assertEqual(refusal.status_code, 422)
        self.assertEqual(refusal.reason, "batch_duplicate_day")
        self.assertEqual(refusal.details, {"dayIndex": 2})
        self._assert_nothing_stored()

    def test_the_second_day_of_a_pair_is_the_one_pointed_at(self):
        """With only two days the repeated one is index 1"""
        refusal = self._refused(UnprocessableException, days=[_day(10), _day(10, hour=18)])

        self.assertEqual(refusal.details, {"dayIndex": 1})

    def test_the_last_minute_of_a_day_and_the_first_of_the_next_are_different_days(self):
        """A day is a calendar date: 23:59 and 00:01 of the next are not repeated"""
        late = datetime(2099, 3, 5, 23, 59)
        early = datetime(2099, 3, 6, 0, 1)
        days = [
            TournamentDay(
                starts_at=start,
                ends_at=start + timedelta(hours=2),
                registration_closes_at=start - timedelta(minutes=5),
            )
            for start in (late, early)
        ]

        result = self.sut.create_tournaments_batch(ORGANIZER, **_kwargs(days=days))

        self.assertEqual(len(result), 2)

    def test_the_duplicate_is_reported_before_a_day_that_breaks_a_rule(self):
        """Rule 3 runs for the whole list before rule 4 looks at any day"""
        broken = _day(10)
        broken.ends_at = broken.starts_at - timedelta(hours=1)

        refusal = self._refused(
            UnprocessableException, days=[_day(11), broken, _day(11, hour=18)]
        )

        self.assertEqual(refusal.reason, "batch_duplicate_day")
        self.assertEqual(refusal.details, {"dayIndex": 2})

    def test_a_day_in_the_past_carries_the_same_refusal_with_its_index(self):
        """Same status and sentence as the single creation, plus the day that caused it"""
        refusal = self._refused(TournamentException, days=[_day(10), _day(-2)])

        self.assertEqual(refusal.status_code, 400)
        self.assertEqual(refusal.error_message, "The tournament must start in the future.")
        self.assertIsNone(refusal.reason)
        self.assertEqual(refusal.details, {"dayIndex": 1})
        self._assert_nothing_stored()

    def test_the_first_day_is_index_zero(self):
        """The count starts at 0, as the screen maps it"""
        refusal = self._refused(TournamentException, days=[_day(-2), _day(10)])

        self.assertEqual(refusal.details, {"dayIndex": 0})

    def test_a_day_ending_before_it_starts_is_refused(self):
        """The end must come after the start, day by day"""
        broken = _day(11)
        broken.ends_at = broken.starts_at

        refusal = self._refused(TournamentException, days=[_day(10), broken])

        self.assertEqual(refusal.error_message, "The tournament must end after it starts.")
        self.assertEqual(refusal.details, {"dayIndex": 1})

    def test_a_day_closing_registrations_after_it_starts_is_refused(self):
        """Registrations must close before the day starts"""
        broken = _day(11)
        broken.registration_closes_at = broken.starts_at + timedelta(minutes=1)

        refusal = self._refused(TournamentException, days=[_day(10), broken])

        self.assertEqual(
            refusal.error_message, "Registrations must close before the tournament starts."
        )
        self.assertEqual(refusal.details, {"dayIndex": 1})

    def test_the_first_refusal_in_the_order_of_the_body_wins(self):
        """Two broken days: the one that comes first in `days` is the one told"""
        late = _day(12)
        late.ends_at = late.starts_at - timedelta(hours=1)

        refusal = self._refused(TournamentException, days=[_day(10), _day(-3), late])

        self.assertEqual(refusal.error_message, "The tournament must start in the future.")
        self.assertEqual(refusal.details, {"dayIndex": 1})

    def test_a_rule_of_the_terms_points_at_no_day(self):
        """The terms are the same on every day, so their refusal has no dayIndex"""
        refusal = self._refused(
            TournamentException, top_cut=6, structure=TournamentStructure.SWISS_TOP_CUT
        )

        self.assertEqual(refusal.status_code, 400)
        self.assertIn("top cut", refusal.error_message)
        self.assertIsNone(refusal.details)
        self._assert_nothing_stored()

    def test_the_terms_are_checked_once_before_any_date(self):
        """A bad top cut and a past first day: the terms are told, without a day"""
        refusal = self._refused(
            TournamentException,
            top_cut=6,
            structure=TournamentStructure.SWISS_TOP_CUT,
            days=[_day(-2), _day(10)],
        )

        self.assertIn("top cut", refusal.error_message)
        self.assertIsNone(refusal.details)

    def test_good_terms_and_a_bad_date_on_the_second_day_point_at_it(self):
        """A valid top cut passes once; the date of day 2 is what carries dayIndex 1"""
        broken = _day(11)
        broken.ends_at = broken.starts_at

        refusal = self._refused(
            TournamentException,
            top_cut=8,
            structure=TournamentStructure.SWISS_TOP_CUT,
            days=[_day(10), broken],
        )

        self.assertEqual(refusal.error_message, "The tournament must end after it starts.")
        self.assertEqual(refusal.details, {"dayIndex": 1})

    def test_a_card_format_of_another_game_keeps_its_details_without_a_day(self):
        """A card format that is not the game's is a term: its own details, no dayIndex"""
        refusal = self._refused(
            UnprocessableException, card_format=CardFormat.MAGIC_STANDARD
        )

        self.assertEqual(refusal.reason, "card_format_not_in_game")
        self.assertEqual(refusal.details, {"game": "yugioh", "cardFormat": "magic_standard"})

    def test_the_same_checks_of_a_single_creation_come_first(self):
        """No company, a deactivated one, someone else's and a dead plan refuse the batch"""
        self.companies_service.has_active_company.return_value = False
        self._refused(ConflictException)
        self.companies_service.require_own_company.assert_not_called()

        self.companies_service.has_active_company.return_value = True
        self.companies_service.require_own_company.return_value = _company(active=False)
        self._refused(ConflictException)

        self.companies_service.require_own_company.side_effect = NotFoundException("no")
        self._refused(NotFoundException)

        self.companies_service.require_own_company.side_effect = None
        self.companies_service.require_own_company.return_value = _company()
        self.subscriptions_service.get_subscription_by_organizer_id.return_value = (
            _subscription(SubscriptionStatus.EXPIRED)
        )
        refusal = self._refused(ForbiddenException)

        self.assertEqual(refusal.reason, "subscription_inactive")
        self._assert_nothing_stored()

    def test_the_company_checks_come_before_the_category(self):
        """Rule 1 runs first: a casual batch of someone else's store is a 404"""
        self.companies_service.require_own_company.side_effect = NotFoundException("no")

        self._refused(NotFoundException, category=TournamentCategory.CASUAL)

    def test_a_free_batch_counts_every_day_against_the_quota(self):
        """Used plus the days of the batch beyond the limit is a 409 with the plan"""
        self._plan(free_tournament_limit=2)
        self.repo.count_free_by_company_in_month.return_value = 1

        refusal = self._refused(ConflictException, entry_fee=0)

        self.assertEqual(refusal.status_code, 409)
        self.assertEqual(refusal.reason, LIMIT_REACHED)
        self.assertEqual(refusal.details, {"planName": "Normal", "freeTournamentLimit": 2})
        self._assert_nothing_stored()

    def test_a_free_batch_that_fills_the_quota_exactly_is_created(self):
        """Used plus the days equal to the limit still fits"""
        self._plan(free_tournament_limit=3)
        self.repo.count_free_by_company_in_month.return_value = 1

        result = self.sut.create_tournaments_batch(ORGANIZER, **_kwargs(entry_fee=0))

        self.assertEqual(len(result), 2)
        self.repo.release.assert_not_called()

    def test_a_batch_bigger_than_the_limit_is_refused_with_nothing_used(self):
        """Three days on a plan of two are refused even in an empty month"""
        self._plan(free_tournament_limit=2)

        self._refused(
            ConflictException, entry_fee=0, days=[_day(10), _day(11), _day(12)]
        )

    def test_an_unlimited_plan_is_never_refused_and_counts_nothing(self):
        """A None limit does not refuse"""
        self._plan(free_tournament_limit=None, name="Gold")
        self.repo.count_free_by_company_in_month.return_value = 99

        result = self.sut.create_tournaments_batch(ORGANIZER, **_kwargs(entry_fee=0))

        self.assertEqual(len(result), 2)
        self.repo.count_free_by_company_in_month.assert_not_called()

    def test_the_store_is_locked_before_the_quota_is_counted(self):
        """The count is only good under the lock of the store"""
        self._plan(free_tournament_limit=5)
        calls = MagicMock()
        calls.attach_mock(self.repo.lock_company, "lock")
        calls.attach_mock(self.repo.count_free_by_company_in_month, "count")
        calls.attach_mock(self.repo.create_batch, "create")

        self.sut.create_tournaments_batch(ORGANIZER, **_kwargs(entry_fee=0))

        self.assertEqual(
            [call[0] for call in calls.mock_calls], ["lock", "count", "create"]
        )
        self.repo.lock_company.assert_called_once_with(company_id=10)

    def test_a_refused_quota_releases_the_lock(self):
        """The refusal ends the transaction instead of holding the row of the store"""
        self._plan(free_tournament_limit=1)

        self._refused(ConflictException, entry_fee=0)

        self.repo.release.assert_called_once_with()

    def test_the_month_counted_is_the_current_one_for_the_store(self):
        """The count is of the store of the batch, in the month of now, whatever the days"""
        self._plan(free_tournament_limit=5)

        self.sut.create_tournaments_batch(
            ORGANIZER, **_kwargs(entry_fee=0, days=[_day(70), _day(71)])
        )

        kwargs = self.repo.count_free_by_company_in_month.call_args.kwargs
        self.assertEqual(kwargs["company_id"], 10)
        self.assertEqual(kwargs["moment"].month, datetime_utils.now().month)

    def test_a_paid_batch_needs_the_payment_account_once_and_ignores_the_quota(self):
        """The account is asked for one time for the whole batch, and no slot is counted"""
        self._plan(free_tournament_limit=1)
        self.repo.count_free_by_company_in_month.return_value = 5

        result = self.sut.create_tournaments_batch(
            ORGANIZER, **_kwargs(days=[_day(10), _day(11), _day(12)])
        )

        self.assertEqual(len(result), 3)
        self.payment_accounts_service.require_account.assert_called_once_with(company_id=10)
        self.repo.count_free_by_company_in_month.assert_not_called()
        self.repo.lock_company.assert_not_called()

    def test_a_paid_batch_without_the_payment_account_is_refused(self):
        """No account, no tournament: the refusal of the account passes through"""
        self.payment_accounts_service.require_account.side_effect = ConflictException(
            "no account", reason="payment_account_missing"
        )

        refusal = self._refused(ConflictException)

        self.assertEqual(refusal.reason, "payment_account_missing")
        self._assert_nothing_stored()

    def test_a_free_batch_does_not_need_the_payment_account(self):
        """A free tournament takes no payment"""
        self._plan(free_tournament_limit=5)

        self.sut.create_tournaments_batch(ORGANIZER, **_kwargs(entry_fee=0))

        self.payment_accounts_service.require_account.assert_not_called()

    def test_a_failure_while_storing_a_free_batch_releases_the_lock(self):
        """The repository rolls back its own writes; the service frees the store row too"""
        self._plan(free_tournament_limit=5)
        self.repo.create_batch.side_effect = RepositoryException("boom")

        with self.assertRaises(RepositoryException):
            self.sut.create_tournaments_batch(ORGANIZER, **_kwargs(entry_fee=0))

        self.repo.release.assert_called_once_with()
