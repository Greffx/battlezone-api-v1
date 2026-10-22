"""
@module: store credit service class
"""

import logging
from typing import Optional

from application.domain.enums.store_credit_reason import (
    CLIENT_REASONS,
    REASONS_REQUIRING_NOTE,
    StoreCreditReason,
)
from application.domain.models.company import Company
from application.domain.models.organizer import Organizer
from application.domain.models.player import Player
from application.domain.models.store_credit import (
    PlayerStoreCredit,
    StoreCreditBalance,
    StoreCreditEntry,
)
from application.domain.models.user import User
from application.services.company_images_service import CompanyImagesService
from infrastructure.repositories.companies_repository import CompaniesRepository
from infrastructure.repositories.players_repository import PlayersRepository
from infrastructure.repositories.store_credits_repository import StoreCreditsRepository
from utils.exceptions.common_exceptions import (
    ForbiddenException,
    NotFoundException,
    StoreCreditException,
)

logger = logging.getLogger(__name__)


class StoreCreditsService:
    """Store credit service class

    Store credit is money a shop owes a player, and it is kept as the list of
    movements that made it rather than as a balance: every number this service
    answers is a SUM over `store_credit_entry`. Nothing here may ever write a
    total, no matter how convenient — `player.score` went that way and had to
    be reconciled by a migration.

    The credit belongs to the shop, so the key is always (company, player). A
    chain keeps one balance per shop, because the credit is handed over a
    counter and that counter is in one city.

    The sign of `amount_cents` is the whole of the direction: positive grants,
    negative consumes. The reason is a label on top of it and does not imply a
    sign, which is deliberate — an `adjustment` corrects in both directions,
    and reading the direction off the number means no caller and no report has
    to know the meaning of five words to add a column up.

    There is exactly one rule about the number itself: a movement may not take
    the balance below zero. A negative balance would be the shop asking a
    player for money, which is not a thing this product does.
    """

    def __init__(
        self,
        repo: Optional[StoreCreditsRepository] = None,
        companies_repo: Optional[CompaniesRepository] = None,
        players_repo: Optional[PlayersRepository] = None,
        images_service: Optional[CompanyImagesService] = None,
    ):
        self._repo = repo or StoreCreditsRepository()
        self._companies_repo = companies_repo or CompaniesRepository()
        self._players_repo = players_repo or PlayersRepository()
        self._images_service = images_service or CompanyImagesService()

    def list_my_balances(self, user: User) -> list[StoreCreditBalance]:
        """List the stores the logged-in player has credit at

        Only the ones with something in them: a wallet is read to find out
        where there is money to spend, and a store whose credit was spent to
        the last cent is not an answer to that question. The statement of
        that store can still be opened directly.

        Args:
            user (User): logged-in user
        Returns:
            list[StoreCreditBalance]: one balance per store, empty when the
                player has credit nowhere
        Raises:
            NotFoundException: the account has no player profile, which is
                the case for an organizer and for anyone who never signed up
        """
        player = self._require_player(user)
        balances = self._repo.list_balances_by_player(player_id=player.id)

        # The picture is on disk and not in the row the balance was summed
        # from, so it is answered here instead of leaving the wallet to find
        # out with one failed image request per store.
        for balance in balances:
            balance.has_image = self._images_service.exists(
                company_id=balance.company.id
            )

        return balances

    def list_my_entries(self, user: User, *, company_id: int) -> list[StoreCreditEntry]:
        """List what moved the credit of the logged-in player at one store

        Newest first, which is how a statement is read. No ownership check is
        needed on the store: the player is only ever shown their own rows, and
        a store they have never been to answers an empty list.

        Args:
            user (User): logged-in user
            company_id (int): store whose statement to read
        Returns:
            list[StoreCreditEntry]: movements, newest first
        Raises:
            NotFoundException: the account has no player profile
        """
        player = self._require_player(user)

        return self._repo.list_entries(company_id=company_id, player_id=player.id)

    def list_company_balances(
        self, organizer: Organizer, *, company_id: int, search: Optional[str] = None
    ) -> list[PlayerStoreCredit]:
        """List who holds credit at a store of the logged-in organizer

        Matched on a piece of the name, ignoring case, because this is the box
        the organizer types into with the player standing at the counter.

        A balance of zero is part of the answer here, unlike in the wallet of
        the player: the organizer is looking somebody up, and "this player has
        nothing left" is the answer they need. Dropping the row would make a
        spent balance look exactly like a misspelled name.

        Args:
            organizer (Organizer): logged-in organizer
            company_id (int): store of the organizer
            search (Optional[str]): piece of a player name; None lists every
                customer of the store
        Returns:
            list[PlayerStoreCredit]: one balance per player, by name
        Raises:
            NotFoundException: there is no such store
            ForbiddenException: the store belongs to another organizer
        """
        self._require_own_company(organizer=organizer, company_id=company_id)

        return self._repo.search_balances_by_company(
            company_id=company_id, term=search
        )

    def list_company_entries(
        self, organizer: Organizer, *, company_id: int, player_id: int
    ) -> list[StoreCreditEntry]:
        """List the movements of one player at a store of the logged-in organizer

        The same statement the player reads, plus who keyed each movement in:
        behind the counter the question is often "who gave this credit away",
        and the name is the only thing that answers it.

        Args:
            organizer (Organizer): logged-in organizer
            company_id (int): store of the organizer
            player_id (int): player whose statement to read
        Returns:
            list[StoreCreditEntry]: movements, newest first
        Raises:
            NotFoundException: there is no such store or no such player
            ForbiddenException: the store belongs to another organizer
        """
        self._require_own_company(organizer=organizer, company_id=company_id)
        self._require_player_by_id(player_id)

        return self._repo.list_entries(company_id=company_id, player_id=player_id)

    def add_entry(
        self,
        organizer: Organizer,
        *,
        company_id: int,
        player_id: int,
        amount_cents: int,
        reason: StoreCreditReason,
        note: Optional[str] = None,
    ) -> tuple[StoreCreditEntry, int]:
        """Key a movement in at the counter of a store of the logged-in organizer

        This is the only way credit is spent: the player asks for it at the
        counter and the organizer records it. The two tournament reasons are
        refused here, because the transaction that closes a tournament is what
        writes them — accepting one from a request would let the same
        tournament credit a player twice, with the statement saying so.

        The balance after the movement is answered along with it, so the
        screen does not have to read it again to redraw the counter.

        Args:
            organizer (Organizer): logged-in organizer
            company_id (int): store of the organizer
            player_id (int): player whose balance moves
            amount_cents (int): signed amount, positive grants and negative
                consumes
            reason (StoreCreditReason): why the movement exists
            note (Optional[str]): free text, mandatory for the reasons that
                cannot be read without one
        Returns:
            tuple[StoreCreditEntry, int]: movement as stored, and the balance
                it leaves behind
        Raises:
            NotFoundException: there is no such store or no such player
            ForbiddenException: the store belongs to another organizer
            StoreCreditException: the reason is one only the system writes,
                the amount is zero, the note is missing, or the movement
                would take the balance below zero
        """
        self._require_own_company(organizer=organizer, company_id=company_id)
        self._require_player_by_id(player_id)
        self._validate_movement(amount_cents=amount_cents, reason=reason, note=note)

        balance = self._repo.get_balance(company_id=company_id, player_id=player_id)

        if balance + amount_cents < 0:
            raise self._overdraft(balance)

        logger.info(
            "Recording a %s of %s cents for player %s at company %s.",
            reason.value,
            amount_cents,
            player_id,
            company_id,
        )
        entry = self._repo.add_entry(
            StoreCreditEntry(
                company_id=company_id,
                player_id=player_id,
                amount_cents=amount_cents,
                reason=reason,
                note=(note or "").strip() or None,
                created_by=organizer.user_id,
            )
        )

        if entry is None:
            # Another sale was rung up between the reading above and the
            # write, and the guard in the statement caught it. The balance is
            # read again so the refusal names what is really left.
            raise self._overdraft(
                self._repo.get_balance(company_id=company_id, player_id=player_id)
            )

        return entry, self._repo.get_balance(
            company_id=company_id, player_id=player_id
        )

    @staticmethod
    def _validate_movement(
        *, amount_cents: int, reason: StoreCreditReason, note: Optional[str]
    ) -> None:
        """Check a movement that arrived from the counter.

        Args:
            amount_cents (int): signed amount as it arrived
            reason (StoreCreditReason): reason as it arrived
            note (Optional[str]): note as it arrived
        Raises:
            StoreCreditException: the reason belongs to the system, the
                amount moves nothing, or the note is missing
        """
        if reason not in CLIENT_REASONS:
            allowed = ", ".join(sorted(entry.value for entry in CLIENT_REASONS))
            raise StoreCreditException(
                f"The reason {reason.value} is written by the system when a "
                f"tournament is closed. Use one of {allowed}."
            )

        if amount_cents == 0:
            raise StoreCreditException(
                "A movement of zero cents changes nothing: send what the "
                "balance should move by, positive to grant and negative to "
                "consume."
            )

        if reason in REASONS_REQUIRING_NOTE and not (note or "").strip():
            raise StoreCreditException(
                f"A {reason.value} movement needs a note saying why it exists."
            )

    @staticmethod
    def _overdraft(balance: int) -> StoreCreditException:
        """Build the refusal of a movement that would overdraw the balance.

        The available balance travels in `details` as well as in the prose:
        the API answers in English and the counter screen is in Portuguese, so
        a client that had to show the number would otherwise be parsing a
        sentence it does not own.

        Args:
            balance (int): balance the player really has at this store
        Returns:
            StoreCreditException: the refusal to raise
        """
        return StoreCreditException(
            f"This movement would leave the balance negative. The player has "
            f"{balance} cents of credit at this store.",
            details={"balanceCents": balance},
        )

    def _require_own_company(self, *, organizer: Organizer, company_id: int) -> Company:
        """Load a store and refuse when it is not the organizer's own.

        It answers 403 and not the 404 the rest of the codebase answers for
        somebody else's record. The contract of these endpoints asks for it,
        and the trade is a fair one here: a company id is not a secret — the
        public tournament listing hands them out — so there is nothing left to
        hide, and an organizer who mistyped their own id is told they are
        looking at a store instead of that no such store exists.

        Args:
            organizer (Organizer): logged-in organizer
            company_id (int): company id
        Returns:
            Company: the store, with its address
        Raises:
            NotFoundException: there is no company with this id
            ForbiddenException: the company belongs to another organizer
        """
        company = self._companies_repo.get_by_id(company_id=company_id)

        if not company:
            raise NotFoundException("Company not found.")

        if company.organizer_id != organizer.id:
            raise ForbiddenException("This company belongs to another organizer.")

        return company

    def _require_player(self, user: User) -> Player:
        """Load the player profile of the logged-in account.

        Args:
            user (User): logged-in user
        Returns:
            Player: player profile
        Raises:
            NotFoundException: the account has no player profile
        """
        player = self._players_repo.get_by_user_id(user_id=user.id)

        if not player:
            raise NotFoundException("Player profile not found.")

        return player

    def _require_player_by_id(self, player_id: int) -> Player:
        """Load a player by id, for the organizer reading or crediting them.

        Checked rather than left to the foreign key: a movement for a player
        who does not exist would come back as a 500 out of the database, and
        the organizer typed that id by picking a name off a list that can go
        stale while the screen is open.

        Args:
            player_id (int): player id
        Returns:
            Player: player profile
        Raises:
            NotFoundException: there is no player with this id
        """
        player = self._players_repo.get_by_id(player_id=player_id)

        if not player:
            raise NotFoundException("Player not found.")

        return player
