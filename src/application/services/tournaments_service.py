"""
@module: tournament service class
"""

import logging
from datetime import datetime
from typing import Optional

from application.domain.enums.card_game import CardGame
from application.domain.enums.tournament_category import TournamentCategory
from application.domain.enums.tournament_status import TournamentStatus
from application.domain.enums.tournament_structure import TournamentStructure
from application.domain.models.organizer import Organizer
from application.domain.models.tournament import Tournament
from application.services.companies_service import CompaniesService
from application.services.subscriptions_service import SubscriptionsService
from infrastructure.repositories.tournaments_repository import TournamentsRepository
from utils.exceptions.common_exceptions import (
    ConflictException,
    ForbiddenException,
    NotFoundException,
    TournamentException,
)

logger = logging.getLogger(__name__)

TOP_CUT_SIZES = (2, 4, 8, 16, 32, 64)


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
    ):
        self._repo = repo or TournamentsRepository()
        self._companies_service = companies_service or CompaniesService()
        self._subscriptions_service = subscriptions_service or SubscriptionsService()

    def list_open(
        self,
        *,
        game: Optional[CardGame] = None,
        city: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> list[Tournament]:
        """List the tournaments players can sign up for, soonest first

        Args:
            game (Optional[CardGame]): only tournaments of this game
            city (Optional[str]): only tournaments in this city
            page (int): page number, starting at 1
            page_size (int): tournaments per page
        Returns:
            list[Tournament]: open tournaments
        """
        return self._repo.list_open(
            now=datetime.now(),
            game=game,
            city=city,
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
        rounds: Optional[int] = None,
        top_cut: Optional[int] = None,
        max_players: int,
        entry_fee: int = 0,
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
            rounds (Optional[int]): number of swiss rounds
            top_cut (Optional[int]): players that advance to the elimination phase
            max_players (int): player limit
            entry_fee (int): entry fee in cents
            starts_at (datetime): start of the tournament
            ends_at (datetime): end of the tournament
            registration_closes_at (datetime): registration deadline
        Returns:
            Tournament: created tournament
        Raises:
            ForbiddenException: the subscription is inactive
            NotFoundException: the company does not exist or belongs to someone else
            ConflictException: the organizer has no active company, or the
                chosen company is deactivated
            TournamentException: the dates or the structure are inconsistent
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

        self._require_active_subscription(organizer_id=company.organizer_id)

        tournament = Tournament(
            company=company,
            name=name,
            description=description,
            game=game,
            category=category,
            structure=structure,
            rounds=rounds,
            top_cut=top_cut,
            max_players=max_players,
            entry_fee=entry_fee,
            starts_at=starts_at,
            ends_at=ends_at,
            registration_closes_at=registration_closes_at,
            status=TournamentStatus.DRAFT,
        )
        self._validate(tournament, start_must_be_future=True)

        logger.info("Creating tournament for company %s.", company.id)
        return self._repo.create(tournament=tournament)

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
        return self._repo.list_by_organizer(
            organizer_id=organizer.id, company_id=company_id, status=status
        )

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
        rounds: Optional[int] = None,
        top_cut: Optional[int] = None,
        max_players: Optional[int] = None,
        entry_fee: Optional[int] = None,
        starts_at: Optional[datetime] = None,
        ends_at: Optional[datetime] = None,
        registration_closes_at: Optional[datetime] = None,
    ) -> Tournament:
        """Update a tournament of the logged-in organizer

        Omitted fields keep the stored value. The company is not editable.
        Moving away from swiss with top cut drops the stored top cut.

        Args:
            organizer (Organizer): logged-in organizer
            tournament_id (int): tournament id
            name (Optional[str]): new name
            description (Optional[str]): new description
            game (Optional[CardGame]): new card game
            category (Optional[TournamentCategory]): new category
            structure (Optional[TournamentStructure]): new structure
            rounds (Optional[int]): new number of swiss rounds
            top_cut (Optional[int]): new top cut size
            max_players (Optional[int]): new player limit
            entry_fee (Optional[int]): new entry fee in cents
            starts_at (Optional[datetime]): new start
            ends_at (Optional[datetime]): new end
            registration_closes_at (Optional[datetime]): new registration deadline
        Returns:
            Tournament: tournament as stored
        Raises:
            NotFoundException: the tournament does not exist or belongs to someone else
            ConflictException: the tournament is no longer editable
            TournamentException: the dates or the structure are inconsistent
        """
        tournament = self._require_own_tournament(organizer=organizer, tournament_id=tournament_id)

        if not tournament.is_editable():
            raise ConflictException("Only draft or open tournaments can be edited.")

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
                "rounds": rounds if rounds is not None else tournament.rounds,
                "top_cut": top_cut,
                "max_players": max_players or tournament.max_players,
                "entry_fee": entry_fee if entry_fee is not None else tournament.entry_fee,
                "starts_at": starts_at or tournament.starts_at,
                "ends_at": ends_at or tournament.ends_at,
                "registration_closes_at": registration_closes_at
                or tournament.registration_closes_at,
            }
        )
        self._validate(updated, start_must_be_future=starts_at is not None)

        logger.info("Updating tournament %s.", tournament_id)
        return self._repo.update(tournament=updated)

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
                deactivated, or the registration deadline has passed
        """
        tournament = self._require_own_tournament(organizer=organizer, tournament_id=tournament_id)

        if tournament.status != TournamentStatus.DRAFT:
            raise ConflictException("Only draft tournaments can be published.")

        if not tournament.company.active:
            raise ConflictException("This company is deactivated.")

        if tournament.registration_closes_at <= datetime.now():
            raise ConflictException("The registration deadline has already passed.")

        self._require_active_subscription(organizer_id=tournament.company.organizer_id)

        logger.info("Publishing tournament %s.", tournament_id)
        return self._repo.update_status(
            tournament_id=tournament_id, status=TournamentStatus.OPEN
        )

    def cancel_tournament(self, organizer: Organizer, tournament_id: int) -> None:
        """Cancel a tournament of the logged-in organizer

        The record is kept, so the history stays readable.

        Args:
            organizer (Organizer): logged-in organizer
            tournament_id (int): tournament id
        Raises:
            NotFoundException: the tournament does not exist or belongs to someone else
            ConflictException: the tournament is already finished or cancelled
        """
        tournament = self._require_own_tournament(organizer=organizer, tournament_id=tournament_id)

        if tournament.status in (TournamentStatus.FINISHED, TournamentStatus.CANCELLED):
            raise ConflictException("This tournament can no longer be cancelled.")

        logger.info("Cancelling tournament %s.", tournament_id)
        self._repo.update_status(tournament_id=tournament_id, status=TournamentStatus.CANCELLED)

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

    def _require_active_subscription(self, organizer_id: int) -> None:
        """Refuse when the subscription of the organizer does not allow using the platform.

        Args:
            organizer_id (int): organizer id
        Raises:
            SubscriptionException: the organizer has no subscription
            ForbiddenException: the subscription is inactive
        """
        subscription = self._subscriptions_service.get_subscription_by_organizer_id(
            organizer_id
        )

        if not subscription.can_use_platform():
            raise ForbiddenException("The subscription is inactive.")

    @staticmethod
    def _validate(tournament: Tournament, start_must_be_future: bool) -> None:
        """Check that the schedule and the structure make sense together.

        Args:
            tournament (Tournament): tournament about to be stored
            start_must_be_future (bool): whether the start was just set
        Raises:
            TournamentException: the first rule the tournament breaks
        """
        if start_must_be_future and tournament.starts_at <= datetime.now():
            raise TournamentException("The tournament must start in the future.")

        if tournament.ends_at <= tournament.starts_at:
            raise TournamentException("The tournament must end after it starts.")

        if tournament.registration_closes_at > tournament.starts_at:
            raise TournamentException("Registrations must close before the tournament starts.")

        if tournament.structure != TournamentStructure.SWISS_TOP_CUT:
            if tournament.top_cut is not None:
                raise TournamentException("A top cut only applies to swiss with top cut.")
            return

        if tournament.top_cut not in TOP_CUT_SIZES:
            raise TournamentException(
                f"The top cut must be one of {", ".join(map(str, TOP_CUT_SIZES))}."
            )

        if tournament.top_cut >= tournament.max_players:
            raise TournamentException("The top cut must be smaller than the player limit.")
