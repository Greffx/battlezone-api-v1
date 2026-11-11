"""
@module: tournament service class
"""

import logging
from datetime import date, datetime
from typing import Optional

from application.domain.enums.card_format import CardFormat
from application.domain.enums.card_game import CardGame
from application.domain.enums.refund_reason import RefundReason
from application.domain.enums.refund_status import RefundStatus
from application.domain.enums.registration_status import RegistrationStatus
from application.domain.enums.tournament_category import TournamentCategory
from application.domain.enums.tournament_start_refusal import TournamentStartRefusal
from application.domain.enums.tournament_status import TournamentStatus
from application.domain.enums.tournament_structure import TournamentStructure
from application.domain.enums.prize_kind import PrizeKind
from application.domain.enums.store_credit_reason import StoreCreditReason
from application.domain.models.company import Company
from application.domain.models.deck_rules import CARD_FORMATS, default_card_format
from application.domain.models.organizer import Organizer
from application.domain.models.ranking_points import (
    MAX_PLACEMENT,
    MIN_PLACEMENT,
    points_for,
    scores_ranking_points,
)
from application.domain.models.registration import Registration
from application.domain.models.registration_placement import (
    RegistrationPlacement,
    TournamentAward,
)
from application.domain.models.store_credit import StoreCreditEntry
from application.domain.models.subscription import Subscription
from application.domain.models.tournament import Tournament
from application.domain.models.tournament_coins import coins_for
from application.domain.models.tournament_day import TournamentDay
from application.domain.models.tournament_prize import TournamentPrize
from application.services.achievements_service import AchievementsService
from application.services.companies_service import CompaniesService
from application.services.payment_accounts_service import PaymentAccountsService
from application.services.refund_notices_service import RefundNoticesService
from application.services.subscriptions_service import SubscriptionsService
from infrastructure.repositories.registrations_repository import RegistrationsRepository
from infrastructure.repositories.tournaments_repository import TournamentsRepository
from utils.datetime_utils import now
from utils.exceptions.common_exceptions import (
    BaseApiException,
    ConflictException,
    NotFoundException,
    RepositoryException,
    SubscriptionInactiveException,
    TournamentException,
    UnprocessableException,
)

logger = logging.getLogger(__name__)

TOP_CUT_SIZES = (2, 4, 8, 16, 32, 64)

# Between the name of a batch and the date of the day, as the screens write it: U+2013.
EN_DASH = "–"

# Only the competitive categories play by a format with a legal deck, so only
# they can demand the list. A casual night would just be turning players away.
DECKLIST_CATEGORIES = (TournamentCategory.CUP, TournamentCategory.REGIONAL)

# Which field of a prize carries the prize, by kind: the ones paid in cents
# fill amount_cents, the ones handed over fill description.
#
# Both sets are spelled out in full and a kind in neither of them is refused,
# because the kinds grow and these rules do not grow with them on their own. A
# single "everything else" branch here would quietly validate the next kind by
# the rules of whichever branch came last, which is how store credit would
# have been asked for a description and forbidden an amount.
AMOUNT_PRIZE_KINDS = frozenset({PrizeKind.MONEY, PrizeKind.STORE_CREDIT})
DESCRIBED_PRIZE_KINDS = frozenset({PrizeKind.PRODUCT})

# How many players a refusal spells out by name when the check-ins are
# missing. A tournament of 64 with half the field absent would otherwise dump
# 32 names into an error payload; ten is enough for the screen to write
# "fulano, beltrano e mais 22", and the count next to the list is always the
# total, so nothing is lost by cutting it.
PENDING_PLAYERS_NAMED = 10

# How a date reads inside a refusal: to the minute, which is the precision an
# organizer schedules in, and without the seconds that only add noise.
_WHEN = "minutes"


def _spelled(moment: datetime) -> str:
    """Write a date the way a refusal says it out loud.

    Args:
        moment (datetime): date carried by the tournament
    Returns:
        str: the date to the minute, space-separated
    """
    return moment.isoformat(sep=" ", timespec=_WHEN)

# The states that leave no start to make, each with the identifier the screen
# switches on. `open` is the only one missing, because it is the only one that
# can be started at all.
_START_STATE_REFUSALS = {
    TournamentStatus.DRAFT: (
        TournamentStartRefusal.NOT_PUBLISHED,
        "A draft tournament has to be published before it can be started.",
    ),
    TournamentStatus.IN_PROGRESS: (
        TournamentStartRefusal.ALREADY_STARTED,
        "This tournament was already started.",
    ),
    TournamentStatus.CANCELLED: (
        TournamentStartRefusal.CANCELLED,
        "A cancelled tournament cannot be started.",
    ),
    TournamentStatus.FINISHED: (
        TournamentStartRefusal.FINISHED,
        "A tournament that was already finished cannot be started.",
    ),
}

# MIN_PLACEMENT and MAX_PLACEMENT come from the points table: a placement only
# exists where there are points for it, so the prizes of a tournament and its
# final standings are checked against the same five places.


class TournamentsService:
    """Tournament service class

    The organizer side receives the organizer already resolved by the
    get_current_organizer guard, so it never deals with plain users.
    """

    def __init__(
        self,
        repo: Optional[TournamentsRepository] = None,
        companies_service: Optional[CompaniesService] = None,
        subscriptions_service: Optional[SubscriptionsService] = None,
        registrations_repo: Optional[RegistrationsRepository] = None,
        payment_accounts_service: Optional[PaymentAccountsService] = None,
        *,
        refund_notices_service: Optional[RefundNoticesService] = None,
        achievements_service: Optional[AchievementsService] = None,
    ):
        self._repo = repo or TournamentsRepository()
        self._companies_service = companies_service or CompaniesService()
        self._subscriptions_service = subscriptions_service or SubscriptionsService()
        # Read straight from the registrations, not through their service: that
        # one already depends on this service to resolve the tournament, and
        # closing a tournament only needs to know who played in it.
        self._registrations_repo = registrations_repo or RegistrationsRepository()
        self._payment_accounts_service = payment_accounts_service or PaymentAccountsService()
        # Opened on first use: only cancelling a tournament that refunds somebody needs it.
        self._refund_notices = refund_notices_service
        # Opened on first use too: only closing a tournament gives items.
        self._achievements = achievements_service

    def list_open(
        self,
        *,
        game: Optional[CardGame] = None,
        city: Optional[str] = None,
        latitude: Optional[float] = None,
        longitude: Optional[float] = None,
        radius_km: Optional[float] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> list[Tournament]:
        """List the tournaments players can sign up for, soonest first

        With a position the order becomes nearest first, the start date breaks
        ties, and the radius cuts what is too far. A position needs both
        coordinates: one of them alone measures nothing and is ignored, which
        the API layer already refuses outright.

        Args:
            game (Optional[CardGame]): only tournaments of this game
            city (Optional[str]): only tournaments in this city
            latitude (Optional[float]): latitude the player searches from
            longitude (Optional[float]): longitude the player searches from
            radius_km (Optional[float]): how far to look, no limit when None
            page (int): page number, starting at 1
            page_size (int): tournaments per page
        Returns:
            list[Tournament]: open tournaments, carrying their distance when
                there was a position to measure it from
        """
        return self._repo.list_open(
            now=now(),
            game=game,
            city=city,
            latitude=latitude,
            longitude=longitude,
            radius_km=radius_km,
            limit=page_size,
            offset=(page - 1) * page_size,
        )

    def get_open(self, tournament_id: int) -> Tournament:
        """Get a tournament players can sign up for

        Args:
            tournament_id (int): tournament id
        Returns:
            Tournament: open tournament
        Raises:
            NotFoundException: the tournament does not exist or is not open, so
                drafts and cancelled tournaments stay hidden from players
        """
        tournament = self._repo.get_by_id(tournament_id=tournament_id)

        if not tournament or not tournament.accepts_registrations():
            raise NotFoundException("Tournament not found.")

        return tournament

    def require_tournament(self, tournament_id: int) -> Tournament:
        """Get a tournament by id, in whatever status it is in

        Used by the flows that have to answer with a rule of their own instead
        of hiding the tournament, such as signing up for one that stopped
        accepting registrations.

        Args:
            tournament_id (int): tournament id
        Returns:
            Tournament: tournament in any status
        Raises:
            NotFoundException: the tournament does not exist
        """
        tournament = self._repo.get_by_id(tournament_id=tournament_id)

        if not tournament:
            raise NotFoundException("Tournament not found.")

        return tournament

    def create_tournament(
        self,
        organizer: Organizer,
        *,
        company_id: int,
        name: str,
        description: Optional[str] = None,
        game: CardGame,
        category: TournamentCategory,
        structure: TournamentStructure,
        card_format: CardFormat,
        rounds: Optional[int] = None,
        top_cut: Optional[int] = None,
        max_players: int,
        entry_fee: int = 0,
        cashback: int = 0,
        prizes: Optional[list[TournamentPrize]] = None,
        requires_decklist: bool = False,
        allows_waitlist: bool = False,
        starts_at: datetime,
        ends_at: datetime,
        registration_closes_at: datetime,
    ) -> Tournament:
        """Create a tournament for a company of the logged-in organizer

        The tournament starts as a draft, hidden from players until published.

        Args:
            organizer (Organizer): logged-in organizer
            company_id (int): company hosting the tournament
            name (str): tournament name
            description (Optional[str]): free text shown to players
            game (CardGame): card game played
            category (TournamentCategory): category, such as cup or league
            structure (TournamentStructure): how players are paired
            card_format (CardFormat): format of cards the decklists are checked against
            rounds (Optional[int]): number of swiss rounds
            top_cut (Optional[int]): players that advance to the elimination phase
            max_players (int): player limit
            entry_fee (int): entry fee in cents
            cashback (int): store credit advertised back to the player, in cents
            prizes (Optional[list[TournamentPrize]]): what the top placements
                take home, one entry per rewarded placement
            requires_decklist (bool): whether players hand in a decklist to sign up
            allows_waitlist (bool): whether a full tournament keeps a waitlist
            starts_at (datetime): start of the tournament
            ends_at (datetime): end of the tournament
            registration_closes_at (datetime): registration deadline
        Returns:
            Tournament: created tournament
        Raises:
            ForbiddenException: the subscription is inactive
            NotFoundException: the company does not exist or belongs to someone else
            ConflictException: the organizer has no active company, the
                chosen company is deactivated, the tournament is free and
                the store already used the free tournaments of the month, or
                it is paid and the store has no Mercado Pago account (reason
                `payment_account_missing`, or `payment_account_disconnected`)
            TournamentException: the dates or the structure are inconsistent,
                the category cannot require a decklist, or a prize breaks a
                rule of its own
            UnprocessableException: the card format is not one of the game
                (reason `card_format_not_in_game`)
        """
        company, subscription = self._require_company_to_host(
            organizer=organizer, company_id=company_id
        )

        tournament = Tournament(
            company=company,
            name=name,
            description=description,
            game=game,
            category=category,
            structure=structure,
            card_format=card_format,
            rounds=rounds,
            top_cut=top_cut,
            max_players=max_players,
            entry_fee=entry_fee,
            cashback=cashback,
            prizes=self._ordered_prizes(prizes or []),
            requires_decklist=requires_decklist,
            allows_waitlist=allows_waitlist,
            starts_at=starts_at,
            ends_at=ends_at,
            registration_closes_at=registration_closes_at,
            status=TournamentStatus.DRAFT,
        )
        self._validate(tournament, start_must_be_future=True)

        if tournament.entry_fee > 0:
            self._payment_accounts_service.require_account(company_id=company.id)
            logger.info("Creating tournament for company %s.", company.id)
            return self._repo.create(tournament=tournament)

        # Held from the count to the commit, as the batch does, so free creations
        # of one store, single or batch, count one after the other.
        self._repo.lock_company(company_id=company.id)

        try:
            self._require_free_tournament_quota(
                company_id=company.id, subscription=subscription, moment=now()
            )

            logger.info("Creating tournament for company %s.", company.id)
            return self._repo.create(tournament=tournament)
        except Exception:
            self._repo.release()
            raise

    def _require_company_to_host(
        self, organizer: Organizer, company_id: int
    ) -> tuple[Company, Subscription]:
        """Check that the organizer can create tournaments for a company

        Args:
            organizer (Organizer): logged-in organizer
            company_id (int): company hosting the tournaments
        Returns:
            tuple[Company, Subscription]: the company and the subscription of its owner
        Raises:
            ConflictException: the organizer has no active company, or the chosen one is
                deactivated
            NotFoundException: the company does not exist or belongs to someone else
            SubscriptionInactiveException: the subscription is inactive
        """
        # Checked before the ownership lookup so an organizer with no company
        # reads "register a company" instead of a misleading "not found".
        if not self._companies_service.has_active_company(organizer=organizer):
            raise ConflictException("Register a company before creating a tournament.")

        company = self._companies_service.require_own_company(
            organizer=organizer, company_id=company_id
        )

        if not company.active:
            raise ConflictException("This company is deactivated.")

        return company, self._require_active_subscription(organizer_id=company.organizer_id)

    def create_tournaments_batch(
        self,
        organizer: Organizer,
        *,
        company_id: int,
        name: str,
        description: Optional[str] = None,
        game: CardGame,
        category: TournamentCategory,
        structure: TournamentStructure,
        card_format: CardFormat,
        rounds: Optional[int] = None,
        top_cut: Optional[int] = None,
        max_players: int,
        entry_fee: int = 0,
        cashback: int = 0,
        prizes: Optional[list[TournamentPrize]] = None,
        requires_decklist: bool = False,
        allows_waitlist: bool = False,
        days: list[TournamentDay],
    ) -> list[Tournament]:
        """Create the same pre-release on several days, all or none

        Every day becomes a tournament of its own, a draft named after the date
        it starts, with the rules and the free quota of a single creation. If
        any day is refused nothing is stored, and the refusal says which one:
        what a day causes carries `details.dayIndex`, its position in `days`
        counted from 0.

        Args:
            organizer (Organizer): logged-in organizer
            company_id (int): company hosting the tournaments
            name (str): name shared by the days, without the date
            days (list[TournamentDay]): the dates of each tournament, in the
                order the client sent them
            description (Optional[str]): as in create_tournament
            game (CardGame): as in create_tournament
            category (TournamentCategory): must be pre-release
            structure (TournamentStructure): as in create_tournament
            card_format (CardFormat): as in create_tournament
            rounds (Optional[int]): as in create_tournament
            top_cut (Optional[int]): as in create_tournament
            max_players (int): as in create_tournament
            entry_fee (int): as in create_tournament
            cashback (int): as in create_tournament
            prizes (Optional[list[TournamentPrize]]): as in create_tournament
            requires_decklist (bool): as in create_tournament
            allows_waitlist (bool): as in create_tournament
        Returns:
            list[Tournament]: created tournaments, earliest start first
        Raises:
            ForbiddenException: the subscription is inactive
            NotFoundException: the company does not exist or belongs to someone else
            ConflictException: the organizer has no active company, the company is
                deactivated, the tournaments are free and the quota of the month
                does not fit all of them, or they are paid and the store has no
                Mercado Pago account
            UnprocessableException: the category is not pre-release (reason
                `batch_only_for_pre_release`), two days fall on the same date
                (`batch_duplicate_day`), or the card format is not one of the game
            TournamentException: a day breaks a rule of a single creation
        """
        company, subscription = self._require_company_to_host(
            organizer=organizer, company_id=company_id
        )

        if category != TournamentCategory.PRE_RELEASE:
            raise UnprocessableException(
                "Only pre-release tournaments can be created on several days at once.",
                reason="batch_only_for_pre_release",
            )

        seen: set[date] = set()

        for index, day in enumerate(days):
            if day.starts_at.date() in seen:
                raise UnprocessableException(
                    "Two of the days fall on the same date.",
                    reason="batch_duplicate_day",
                    details={"dayIndex": index},
                )

            seen.add(day.starts_at.date())

        ordered_prizes = self._ordered_prizes(prizes or [])
        tournaments = [
            Tournament(
                company=company,
                name=f"{name} {EN_DASH} {day.starts_at:%d/%m}",
                description=description,
                game=game,
                category=category,
                structure=structure,
                card_format=card_format,
                rounds=rounds,
                top_cut=top_cut,
                max_players=max_players,
                entry_fee=entry_fee,
                cashback=cashback,
                prizes=ordered_prizes,
                requires_decklist=requires_decklist,
                allows_waitlist=allows_waitlist,
                starts_at=day.starts_at,
                ends_at=day.ends_at,
                registration_closes_at=day.registration_closes_at,
                status=TournamentStatus.DRAFT,
            )
            for day in days
        ]

        # The terms are the same on every day: checked once, their refusal points at no day.
        self._validate_terms(tournaments[0])

        for index, tournament in enumerate(tournaments):
            try:
                self._validate_dates(tournament, start_must_be_future=True)
            except BaseApiException as exc:
                exc.details = {**(exc.details or {}), "dayIndex": index}
                raise

        if entry_fee > 0:
            self._payment_accounts_service.require_account(company_id=company.id)
            return self._store_batch(tournaments)

        # The row of the store is held from the count to the commit, so a second
        # batch of the same store counts after this one is stored, not beside it.
        self._repo.lock_company(company_id=company.id)

        try:
            self._require_free_tournament_quota(
                company_id=company.id,
                subscription=subscription,
                moment=now(),
                slots=len(days),
            )

            return self._store_batch(tournaments)
        except Exception:
            self._repo.release()
            raise

    def _store_batch(self, tournaments: list[Tournament]) -> list[Tournament]:
        """Write a batch in one transaction and hand it back earliest start first.

        Args:
            tournaments (list[Tournament]): validated drafts of one company
        Returns:
            list[Tournament]: the stored tournaments, earliest start first
        """
        logger.info("Creating %s tournaments for company %s.", len(tournaments),
                    tournaments[0].company.id)
        stored = self._repo.create_batch(tournaments=tournaments)

        return sorted(stored, key=lambda tournament: tournament.starts_at)

    def list_my_tournaments(
        self,
        organizer: Organizer,
        *,
        company_id: Optional[int] = None,
        status: Optional[TournamentStatus] = None,
    ) -> list[Tournament]:
        """List the tournaments of every company of the logged-in organizer

        Args:
            organizer (Organizer): logged-in organizer
            company_id (Optional[int]): only tournaments of this company
            status (Optional[TournamentStatus]): only tournaments in this status
        Returns:
            list[Tournament]: tournaments of the organizer, in every status
        """
        tournaments = self._repo.list_by_organizer(
            organizer_id=organizer.id, company_id=company_id
        )

        if status is None:
            return tournaments

        return [t for t in tournaments if t.effective_status() == status]

    def get_my_tournament(self, organizer: Organizer, tournament_id: int) -> Tournament:
        """Get one tournament of the logged-in organizer

        Args:
            organizer (Organizer): logged-in organizer
            tournament_id (int): tournament id
        Returns:
            Tournament: tournament in any status
        Raises:
            NotFoundException: the tournament does not exist or belongs to someone else
        """
        return self._require_own_tournament(organizer=organizer, tournament_id=tournament_id)

    def require_editable_tournament(self, organizer: Organizer, tournament_id: int) -> Tournament:
        """Get a tournament of the logged-in organizer to change something of it

        Args:
            organizer (Organizer): logged-in organizer
            tournament_id (int): tournament id
        Returns:
            Tournament: tournament in any status
        Raises:
            NotFoundException: the tournament does not exist or belongs to someone else
            SubscriptionInactiveException: 403, the plan cannot be used
        """
        tournament = self._require_own_tournament(organizer=organizer, tournament_id=tournament_id)
        self._require_active_subscription(organizer_id=organizer.id)

        return tournament

    def update_tournament(
        self,
        organizer: Organizer,
        tournament_id: int,
        *,
        name: Optional[str] = None,
        description: Optional[str] = None,
        game: Optional[CardGame] = None,
        category: Optional[TournamentCategory] = None,
        structure: Optional[TournamentStructure] = None,
        card_format: Optional[CardFormat] = None,
        rounds: Optional[int] = None,
        clear_rounds: bool = False,
        top_cut: Optional[int] = None,
        max_players: Optional[int] = None,
        entry_fee: Optional[int] = None,
        cashback: Optional[int] = None,
        prizes: Optional[list[TournamentPrize]] = None,
        requires_decklist: Optional[bool] = None,
        allows_waitlist: Optional[bool] = None,
        starts_at: Optional[datetime] = None,
        ends_at: Optional[datetime] = None,
        registration_closes_at: Optional[datetime] = None,
    ) -> Tournament:
        """Update a tournament of the logged-in organizer

        Omitted fields keep the stored value. The company is not editable.
        Moving away from swiss with top cut drops the stored top cut.

        `clear_rounds` stores the rounds empty, which an omitted `rounds`
        cannot say. Without it a round robin whose floor (n-1) is above the
        schema ceiling could never be edited again: no number of rounds is
        accepted, and leaving them out keeps the stored ones.

        The prize list is replaced as a whole, not merged placement by
        placement: the list that arrives is what the tournament ends up with,
        and an empty list clears the prizes. Diffing by placement would make
        removing one impossible, since an omitted placement would read as
        "keep it". Omitting the field altogether still keeps what is stored.

        Args:
            organizer (Organizer): logged-in organizer
            tournament_id (int): tournament id
            name (Optional[str]): new name
            description (Optional[str]): new description
            game (Optional[CardGame]): new card game
            category (Optional[TournamentCategory]): new category
            structure (Optional[TournamentStructure]): new structure
            card_format (Optional[CardFormat]): new card format; omitted keeps the
                stored one, or takes the default of the game when the game changes
                to one the stored format does not belong to
            rounds (Optional[int]): new number of rounds
            clear_rounds (bool): store the rounds empty, ignoring `rounds`
            top_cut (Optional[int]): new top cut size
            max_players (Optional[int]): new player limit
            entry_fee (Optional[int]): new entry fee in cents
            cashback (Optional[int]): new store credit advertised back, in cents
            prizes (Optional[list[TournamentPrize]]): prize list that replaces
                the stored one; None keeps it, an empty list clears it
            requires_decklist (Optional[bool]): whether players now hand in a decklist
            allows_waitlist (Optional[bool]): whether a full tournament now keeps a waitlist
            starts_at (Optional[datetime]): new start
            ends_at (Optional[datetime]): new end
            registration_closes_at (Optional[datetime]): new registration deadline
        Returns:
            Tournament: tournament as stored
        Raises:
            NotFoundException: the tournament does not exist or belongs to someone else
            SubscriptionInactiveException: 403, the plan expired or was never paid
            ConflictException: the tournament is no longer editable, the
                entry fee, the decklist requirement or the game changes after the
                registrations opened, the card format changes after a decklist
                was sent, it goes from paid to free and the store already used
                the free tournaments of the month, or it is paid and the store
                has no Mercado Pago account (reason `payment_account_missing`) or its
                connection fell (reason `payment_account_disconnected`)
            TournamentException: the dates or the structure are inconsistent,
                the category cannot require a decklist, or a prize breaks a
                rule of its own
            UnprocessableException: the card format is not one of the game
                (reason `card_format_not_in_game`)
        """
        tournament = self._require_own_tournament(organizer=organizer, tournament_id=tournament_id)
        subscription = self._require_active_subscription(organizer_id=organizer.id)

        if not tournament.is_editable():
            raise ConflictException(
                "A cancelled or finished tournament can no longer be edited."
            )

        # The card format moves until the first decklist is sent, and the answer
        # to "was one sent" is only good under the lock a send takes: from here
        # to the write the row of the tournament is ours.
        changing_format = (
            tournament.status != TournamentStatus.DRAFT
            and card_format is not None
            and card_format != tournament.card_format
        )
        format_locked = changing_format and self._repo.lock_and_has_submitted_decklist(
            tournament.id
        )

        try:
            self._require_terms_unchanged(
                tournament,
                entry_fee=entry_fee,
                requires_decklist=requires_decklist,
                card_format=card_format,
                game=game,
                card_format_locked=format_locked,
            )

            # A draft that changes game without a format takes the default of the new one.
            new_game = game or tournament.game
            card_format = card_format or (
                tournament.card_format
                if tournament.card_format in CARD_FORMATS[new_game]
                else default_card_format(new_game)
            )

            structure = structure or tournament.structure
            if top_cut is None and structure == TournamentStructure.SWISS_TOP_CUT:
                top_cut = tournament.top_cut

            updated = tournament.model_copy(
                update={
                    "name": name or tournament.name,
                    "description": description if description is not None
                    else tournament.description,
                    "game": game or tournament.game,
                    "category": category or tournament.category,
                    "structure": structure,
                    "card_format": card_format,
                    "rounds": None if clear_rounds
                    else rounds if rounds is not None else tournament.rounds,
                    "top_cut": top_cut,
                    "max_players": max_players or tournament.max_players,
                    "entry_fee": entry_fee if entry_fee is not None else tournament.entry_fee,
                    "cashback": cashback if cashback is not None else tournament.cashback,
                    "prizes": self._ordered_prizes(prizes) if prizes is not None
                    else tournament.prizes,
                    "requires_decklist": requires_decklist if requires_decklist is not None
                    else tournament.requires_decklist,
                    "allows_waitlist": allows_waitlist if allows_waitlist is not None
                    else tournament.allows_waitlist,
                    "starts_at": starts_at or tournament.starts_at,
                    "ends_at": ends_at or tournament.ends_at,
                    "registration_closes_at": registration_closes_at
                    or tournament.registration_closes_at,
                }
            )
            self._validate(updated, start_must_be_future=starts_at is not None)

            # Only the move from paid to free takes a slot. The tournament itself
            # is still paid in the table, so the count already leaves it out. The
            # month checked is the one it counts in, that of its created_at: a paid
            # draft of last month turned free today would otherwise escape both.
            if tournament.entry_fee > 0 and updated.entry_fee == 0:
                self._require_free_tournament_quota(
                    company_id=tournament.company.id,
                    subscription=subscription,
                    moment=tournament.created_at or now(),
                )

            if updated.entry_fee > 0:
                self._payment_accounts_service.require_account(company_id=tournament.company.id)

            logger.info("Updating tournament %s.", tournament_id)
            return self._repo.update(tournament=updated)
        except Exception:
            if changing_format:
                self._repo.release()

            raise

    def publish_tournament(self, organizer: Organizer, tournament_id: int) -> Tournament:
        """Open a draft tournament for registrations

        Args:
            organizer (Organizer): logged-in organizer
            tournament_id (int): tournament id
        Returns:
            Tournament: tournament as stored, now open
        Raises:
            ForbiddenException: the subscription is inactive
            NotFoundException: the tournament does not exist or belongs to someone else
            ConflictException: the tournament is not a draft, its company is
                deactivated, the registration deadline has passed, or it is
                paid and the store has no Mercado Pago account (reason
                `payment_account_missing`, or `payment_account_disconnected`)
        """
        tournament = self._require_own_tournament(organizer=organizer, tournament_id=tournament_id)

        if tournament.status != TournamentStatus.DRAFT:
            raise ConflictException("Only draft tournaments can be published.")

        if not tournament.company.active:
            raise ConflictException("This company is deactivated.")

        if tournament.registration_closes_at <= now():
            raise ConflictException("The registration deadline has already passed.")

        self._require_active_subscription(organizer_id=tournament.company.organizer_id)

        if tournament.entry_fee > 0:
            self._payment_accounts_service.require_account(company_id=tournament.company.id)

        logger.info("Publishing tournament %s.", tournament_id)
        return self._repo.update_status(
            tournament_id=tournament_id, status=TournamentStatus.OPEN
        )

    def start_tournament(self, organizer: Organizer, tournament_id: int) -> Tournament:
        """Put a tournament of the logged-in organizer under way

        `in_progress` is a stored status, reached only from here. Nothing
        derives it from the clock any more: a tournament whose hour came is
        not a tournament being played, and the difference is the point of this
        route — the organizer says the field is complete and the first round
        is on, and the API checks that the claim holds.

        Four requirements, checked in this order: sign-ups are over, the start
        time has come, somebody signed up, and every single one of them
        checked in. The refusal reports *all* the requirements that failed,
        not the first one. An organizer who is told only about the deadline,
        fixes nothing because there is nothing to fix, and then discovers
        three missing check-ins on the next click, has been made to go looking
        twice for something the API knew in one read.

        Args:
            organizer (Organizer): logged-in organizer
            tournament_id (int): tournament id
        Returns:
            Tournament: tournament as stored, now under way
        Raises:
            NotFoundException: the tournament does not exist or belongs to
                someone else
            ConflictException: the tournament is not in a state that can be
                started, or a requirement of the start is not met; carries the
                stable `reason` of the first failing one and the whole list in
                its details
        """
        tournament = self._require_own_tournament(organizer=organizer, tournament_id=tournament_id)

        self._require_startable(tournament)
        self._require_start_requirements(tournament)

        logger.info("Starting tournament %s.", tournament_id)
        started = self._repo.start(tournament_id=tournament_id)

        if not started:
            # Somebody started it between the check and the write. The guard in
            # the update is what caught it, so it was started exactly once.
            raise ConflictException(
                "This tournament was already started.",
                reason=TournamentStartRefusal.ALREADY_STARTED.value,
            )

        return started

    def finish_tournament(
        self,
        organizer: Organizer,
        tournament_id: int,
        *,
        placements: list[RegistrationPlacement],
    ) -> Tournament:
        """Close a tournament of the logged-in organizer and pay what it earned

        The standings are the list of who finished in the top five. Each line
        points at a registration of this tournament, the points of its
        placement are worked out from the category, and everything is written
        in one transaction: the placements, the scores, the coins and the
        status.

        Coins reach the whole field and not only the podium: everybody who
        actually played earns participation coins for the category, and the
        top five get a flat bonus on top. A player who cancelled or stayed in
        the queue earns nothing, because they did not play.

        Store credit is born here too, in the same transaction and for the
        same reason: the cashback the tournament advertised goes to everybody
        who played it, and a placement whose prize is credit gets what it was
        promised. Both are movements of `store_credit_entry` at the company
        hosting the tournament, with no balance written anywhere. Closing
        twice pays once — the conditional status update in the repository is
        what guarantees it, and it guards the credit exactly as it already
        guards the points and the coins.

        The list may be shorter than five places, and it may be empty: a
        tournament with four players has no fifth place, and a tournament
        nobody scored in is still a tournament that ended. What it may not do
        is score the same place, the same registration or the same player
        twice.

        It is allowed from the moment the tournament starts until it is
        closed, which includes a tournament whose end date has passed: the
        standings are usually typed the next day, not between the last round
        and the handshake.

        Args:
            organizer (Organizer): logged-in organizer
            tournament_id (int): tournament id
            placements (list[RegistrationPlacement]): final standings, which
                may be partial or empty
        Returns:
            Tournament: tournament as stored, now finished
        Raises:
            NotFoundException: the tournament does not exist or belongs to
                someone else, or a placement points at a registration that is
                not part of it
            ConflictException: the tournament has not started yet, was already
                finished or was cancelled, or a placed registration is not an
                active one
            TournamentException: a placement is outside the top five, or the
                standings repeat a placement, a registration or a player
        """
        tournament = self._require_own_tournament(organizer=organizer, tournament_id=tournament_id)

        self._require_finishable(tournament)
        self._validate_placements(placements)

        registrations = {
            registration.id: registration
            for registration in self._registrations_repo.list_by_tournament(
                tournament_id=tournament.id
            )
        }
        placed = self._resolve_placements(
            registrations=registrations, placements=placements
        )

        awards = self._price_awards(
            tournament=tournament, registrations=registrations, placed=placed
        )
        credit_entries = self._tournament_credits(
            tournament=tournament, registrations=registrations, placed=placed
        )

        logger.info(
            "Finishing tournament %s with %s placement(s) over %s player(s) "
            "and %s store credit movement(s).",
            tournament_id,
            len(placements),
            len(awards),
            len(credit_entries),
        )
        finished = self._repo.finish(
            tournament_id=tournament_id, awards=awards, credit_entries=credit_entries
        )

        if not finished:
            # Somebody closed it between the check and the write. The guard in
            # the update is what caught it, so nothing was paid twice.
            raise ConflictException("This tournament was already finished.")

        self._grant_achievements(tournament_id, [award.player_id for award in awards])

        return finished

    def _grant_achievements(self, tournament_id: int, player_ids: list[int]) -> None:
        """Count the players of a tournament just closed and give them what they earned.

        Runs after the commit of the close, outside its transaction, and never raises:
        a failure here is logged and the tournament stays closed. The job of the past
        (`grant_achievements`) gives whatever this missed.

        Args:
            tournament_id (int): tournament that was closed
            player_ids (list[int]): players who played it
        """
        try:
            self._achievements = self._achievements or AchievementsService()
            self._achievements.grant_for_players(player_ids)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            logger.error("Could not count achievements of tournament %s: %s", tournament_id, exc)

    def cancel_tournament(self, organizer: Organizer, tournament_id: int) -> None:
        """Cancel a tournament of the logged-in organizer

        The record is kept, so the history stays readable. Every seat paid
        through Mercado Pago and not refunded yet is then refunded in full, service
        fee included: that includes a seat given back or taken away before the player
        was refunded for it. The key of the refund is the one of every other path.
        A refund that fails marks its registration to be resolved by hand and
        neither stops the others nor undoes the cancellation. Each player whose
        payment went back is told, in the bell and by email.

        Args:
            organizer (Organizer): logged-in organizer
            tournament_id (int): tournament id
        Raises:
            NotFoundException: the tournament does not exist or belongs to someone else
            ConflictException: the tournament was started, closed, or was
                already cancelled
        """
        tournament = self._require_own_tournament(organizer=organizer, tournament_id=tournament_id)

        if not tournament.can_be_cancelled():
            raise ConflictException("This tournament can no longer be cancelled.")

        logger.info("Cancelling tournament %s.", tournament_id)
        self._repo.update_status(tournament_id=tournament_id, status=TournamentStatus.CANCELLED)

        for registration in self._registrations_repo.list_refundable(tournament_id=tournament_id):
            refunded = self._payment_accounts_service.refund(
                company_id=tournament.company.id,
                payment_id=registration.payment_id,
                idempotency_key=f"refund-{registration.payment_id}",
            )

            # The cancellation is stored already: a failed write here must
            # not leave the remaining seats unrefunded.
            try:
                self._registrations_repo.set_refund(
                    registration_id=registration.id,
                    payment_id=registration.payment_id,
                    refund_status=RefundStatus.REFUNDED if refunded else RefundStatus.FAILED,
                    refund_reason=RefundReason.TOURNAMENT_CANCELLED.value,
                )
            except RepositoryException as exc:
                logger.error(
                    "Could not store the refund of registration %s: %s", registration.id, exc
                )

            # Only a refund the gateway accepted is announced as returned.
            if refunded:
                self._refund_notices = self._refund_notices or RefundNoticesService()
                self._refund_notices.tell(
                    registration=registration,
                    tournament=tournament,
                    reason=RefundReason.TOURNAMENT_CANCELLED,
                )

    def _price_awards(
        self,
        *,
        tournament: Tournament,
        registrations: dict[int, Registration],
        placed: dict[int, int],
    ) -> list[TournamentAward]:
        """Turn the standings into the rows the transaction writes.

        One row per player who actually played, not one per placement: coins
        are paid for taking part, so the whole active field is priced, and the
        standings only decide who also gets ranking points and a bonus. A
        player who cancelled, or who never left the queue, gets no row at all.

        The standings arrive already resolved against the registrations of the
        tournament, so a placement can only belong to somebody who really
        played it, and both prices come from the category of the tournament.

        A tournament below the player floor of its category still records its
        standings, but every award comes out worth zero — points and coins
        alike, from the same check.

        Args:
            tournament (Tournament): tournament being closed
            registrations (dict[int, Registration]): registrations of the
                tournament, by id
            placed (dict[int, int]): placement of each placed registration
        Returns:
            list[TournamentAward]: one award per active registration
        """
        # A small turnout closes the tournament and records who won, but pays
        # nothing: without a floor, a "regional" between two friends would
        # hand its winner 300 points, and the ranking would end up measuring
        # who runs tournaments instead of who plays them. Casual has no floor.
        #
        # The coins ride on the very same check, and reuse it rather than
        # restate it: a tournament of two friends must not be able to mint
        # shop currency any more than it can mint ranking points.
        players = sum(1 for entry in registrations.values() if entry.is_active())
        pays = scores_ranking_points(tournament.category, players)

        if not pays:
            logger.info(
                "Tournament %s closed with %s player(s): below the floor of its "
                "category, so the placements are recorded without points or coins.",
                tournament.id,
                players,
            )

        return [
            TournamentAward(
                registration_id=registration.id,
                player_id=registration.player.id,
                placement=placed.get(registration.id),
                points=(
                    points_for(tournament.category, placed[registration.id])
                    if pays and registration.id in placed
                    else 0
                ),
                coins=(
                    coins_for(tournament.category, placed.get(registration.id))
                    if pays
                    else 0
                ),
            )
            for registration in registrations.values()
            if registration.is_active()
        ]

    @staticmethod
    def _tournament_credits(
        *,
        tournament: Tournament,
        registrations: dict[int, Registration],
        placed: dict[int, int],
    ) -> list[StoreCreditEntry]:
        """Work out the store credit the closing of this tournament hands out.

        Two kinds of movement come out of a close. The cashback is the offer
        the tournament advertised — pay forty, get ten back — and it goes to
        everybody who actually played, which is the same field the coins
        reach. A prize of kind `credit` goes to the placement that won it.

        The credit belongs to the company hosting the tournament and never to
        the organizer, so a chain crediting the wrong shop is impossible by
        construction: the company of the tournament is the one the player will
        walk into.

        The turnout floor of the category is deliberately not applied here.
        It exists so that a "regional" between two friends cannot mint ranking
        points or shop coins out of nothing, which is a question about the
        leaderboard. Cashback is not a reward for playing well, it is a term
        of the offer the player paid an entry fee against, and a prize is what
        the organizer put on the table. Withholding either because six people
        turned up instead of ten would be the platform keeping money that is
        not its own.

        Nothing is written for an amount of zero. A tournament that advertises
        no cashback, or a prize of zero credit, has nothing to hand over, and
        a row of zero cents would be a movement that moves nothing — noise in
        every statement that is read from here on.

        Args:
            tournament (Tournament): tournament being closed
            registrations (dict[int, Registration]): registrations of the
                tournament, by id
            placed (dict[int, int]): placement of each placed registration
        Returns:
            list[StoreCreditEntry]: movements to write in the same
                transaction, empty when the tournament hands out no credit
        """
        company_id = tournament.company.id
        entries: list[StoreCreditEntry] = []

        if tournament.cashback > 0:
            entries.extend(
                StoreCreditEntry(
                    company_id=company_id,
                    player_id=registration.player.id,
                    amount_cents=tournament.cashback,
                    reason=StoreCreditReason.TOURNAMENT_CASHBACK,
                    tournament_id=tournament.id,
                )
                for registration in registrations.values()
                if registration.is_active()
            )

        credit_prizes = {
            prize.placement: prize.amount_cents or 0
            for prize in tournament.prizes
            if prize.kind == PrizeKind.STORE_CREDIT
        }

        # By placement and not by the order the standings were typed in, so
        # the statement of a tournament reads first place first however the
        # organizer filled the form.
        for registration_id, placement in sorted(placed.items(), key=lambda it: it[1]):
            amount = credit_prizes.get(placement, 0)

            if amount > 0:
                entries.append(
                    StoreCreditEntry(
                        company_id=company_id,
                        player_id=registrations[registration_id].player.id,
                        amount_cents=amount,
                        reason=StoreCreditReason.TOURNAMENT_PRIZE,
                        tournament_id=tournament.id,
                    )
                )

        return entries

    def _resolve_placements(
        self,
        *,
        registrations: dict[int, Registration],
        placements: list[RegistrationPlacement],
    ) -> dict[int, int]:
        """Check the standings against the registrations and index them by one.

        Args:
            registrations (dict[int, Registration]): registrations of the
                tournament, by id
            placements (list[RegistrationPlacement]): standings as they arrived
        Returns:
            dict[int, int]: placement of each placed registration
        Raises:
            NotFoundException: a registration is not part of this tournament
            ConflictException: a registration is not an active one
            TournamentException: the same player holds two placements
        """
        placed: dict[int, int] = {}
        placed_players: set[int] = set()

        for placement in placements:
            registration = self._require_placeable(
                registrations.get(placement.registration_id)
            )

            if registration.player.id in placed_players:
                raise TournamentException(
                    "The same player cannot hold more than one placement."
                )

            placed_players.add(registration.player.id)
            placed[registration.id] = placement.placement

        return placed

    @staticmethod
    def _require_terms_unchanged(
        tournament: Tournament,
        *,
        entry_fee: Optional[int],
        requires_decklist: Optional[bool],
        card_format: Optional[CardFormat],
        game: Optional[CardGame],
        card_format_locked: bool,
    ) -> None:
        """Refuse changing what players signed up against, once they can sign up.

        The decklist refund pays the entry fee the tournament carries when it
        starts, so a fee changed after somebody paid would refund the wrong
        amount. Switching the decklist on or off mid-registration leaves
        players confirmed without a list, or stuck owing one. The game is what
        the format belongs to, so it is locked for good. The card format is
        what the lists already sent were checked against, so it is locked only
        from the first send on (the caller says it with `card_format_locked`).
        Sending the value already stored is not a change.

        Args:
            tournament (Tournament): tournament as stored
            entry_fee (Optional[int]): entry fee asked for, None to keep it
            requires_decklist (Optional[bool]): requirement asked for, None to keep it
            card_format (Optional[CardFormat]): format asked for, None to keep it
            game (Optional[CardGame]): game asked for, None to keep it
            card_format_locked (bool): whether a decklist was already sent
        Raises:
            ConflictException: any of them changes and the tournament is no
                longer a draft
        """
        if tournament.status == TournamentStatus.DRAFT:
            return

        changed = [
            name
            for name, asked, stored in (
                ("entryFee", entry_fee, tournament.entry_fee),
                ("requiresDecklist", requires_decklist, tournament.requires_decklist),
                ("cardFormat", card_format if card_format_locked else None, tournament.card_format),
                ("game", game, tournament.game),
            )
            if asked is not None and asked != stored
        ]

        if changed:
            raise ConflictException(
                "The game, the entry fee and the decklist requirement cannot change once "
                "registrations opened, nor the card format once a decklist was sent: "
                f"{", ".join(changed)}.",
                reason="registration_terms_locked",
                details={"fields": changed},
            )

    @staticmethod
    def _require_startable(tournament: Tournament) -> None:
        """Refuse a tournament whose state leaves no start to make.

        State first, and alone: these four are mutually exclusive and none of
        them is a requirement the organizer can go and fulfil, so there is
        nothing to collect — a cancelled tournament will not be started today
        whatever its check-ins say.

        Args:
            tournament (Tournament): tournament being started
        Raises:
            ConflictException: the tournament is a draft, was cancelled, was
                already finished, or is already under way
        """
        if tournament.status == TournamentStatus.OPEN:
            return

        refusal, message = _START_STATE_REFUSALS.get(
            tournament.status,
            (
                TournamentStartRefusal.NOT_PUBLISHED,
                "Only a published tournament can be started.",
            ),
        )

        raise ConflictException(message, reason=refusal.value)

    def _require_start_requirements(self, tournament: Tournament) -> None:
        """Refuse a start whose requirements are not all met, naming each one.

        Every requirement is evaluated, and the refusal carries all of them:
        the `reason` of the first in this order, the whole list in
        `details.reasons`, and the counts and the names of whoever is missing
        a check-in. One read of the registrations answers all of it, so
        reporting one requirement at a time would only send the organizer
        back to the screen to discover the next.

        Args:
            tournament (Tournament): tournament being started
        Raises:
            ConflictException: at least one requirement is not met
        """
        reference = now()
        failures: list[tuple[TournamentStartRefusal, str]] = []

        if tournament.registration_closes_at >= reference:
            failures.append(
                (
                    TournamentStartRefusal.REGISTRATIONS_STILL_OPEN,
                    "registrations only close at "
                    f"{_spelled(tournament.registration_closes_at)}",
                )
            )

        if tournament.starts_at >= reference:
            failures.append(
                (
                    TournamentStartRefusal.BEFORE_START_TIME,
                    f"the tournament only starts at {_spelled(tournament.starts_at)}",
                )
            )

        registration_failures, details = self._registration_requirements(tournament)
        failures.extend(registration_failures)

        if not failures:
            return

        details["reasons"] = [refusal.value for refusal, _ in failures]

        raise ConflictException(
            "This tournament cannot be started yet: "
            + "; ".join(message for _, message in failures)
            + ".",
            reason=failures[0][0].value,
            details=details,
        )

    def _registration_requirements(
        self, tournament: Tournament
    ) -> tuple[list[tuple[TournamentStartRefusal, str]], dict]:
        """Check the field of the tournament and describe what is missing.

        Who counts as a player of the tournament is `Registration.is_active`,
        the same rule the standings, the ranking and the seat count read: a
        cancelled registration gave the seat back, and somebody waiting in the
        queue or holding a seat they never confirmed was never in the field.
        Only the active ones have to have checked in.

        The names ride along because the count alone sends the organizer
        hunting through the list. They are cut at PENDING_PLAYERS_NAMED, while
        `pendingCheckIns` stays the real total, and `pendingPlayersTruncated`
        says whether the list is the whole of it. The order is the order
        people signed up, which is the order the screen already lists them in,
        so the sentence does not reshuffle itself between two clicks.

        Args:
            tournament (Tournament): tournament being started
        Returns:
            tuple[list[tuple[TournamentStartRefusal, str]], dict]: the
                requirements the field failed, and the details of the refusal
        """
        registrations = self._registrations_repo.list_by_tournament(
            tournament_id=tournament.id
        )
        active = [entry for entry in registrations if entry.is_active()]

        if not active:
            return (
                [
                    (
                        TournamentStartRefusal.NO_REGISTRATIONS,
                        "nobody signed up for it",
                    )
                ],
                {"activeRegistrations": 0, "pendingCheckIns": 0, "pendingPlayers": []},
            )

        pending = [
            entry for entry in active if entry.status != RegistrationStatus.CHECKED_IN
        ]
        details = {
            "activeRegistrations": len(active),
            "pendingCheckIns": len(pending),
            "pendingPlayers": [
                {
                    "registrationId": entry.id,
                    "playerId": entry.player.id,
                    "playerName": entry.player.name,
                }
                for entry in pending[:PENDING_PLAYERS_NAMED]
            ],
            "pendingPlayersTruncated": len(pending) > PENDING_PLAYERS_NAMED,
        }

        if not pending:
            return ([], details)

        return (
            [
                (
                    TournamentStartRefusal.REGISTRATIONS_NOT_CHECKED_IN,
                    f"{len(pending)} of the {len(active)} players have not "
                    "checked in yet",
                )
            ],
            details,
        )

    @staticmethod
    def _require_finishable(tournament: Tournament) -> None:
        """Refuse a tournament whose standings cannot be typed in.

        Args:
            tournament (Tournament): tournament being closed
        Raises:
            ConflictException: the tournament was already finished, was
                cancelled, or has not started yet
        """
        if tournament.status == TournamentStatus.FINISHED:
            raise ConflictException("This tournament was already finished.")

        if tournament.status == TournamentStatus.CANCELLED:
            raise ConflictException("A cancelled tournament cannot be finished.")

        if not tournament.can_be_finished():
            raise ConflictException(
                "Only a tournament that has already started can be finished."
            )

    @staticmethod
    def _validate_placements(placements: list[RegistrationPlacement]) -> None:
        """Check that the standings hand each place, and each registration, out once.

        Args:
            placements (list[RegistrationPlacement]): standings as they arrived
        Raises:
            TournamentException: the first rule the standings break
        """
        taken: set[int] = set()
        listed: set[int] = set()

        for placement in placements:
            if not MIN_PLACEMENT <= placement.placement <= MAX_PLACEMENT:
                raise TournamentException(
                    f"A placement must be between {MIN_PLACEMENT} and {MAX_PLACEMENT}."
                )

            if placement.placement in taken:
                raise TournamentException(
                    f"There is more than one registration for placement "
                    f"{placement.placement}."
                )

            if placement.registration_id in listed:
                raise TournamentException(
                    f"Registration {placement.registration_id} appears in more "
                    "than one placement."
                )

            taken.add(placement.placement)
            listed.add(placement.registration_id)

    @staticmethod
    def _require_placeable(registration: Optional[Registration]) -> Registration:
        """Refuse a placement that cannot be given to this registration.

        Args:
            registration (Optional[Registration]): registration of the
                placement, or None when the tournament has no such row
        Returns:
            Registration: registration the placement can be written to
        Raises:
            NotFoundException: the registration is not part of this tournament
            ConflictException: the player cancelled, is waiting in the queue,
                or never confirmed the seat they were holding
        """
        if not registration:
            raise NotFoundException("Registration not found.")

        if not registration.is_active():
            raise ConflictException(
                "Only a confirmed or checked-in player can be given a placement."
            )

        return registration

    def _require_own_tournament(self, organizer: Organizer, tournament_id: int) -> Tournament:
        """Load a tournament and refuse when it is not owned by the organizer.

        Args:
            organizer (Organizer): logged-in organizer
            tournament_id (int): tournament id
        Returns:
            Tournament: tournament of the organizer
        Raises:
            NotFoundException: the tournament does not exist or belongs to someone else
        """
        tournament = self._repo.get_by_id(tournament_id=tournament_id)

        if not tournament or tournament.company.organizer_id != organizer.id:
            raise NotFoundException("Tournament not found.")

        return tournament

    def _require_active_subscription(self, organizer_id: int) -> Subscription:
        """Refuse when the subscription of the organizer does not allow using the platform.

        Args:
            organizer_id (int): organizer id
        Returns:
            Subscription: the subscription, which allows the platform
        Raises:
            SubscriptionInactiveException: 403, the organizer has no plan, or it was
                never paid or has expired
        """
        subscription = self._subscriptions_service.get_subscription_by_organizer_id(
            organizer_id
        )

        if not subscription.can_use_platform():
            raise SubscriptionInactiveException(subscription.state())

        return subscription

    def _require_free_tournament_quota(
        self, company_id: int, subscription: Subscription, moment: datetime, slots: int = 1
    ) -> None:
        """Refuse one more free tournament when the store used the ones of the month.

        Same shape as the company limit of the plan: a None limit is unlimited.
        The 409 carries `reason` and `details` so the screen writes its own
        sentence instead of reading this one.

        Args:
            company_id (int): store hosting the free tournament
            subscription (Subscription): subscription of the owner of the store
            moment (datetime): any moment of the month the tournament counts in
            slots (int): how many free tournaments are about to be created
        Raises:
            ConflictException: the free tournaments of the month are used up
        """
        plan = subscription.plan

        if plan.free_tournament_limit is None:
            return

        # The creations, single and batch, call this under lock_company.
        # shortcut: the paid-to-free edit counts without it; lock there too if it races.
        used = self._repo.count_free_by_company_in_month(company_id=company_id, moment=moment)

        if used + slots > plan.free_tournament_limit:
            raise ConflictException(
                f"The {plan.name} plan allows {plan.free_tournament_limit} free "
                "tournament(s) per store each month. Cancel a free tournament, "
                "charge an entry fee or upgrade the plan.",
                reason="free_tournament_limit_reached",
                details={
                    "planName": plan.name,
                    "freeTournamentLimit": plan.free_tournament_limit,
                },
            )

    @staticmethod
    def _validate(tournament: Tournament, start_must_be_future: bool) -> None:
        """Check that the schedule, the category and the structure make sense together.

        Args:
            tournament (Tournament): tournament about to be stored
            start_must_be_future (bool): whether the start was just set
        Raises:
            TournamentException: the first rule the tournament breaks
            UnprocessableException: the card format is not one of the game
        """
        TournamentsService._validate_offer(tournament)
        TournamentsService._validate_dates(tournament, start_must_be_future)
        TournamentsService._validate_play(tournament)

    @staticmethod
    def _validate_terms(tournament: Tournament) -> None:
        """Check every rule of _validate that is not about the dates.

        Args:
            tournament (Tournament): tournament about to be stored
        Raises:
            TournamentException: the first rule of the terms the tournament breaks
            UnprocessableException: the card format is not one of the game
        """
        TournamentsService._validate_offer(tournament)
        TournamentsService._validate_play(tournament)

    @staticmethod
    def _validate_offer(tournament: Tournament) -> None:
        """Check that the card format is one of the game and that the prizes make sense.

        Args:
            tournament (Tournament): tournament about to be stored
        Raises:
            TournamentException: a prize breaks a rule of its own
            UnprocessableException: the card format is not one of the game
        """
        if tournament.card_format not in CARD_FORMATS[tournament.game]:
            raise UnprocessableException(
                f"{tournament.card_format.value} is not a card format of {tournament.game.value}.",
                reason="card_format_not_in_game",
                details={"game": tournament.game.value, "cardFormat": tournament.card_format.value},
            )

        TournamentsService._validate_prizes(tournament.prizes)

    @staticmethod
    def _validate_dates(tournament: Tournament, start_must_be_future: bool) -> None:
        """Check that the tournament starts, ends and closes registrations in order.

        Args:
            tournament (Tournament): tournament about to be stored
            start_must_be_future (bool): whether the start was just set
        Raises:
            TournamentException: the first rule of the dates the tournament breaks
        """
        if start_must_be_future and tournament.starts_at <= now():
            raise TournamentException("The tournament must start in the future.")

        if tournament.ends_at <= tournament.starts_at:
            raise TournamentException("The tournament must end after it starts.")

        if tournament.registration_closes_at > tournament.starts_at:
            raise TournamentException("Registrations must close before the tournament starts.")

    @staticmethod
    def _validate_play(tournament: Tournament) -> None:
        """Check that the category and the structure make sense together.

        Args:
            tournament (Tournament): tournament about to be stored
        Raises:
            TournamentException: the first rule of the structure the tournament breaks
        """
        if tournament.requires_decklist and tournament.category not in DECKLIST_CATEGORIES:
            raise TournamentException(
                f"Only {", ".join(DECKLIST_CATEGORIES)} tournaments can require a decklist."
            )

        if tournament.structure != TournamentStructure.SWISS_TOP_CUT:
            if tournament.top_cut is not None:
                raise TournamentException("A top cut only applies to swiss with top cut.")

            TournamentsService._validate_round_robin(tournament)
            return

        if tournament.top_cut not in TOP_CUT_SIZES:
            raise TournamentException(
                f"The top cut must be one of {", ".join(map(str, TOP_CUT_SIZES))}."
            )

        if tournament.top_cut >= tournament.max_players:
            raise TournamentException("The top cut must be smaller than the player limit.")

    @staticmethod
    def _validate_prizes(prizes: list[TournamentPrize]) -> None:
        """Check that the prize list pays each placement once, and pays it something.

        Args:
            prizes (list[TournamentPrize]): prizes about to be stored
        Raises:
            TournamentException: the first rule the list breaks
        """
        rewarded: set[int] = set()

        for prize in prizes:
            if not MIN_PLACEMENT <= prize.placement <= MAX_PLACEMENT:
                raise TournamentException(
                    f"A prize placement must be between {MIN_PLACEMENT} "
                    f"and {MAX_PLACEMENT}."
                )

            if prize.placement in rewarded:
                raise TournamentException(
                    f"There is more than one prize for placement {prize.placement}."
                )

            rewarded.add(prize.placement)

            TournamentsService._validate_prize_fields(prize)

    @staticmethod
    def _validate_prize_fields(prize: TournamentPrize) -> None:
        """Check a prize against the field its kind is carried in.

        Args:
            prize (TournamentPrize): prize about to be stored
        Raises:
            TournamentException: the fields do not match the kind, or the kind
                is listed in neither set of kinds
        """
        if prize.kind in AMOUNT_PRIZE_KINDS:
            TournamentsService._validate_amount_prize(prize)
            return

        if prize.kind in DESCRIBED_PRIZE_KINDS:
            TournamentsService._validate_described_prize(prize)
            return

        # A kind added to PrizeKind and to neither set above ends up here.
        # Refusing it is wrong in a way whoever added the kind sees at once,
        # while handing it to one of the two checks would store a prize that
        # was validated by rules written for something else.
        raise TournamentException(
            f"The prize of placement {prize.placement} is of a kind this "
            "tournament cannot hand out."
        )

    @staticmethod
    def _validate_amount_prize(prize: TournamentPrize) -> None:
        """Check a prize paid in cents, be it money or credit at the store.

        The amount is the whole prize, so it has to be there, and a
        description alongside it would be a second prize nobody reads.

        Args:
            prize (TournamentPrize): prize of a kind in AMOUNT_PRIZE_KINDS
        Raises:
            TournamentException: the amount is missing or negative, or a
                description was sent with it
        """
        if prize.amount_cents is None or prize.amount_cents < 0:
            raise TournamentException(
                f"The {prize.kind.value} prize of placement {prize.placement} "
                "needs an amount in cents of zero or more."
            )

        if prize.description is not None:
            raise TournamentException(
                f"The {prize.kind.value} prize of placement {prize.placement} "
                "cannot carry a description."
            )

    @staticmethod
    def _validate_described_prize(prize: TournamentPrize) -> None:
        """Check a prize handed over as a product.

        The description is the whole prize here, so blank is as empty as
        missing, and an amount alongside it would claim money that is not
        part of the deal.

        Args:
            prize (TournamentPrize): prize of a kind in DESCRIBED_PRIZE_KINDS
        Raises:
            TournamentException: the description is missing or blank, or an
                amount was sent with it
        """
        if not (prize.description or "").strip():
            raise TournamentException(
                f"The {prize.kind.value} prize of placement {prize.placement} "
                "needs a description."
            )

        if prize.amount_cents is not None:
            raise TournamentException(
                f"The {prize.kind.value} prize of placement {prize.placement} "
                "cannot carry an amount."
            )

    @staticmethod
    def _ordered_prizes(prizes: list[TournamentPrize]) -> list[TournamentPrize]:
        """Sort the prizes by placement, the order everything downstream reads them in.

        The client may send them in any order, and the first place still comes
        first in the response and on the screen.

        Args:
            prizes (list[TournamentPrize]): prizes as they arrived
        Returns:
            list[TournamentPrize]: same prizes, first place first
        """
        return sorted(prizes, key=lambda prize: prize.placement)

    @staticmethod
    def _validate_round_robin(tournament: Tournament) -> None:
        """Check that a round robin has at least n-1 rounds.

        The full count (n-1 for an even field, n for an odd one, so the bye
        rotates) is only the suggested value; the organizer may set any number
        from n-1 up to the schema ceiling. The floor guarantees an even field
        is covered completely and an odd field misses at most the pairs of a
        single round, never more.

        Args:
            tournament (Tournament): tournament about to be stored
        Raises:
            TournamentException: fewer than n-1 rounds
        """
        if tournament.structure != TournamentStructure.ROUND_ROBIN:
            return

        if tournament.rounds is None:
            return

        max_players = tournament.max_players

        if tournament.rounds < max_players - 1:
            raise TournamentException(
                f"A round robin with {max_players} players "
                f"needs at least {max_players - 1} rounds."
            )
