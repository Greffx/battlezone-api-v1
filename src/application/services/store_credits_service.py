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
    ConflictException,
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

    A movement is never deleted or edited, so taking one back means writing
    the opposite one. Only the newest movement of a (company, player) pair can
    be taken back, and only when the counter is the one who wrote it: what the
    close of a tournament handed out belongs to the story of that tournament,
    and an organizer who needs to correct it keys an adjustment of their own.
    `can_undo` answers that question on every read, so the screen draws the
    arrow where the rule actually allows it instead of guessing.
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

        Each movement also says whether it can be taken back, answered here
        and not on the screen: the rule is about the newest movement of this
        pair and about who wrote it, and a client that worked it out from the
        order of the list would be a second copy of a rule that lives here.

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
        self._require_player_by_id(player_id, deleted_too=True)

        entries = self._repo.list_entries(company_id=company_id, player_id=player_id)
        # The newest by id and not the first of the list: the order of the
        # statement is a presentation choice, and which movement is the last
        # one is the rule.
        last_id = max((entry.id for entry in entries), default=None)

        for entry in entries:
            entry.can_undo = entry.id == last_id and self._is_reversible(entry)

        return entries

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
        counter and the organizer records it. The three tournament reasons
        are refused here, because the transactions that start and close a
        tournament are what write them — accepting one from a request would
        let the same tournament credit a player twice, with the statement
        saying so.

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
        # A player who deleted the account can still be owed: the organizer may take credit
        # away from them (to settle it), never give them more.
        self._require_player_by_id(player_id, deleted_too=amount_cents < 0)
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

        # It is the newest movement of the pair as of this write, so the
        # counter can take it straight back — which is what the screen that
        # just drew this line needs to know.
        entry.can_undo = self._is_reversible(entry)

        return entry, self._repo.get_balance(
            company_id=company_id, player_id=player_id
        )

    def undo_entry(
        self, organizer: Organizer, *, company_id: int, player_id: int, entry_id: int
    ) -> tuple[StoreCreditEntry, int]:
        """Take the newest movement of a balance back, by writing its opposite

        Nothing is deleted and nothing is edited: the undo is a movement like
        any other, with the opposite amount, the reason `adjustment` and a
        note that says which movement it reverses. The statement therefore
        reads as what really happened — credit was granted, and then taken
        back by whoever took it back — instead of as a line that silently
        changed its mind.

        Three rules, and all three are the same rules `can_undo` answers with:
        only the newest movement of the pair can be taken back, only a
        movement the counter itself keyed in can, and the balance may not end
        up negative. The last one cannot actually trigger for the newest
        movement — undoing it restores the balance the store had before it,
        which was not negative — and it is still checked, because the
        statement that writes the row is the authority on that and not this
        reasoning.

        Args:
            organizer (Organizer): logged-in organizer
            company_id (int): store of the organizer
            player_id (int): player whose balance moves back
            entry_id (int): movement to take back
        Returns:
            tuple[StoreCreditEntry, int]: the opposite movement as stored, and
                the balance it leaves behind
        Raises:
            NotFoundException: there is no such store, player or movement, or
                the movement belongs to another pair
            ForbiddenException: the store belongs to another organizer
            ConflictException: the movement is not the newest one of the pair,
                or it is one the start or the close of a tournament wrote
            StoreCreditException: the opposite movement would leave the
                balance negative
        """
        self._require_own_company(organizer=organizer, company_id=company_id)
        self._require_player_by_id(player_id, deleted_too=True)

        entry = self._repo.get_entry(entry_id=entry_id)

        # The pair is checked and not trusted from the path: a movement of
        # another store, or of another player of this store, is not this
        # request's to reverse, and answering 404 says exactly as much about
        # it as the organizer is owed.
        if (
            entry is None
            or entry.company_id != company_id
            or entry.player_id != player_id
        ):
            raise NotFoundException("Store credit movement not found.")

        if not self._is_reversible(entry):
            raise ConflictException(
                f"A {entry.reason.value} is written by the start or the close of a tournament "
                f"and is part of its story, so it cannot be undone. Key an "
                f"adjustment in instead.",
                reason="reason_not_undoable",
            )

        if self._last_entry_id(company_id, player_id) != entry.id:
            raise self._not_the_last_movement()

        logger.info(
            "Reversing the store credit movement %s of player %s at company %s.",
            entry.id,
            player_id,
            company_id,
        )
        stored = self._repo.add_reversal(
            StoreCreditEntry(
                company_id=company_id,
                player_id=player_id,
                amount_cents=-entry.amount_cents,
                reason=StoreCreditReason.ADJUSTMENT,
                note=(
                    f"Reversal of movement {entry.id}, keyed in as "
                    f"{entry.reason.value}."
                ),
                created_by=organizer.user_id,
            ),
            undone_id=entry.id,
        )

        if stored is None:
            # The write refused it. Which of the two guards did is read back
            # here only to pick the refusal to print: the row was not written
            # either way.
            if self._last_entry_id(company_id, player_id) != entry.id:
                raise self._not_the_last_movement()

            raise self._overdraft(
                self._repo.get_balance(company_id=company_id, player_id=player_id)
            )

        stored.can_undo = self._is_reversible(stored)

        return stored, self._repo.get_balance(
            company_id=company_id, player_id=player_id
        )

    def _last_entry_id(self, company_id: int, player_id: int) -> Optional[int]:
        """Read which movement of a balance is the newest one.

        Args:
            company_id (int): store that owes the credit
            player_id (int): player holding it
        Returns:
            Optional[int]: id of the newest movement, None when there is none
        """
        return self._repo.get_last_entry_id(
            company_id=company_id, player_id=player_id
        )

    @staticmethod
    def _is_reversible(entry: StoreCreditEntry) -> bool:
        """Whether a movement is one the counter may take back at all.

        CLIENT_REASONS and not a list of its own, and the overlap is not a
        coincidence: what the counter was allowed to write, the counter is
        allowed to take back. The three tournament reasons are written by the
        start and the close of a tournament, and undoing one would leave the
        tournament saying it paid a cashback or a refund that the balance no
        longer shows.

        The reversal itself is an `adjustment`, so it is reversible in turn:
        undoing an undo re-applies the original movement, and both of them
        stay in the statement, which is the honest reading of what happened.

        Args:
            entry (StoreCreditEntry): movement being considered
        Returns:
            bool: True when its reason is one the counter writes
        """
        return entry.reason in CLIENT_REASONS

    @staticmethod
    def _not_the_last_movement() -> ConflictException:
        """Build the refusal of an undo that is not the newest movement.

        Returns:
            ConflictException: the refusal to raise
        """
        return ConflictException(
            "Only the newest movement of this player at this store can be "
            "undone, and this one is not it any more. Reload the statement to "
            "see what was keyed in after it.",
            reason="not_the_last_entry",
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
                f"tournament starts or is closed. Use one of {allowed}."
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

    def _require_player_by_id(self, player_id: int, *, deleted_too: bool = False) -> Player:
        """Load a player by id, for the organizer reading or crediting them.

        A player whose account was deleted is a 404 here like any unknown id, so nobody is
        credited again. The reads and the movements that settle what the store already
        owes pass `deleted_too`: the balance is the store's debt, and an organizer who cannot
        open the row cannot settle it.

        Checked rather than left to the foreign key: a movement for a player
        who does not exist would come back as a 500 out of the database, and
        the organizer typed that id by picking a name off a list that can go
        stale while the screen is open.

        Args:
            player_id (int): player id
            deleted_too (bool): also accept a player whose account was deleted
        Returns:
            Player: player profile
        Raises:
            NotFoundException: there is no player with this id
        """
        if deleted_too:
            player = self._players_repo.get_by_id_any_state(player_id=player_id)
        else:
            player = self._players_repo.get_by_id(player_id=player_id)

        if not player:
            raise NotFoundException("Player not found.")

        return player
