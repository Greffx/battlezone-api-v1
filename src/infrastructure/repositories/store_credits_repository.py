"""
@module: store credit repositories
"""

import logging
from typing import Optional

from application.domain.models.address import Address
from application.domain.models.company import Company
from application.domain.models.store_credit import (
    PlayerStoreCredit,
    StoreCreditBalance,
    StoreCreditEntry,
)
from infrastructure.db.queries.store_credit_queries import (
    CREATE_STORE_CREDIT_ENTRY_IF_COVERED,
    GET_LAST_STORE_CREDIT_ENTRY_ID,
    GET_STORE_CREDIT_BALANCE,
    GET_STORE_CREDIT_ENTRY_BY_ID,
    LIST_STORE_CREDIT_BALANCES_BY_PLAYER,
    LIST_STORE_CREDIT_ENTRIES,
    LOCK_PLAYER_FOR_CREDIT,
    SEARCH_STORE_CREDIT_BALANCES_BY_COMPANY,
)
from utils.datetime_utils import now
from utils.exceptions.common_exceptions import RepositoryException
from utils.sql_db_utils import DbUtils

logger = logging.getLogger(__name__)


def escape_like(term: str) -> str:
    """Make typed text literal inside a LIKE pattern.

    A player name is free text, and `%` and `_` are wildcards in LIKE: without
    this, an organizer typing a single `%` would list every customer of the
    store. The backslash goes first, or it would escape the escapes added
    after it.

    Args:
        term (str): text as it was typed
    Returns:
        str: text with the three LIKE metacharacters escaped
    """
    for character in ("\\", "%", "_"):
        term = term.replace(character, "\\" + character)

    return term


class StoreCreditsRepository:
    """Store credits repository class

    There is one table behind all of this and it holds movements, never a
    balance: every balance in here is a SUM over the rows that made it. That
    is deliberate and it is the reason the feature looks like this — a
    `balance_cents` column would be a second answer to the same question, and
    `player.score` already taught this codebase what happens then.
    """

    def __init__(self, connection: Optional[DbUtils] = None):
        self._conn = connection or DbUtils.connect()

    def get_balance(self, *, company_id: int, player_id: int) -> int:
        """Read what a player has to spend at one store

        Args:
            company_id (int): store that owes the credit
            player_id (int): player holding it
        Returns:
            int: balance in cents, zero when there is no movement at all
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    GET_STORE_CREDIT_BALANCE,
                    {"company_id": company_id, "player_id": player_id},
                )

                return cur.fetchone()["balance_cents"]
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(
                f"Error while reading a store credit balance: {exc}"
            ) from exc

    def list_balances_by_player(self, *, player_id: int) -> list[StoreCreditBalance]:
        """List the stores a player has credit at, by store name

        Args:
            player_id (int): player holding the credit
        Returns:
            list[StoreCreditBalance]: one balance per store, empty when the
                player has nothing anywhere
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    LIST_STORE_CREDIT_BALANCES_BY_PLAYER, {"player_id": player_id}
                )

                return [self._build_balance(row) for row in cur.fetchall()]
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(
                f"Error while listing the store credit of a player: {exc}"
            ) from exc

    def search_balances_by_company(
        self, *, company_id: int, term: Optional[str] = None
    ) -> list[PlayerStoreCredit]:
        """List the players who hold credit at one store, by name

        Args:
            company_id (int): store the organizer is looking at
            term (Optional[str]): piece of a player name, case insensitive;
                None lists every customer of the store
        Returns:
            list[PlayerStoreCredit]: one balance per player, empty when
                nobody matches
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    SEARCH_STORE_CREDIT_BALANCES_BY_COMPANY,
                    {
                        "company_id": company_id,
                        "pattern": f"%{escape_like(term)}%" if term else None,
                    },
                )

                return [PlayerStoreCredit.model_validate(row) for row in cur.fetchall()]
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(
                f"Error while searching the store credit of a company: {exc}"
            ) from exc

    def list_entries(self, *, company_id: int, player_id: int) -> list[StoreCreditEntry]:
        """List the movements behind one balance, newest first

        Args:
            company_id (int): store that owes the credit
            player_id (int): player holding it
        Returns:
            list[StoreCreditEntry]: movements, empty when there are none
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    LIST_STORE_CREDIT_ENTRIES,
                    {"company_id": company_id, "player_id": player_id},
                )

                return [
                    StoreCreditEntry.model_validate(row) for row in cur.fetchall()
                ]
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(
                f"Error while listing store credit movements: {exc}"
            ) from exc

    def get_entry(self, *, entry_id: int) -> Optional[StoreCreditEntry]:
        """Read one movement, with the tournament and the name behind it

        Args:
            entry_id (int): movement id
        Returns:
            Optional[StoreCreditEntry]: movement, or None when there is none
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(GET_STORE_CREDIT_ENTRY_BY_ID, {"id": entry_id})
                row = cur.fetchone()

                return StoreCreditEntry.model_validate(row) if row else None
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(
                f"Error while reading a store credit movement: {exc}"
            ) from exc

    def get_last_entry_id(self, *, company_id: int, player_id: int) -> Optional[int]:
        """Read which movement of a balance is the last one

        Args:
            company_id (int): store that owes the credit
            player_id (int): player holding it
        Returns:
            Optional[int]: id of the newest movement, None when there is none
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    GET_LAST_STORE_CREDIT_ENTRY_ID,
                    {"company_id": company_id, "player_id": player_id},
                )

                return cur.fetchone()["last_id"]
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(
                f"Error while reading the last store credit movement: {exc}"
            ) from exc

    def add_entry(self, entry: StoreCreditEntry) -> Optional[StoreCreditEntry]:
        """Key a movement in, unless it would take the balance below zero

        The lock and the guarded insert are two halves of one rule. The lock
        serializes the sales of a player, so the sum the insert checks is the
        one that includes whatever was rung up a millisecond earlier; the
        guard in the statement is what refuses the movement. Answering None
        instead of raising keeps the refusal where it belongs: the service
        knows the available balance and owes the organizer a sentence that
        says it.

        Args:
            entry (StoreCreditEntry): movement to write, amount signed
        Returns:
            Optional[StoreCreditEntry]: movement as stored, or None when it
                would have overdrawn the balance
        Raises:
            RepositoryException: when the transaction fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(LOCK_PLAYER_FOR_CREDIT, {"player_id": entry.player_id})
                cur.execute(CREATE_STORE_CREDIT_ENTRY_IF_COVERED, entry_params(entry))

                if cur.rowcount == 0:
                    # The guard refused it. The rollback releases the player
                    # for whoever is waiting behind this call.
                    self._conn.rollback()
                    return None

                entry_id = cur.fetchone()["id"]
                cur.execute(GET_STORE_CREDIT_ENTRY_BY_ID, {"id": entry_id})
                row = cur.fetchone()
                self._conn.commit()

                return StoreCreditEntry.model_validate(row)
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(
                f"Error while adding a store credit movement: {exc}"
            ) from exc

    def add_reversal(
        self, entry: StoreCreditEntry, *, undone_id: int
    ) -> Optional[StoreCreditEntry]:
        """Key the opposite of a movement in, while it is still the last one

        Three things have to be true at the same instant for a reversal to be
        written, and the lock is what makes "the same instant" mean anything:
        the movement being undone is still the newest of that pair, the
        opposite amount does not overdraw the balance, and nothing else is
        being rung up for the player. Without the lock, two undos arriving
        together would both read the same last movement and both reverse it,
        and the balance would be off by the amount twice.

        Answering None instead of raising keeps the refusal where it belongs:
        the service reads back why it failed and owes the organizer a sentence
        that says whether somebody else moved the balance or whether there is
        not enough credit left to take back.

        Args:
            entry (StoreCreditEntry): the opposite movement to write
            undone_id (int): movement being undone, which must still be the
                newest one of the pair
        Returns:
            Optional[StoreCreditEntry]: movement as stored, or None when it
                was refused
        Raises:
            RepositoryException: when the transaction fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(LOCK_PLAYER_FOR_CREDIT, {"player_id": entry.player_id})
                cur.execute(
                    GET_LAST_STORE_CREDIT_ENTRY_ID,
                    {"company_id": entry.company_id, "player_id": entry.player_id},
                )

                if cur.fetchone()["last_id"] != undone_id:
                    # Something was keyed in after the service decided this
                    # was the last movement. The rollback releases the player.
                    self._conn.rollback()
                    return None

                cur.execute(CREATE_STORE_CREDIT_ENTRY_IF_COVERED, entry_params(entry))

                if cur.rowcount == 0:
                    self._conn.rollback()
                    return None

                entry_id = cur.fetchone()["id"]
                cur.execute(GET_STORE_CREDIT_ENTRY_BY_ID, {"id": entry_id})
                row = cur.fetchone()
                self._conn.commit()

                return StoreCreditEntry.model_validate(row)
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(
                f"Error while reversing a store credit movement: {exc}"
            ) from exc

    @staticmethod
    def _build_balance(row: dict) -> StoreCreditBalance:
        """Build a balance and the store behind it out of one grouped row.

        Args:
            row (dict): company and address columns with the summed balance
        Returns:
            StoreCreditBalance: balance of the player at that store
        """
        address = Address(
            id=row["address_id"],
            street=row["street"],
            city=row["city"],
            state=row["state"],
            zip_code=row["zip_code"],
            latitude=row["latitude"],
            longitude=row["longitude"],
        )

        return StoreCreditBalance(
            company=Company.model_validate({**row, "address": address}),
            balance_cents=row["balance_cents"],
        )


def entry_params(entry: StoreCreditEntry) -> dict:
    """Bind a movement to the columns of store_credit_entry.

    A module function and not a method, because the transaction that closes a
    tournament writes these rows on its own cursor, in TournamentsRepository,
    and the two writers must not drift into two spellings of the same row.

    `created_at` is filled here rather than left to the column default: the
    default is CURRENT_TIMESTAMP, and everything else in this codebase dates
    itself from `datetime_utils.now()`, which is the one clock that agrees
    with the naive TIMESTAMP columns whatever timezone the machine runs in.

    Args:
        entry (StoreCreditEntry): movement about to be written
    Returns:
        dict: named parameters of the insert
    """
    return {
        "company_id": entry.company_id,
        "player_id": entry.player_id,
        "amount_cents": entry.amount_cents,
        "reason": entry.reason.value,
        "note": entry.note,
        "created_by": entry.created_by,
        "tournament_id": entry.tournament_id,
        "created_at": entry.created_at or now(),
    }
