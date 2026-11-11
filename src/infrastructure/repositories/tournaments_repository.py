"""
@module: tournament repositories
"""

import logging
from collections import defaultdict
from datetime import datetime
from typing import Optional

from application.domain.enums.card_game import CardGame
from application.domain.enums.store_credit_reason import StoreCreditReason
from application.domain.enums.tournament_status import TournamentStatus
from application.domain.models.address import Address
from application.domain.models.company import Company
from application.domain.models.registration_placement import TournamentAward
from application.domain.models.store_credit import StoreCreditEntry
from application.domain.models.tournament import Tournament
from application.domain.models.tournament_prize import TournamentPrize
from infrastructure.db.queries.player_queries import ADD_PLAYER_RESULT
from infrastructure.db.queries.registration_queries import SET_REGISTRATION_AWARD
from infrastructure.db.queries.store_credit_queries import CREATE_STORE_CREDIT_ENTRY
from infrastructure.db.queries.tournament_queries import (
    CANCEL_UNPAID_REGISTRATIONS,
    COUNT_FREE_TOURNAMENTS_BY_COMPANY_IN_MONTH,
    CREATE_TOURNAMENT,
    CREATE_TOURNAMENT_PRIZE,
    DELETE_TOURNAMENT_PRIZES,
    FINISH_TOURNAMENT,
    GET_TOURNAMENT_BY_ID,
    HAS_SUBMITTED_DECKLIST,
    LIST_OPEN_TOURNAMENTS,
    LIST_PRIZES_BY_TOURNAMENT,
    LIST_PRIZES_BY_TOURNAMENTS,
    LIST_TOURNAMENTS_BY_ORGANIZER,
    LOCK_COMPANY,
    LOCK_TOURNAMENT,
    REFUND_MISSING_DECKLISTS,
    START_TOURNAMENT,
    UPDATE_TOURNAMENT,
    UPDATE_TOURNAMENT_STATUS,
)
from infrastructure.repositories.store_credits_repository import entry_params
from utils import datetime_utils
from utils.exceptions.common_exceptions import RepositoryException
from utils.sql_db_utils import DbUtils

logger = logging.getLogger(__name__)


class TournamentsRepository:
    """Tournaments repository class

    The prizes belong to the tournament and live in tournament_prize. They are
    written on the cursor that writes the tournament, so one commit stores
    both, and read by a query of their own instead of a join, which would
    repeat the tournament row once per prize.
    """

    def __init__(self, connection: Optional[DbUtils] = None):
        self._conn = connection or DbUtils.connect()

    def create(self, tournament: Tournament) -> Tournament:
        """Create a tournament with its prizes

        Args:
            tournament (Tournament): tournament to persist, carrying its
                company and the prizes of its top placements
        Returns:
            Tournament: tournament as stored, with the generated id
        Raises:
            RepositoryException: when the insert fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    CREATE_TOURNAMENT,
                    {**self._editable_fields(tournament), "status": tournament.status.value},
                )
                tournament_id = cur.fetchone()["id"]

                self._insert_prizes(cur, tournament_id=tournament_id, prizes=tournament.prizes)

                cur.execute(GET_TOURNAMENT_BY_ID, {"id": tournament_id})
                row = cur.fetchone()
                prizes = self._read_prizes(cur, tournament_id=tournament_id)
                self._conn.commit()

                return self._build_tournament(row=row, prizes=prizes)
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while creating tournament: {exc}") from exc

    def create_batch(self, tournaments: list[Tournament]) -> list[Tournament]:
        """Create several tournaments with their prizes in one transaction

        Nothing is stored unless every tournament is: one commit at the end,
        and a failure anywhere rolls all of them back. It also ends the lock
        taken by lock_company, if there is one.

        Args:
            tournaments (list[Tournament]): tournaments to persist, in the
                order they are written
        Returns:
            list[Tournament]: tournaments as stored, in the same order
        Raises:
            RepositoryException: when an insert fails
        """
        try:
            stored = []

            with self._conn.cursor() as cur:
                for tournament in tournaments:
                    cur.execute(
                        CREATE_TOURNAMENT,
                        {**self._editable_fields(tournament), "status": tournament.status.value},
                    )
                    tournament_id = cur.fetchone()["id"]

                    self._insert_prizes(
                        cur, tournament_id=tournament_id, prizes=tournament.prizes
                    )

                    cur.execute(GET_TOURNAMENT_BY_ID, {"id": tournament_id})
                    row = cur.fetchone()
                    prizes = self._read_prizes(cur, tournament_id=tournament_id)
                    stored.append(self._build_tournament(row=row, prizes=prizes))

                self._conn.commit()

            return stored
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while creating tournaments: {exc}") from exc

    def lock_company(self, company_id: int) -> None:
        """Lock the row of a store until the transaction ends

        Serializes the free creations of one store, single or batch, so the free
        tournaments they count are the ones the previous creation already stored.
        create and create_batch commit it, release rolls it back.

        Args:
            company_id (int): store id
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(LOCK_COMPANY, {"id": company_id})
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while locking a company: {exc}") from exc

    def count_free_by_company_in_month(self, company_id: int, moment: datetime) -> int:
        """Count the free tournaments of a store created in the month of a moment

        Args:
            company_id (int): store id
            moment (datetime): any moment of the month being counted
        Returns:
            int: free tournaments of the store in that month, cancelled ones left out
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    COUNT_FREE_TOURNAMENTS_BY_COMPANY_IN_MONTH,
                    {"company_id": company_id, "now": moment},
                )
                return int(cur.fetchone()["total"])
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(
                f"Error while counting free tournaments: {exc}"
            ) from exc

    def lock_and_has_submitted_decklist(self, tournament_id: int) -> bool:
        """Lock the tournament row, then say whether any decklist was sent for it

        The lock is the one a send takes (see RegistrationsRepository.lock_for_payment),
        so the answer holds until the transaction ends: update commits it,
        release rolls it back.

        Args:
            tournament_id (int): tournament id
        Returns:
            bool: True when some registration of the tournament sent its list
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(LOCK_TOURNAMENT, {"id": tournament_id})
                cur.execute(HAS_SUBMITTED_DECKLIST, {"id": tournament_id})

                return bool(cur.fetchone()["sent"])
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while locking a tournament: {exc}") from exc

    def release(self) -> None:
        """End the open transaction without writing, freeing the tournament lock

        A no-op once the transaction was committed.
        """
        self._conn.rollback()

    def get_by_id(self, tournament_id: int) -> Optional[Tournament]:
        """Get a tournament with its company and its prizes

        Args:
            tournament_id (int): tournament id
        Returns:
            Optional[Tournament]: tournament, or None when not found
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(GET_TOURNAMENT_BY_ID, {"id": tournament_id})
                row = cur.fetchone()

                if not row:
                    return None

                return self._build_tournament(
                    row=row, prizes=self._read_prizes(cur, tournament_id=tournament_id)
                )
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(
                f"Error while searching tournament by id: {exc}"
            ) from exc

    def list_open(
        self,
        *,
        now: datetime,
        game: Optional[CardGame] = None,
        city: Optional[str] = None,
        latitude: Optional[float] = None,
        longitude: Optional[float] = None,
        radius_km: Optional[float] = None,
        limit: int,
        offset: int,
    ) -> list[Tournament]:
        """List the tournaments still accepting registrations, soonest first

        A position turns the order into nearest first and lets the radius cut
        the result. Without one the query measures nothing, every distance
        comes back NULL and the order falls back to the start date.

        The prizes are left out: the listing feeds cards that do not show
        them, and loading them would cost a second query per page for nothing.

        Args:
            now (datetime): reference time for the registration deadline
            game (Optional[CardGame]): only tournaments of this game
            city (Optional[str]): only tournaments in this city, case insensitive
            latitude (Optional[float]): latitude the player searches from
            longitude (Optional[float]): longitude the player searches from
            radius_km (Optional[float]): how far to look, no limit when None
            limit (int): page size
            offset (int): rows to skip
        Returns:
            list[Tournament]: open tournaments of active companies, carrying
                their distance when there was a position to measure it from,
                and no prizes
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    LIST_OPEN_TOURNAMENTS,
                    {
                        "now": now,
                        "game": game.value if game else None,
                        "city": city,
                        "latitude": latitude,
                        "longitude": longitude,
                        "radius_km": radius_km,
                        "limit": limit,
                        "offset": offset,
                    },
                )
                return [self._build_tournament(row=row) for row in cur.fetchall()]
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(f"Error while listing open tournaments: {exc}") from exc

    def list_by_organizer(
        self,
        organizer_id: int,
        *,
        company_id: Optional[int] = None,
    ) -> list[Tournament]:
        """List the tournaments of every company of an organizer, latest first

        Filtering by status happens in the service, because the status is
        derived from the clock and not from the stored column.

        The prizes of the whole page are read in one trip and handed to the
        tournament they belong to, so the organizer screen never has to ask
        for them tournament by tournament.

        Args:
            organizer_id (int): organizer id
            company_id (Optional[int]): only tournaments of this company
        Returns:
            list[Tournament]: tournaments of the organizer, with their prizes
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    LIST_TOURNAMENTS_BY_ORGANIZER,
                    {
                        "organizer_id": organizer_id,
                        "company_id": company_id,
                    },
                )
                rows = cur.fetchall()
                prizes = self._read_prizes_of(
                    cur, tournament_ids=[row["id"] for row in rows]
                )

                return [
                    self._build_tournament(row=row, prizes=prizes.get(row["id"], []))
                    for row in rows
                ]
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(
                f"Error while listing tournaments by organizer: {exc}"
            ) from exc

    def update(self, tournament: Tournament) -> Tournament:
        """Update the editable fields of a tournament and replace its prizes

        The prize list is written as a whole: the stored rows are deleted and
        the ones the tournament now carries take their place, on the cursor
        that updates the tournament and under the same commit.

        Args:
            tournament (Tournament): tournament with the new values
        Returns:
            Tournament: tournament as stored
        Raises:
            RepositoryException: when the update fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    UPDATE_TOURNAMENT,
                    {**self._editable_fields(tournament), "id": tournament.id},
                )

                cur.execute(DELETE_TOURNAMENT_PRIZES, {"tournament_id": tournament.id})
                self._insert_prizes(cur, tournament_id=tournament.id, prizes=tournament.prizes)

                cur.execute(GET_TOURNAMENT_BY_ID, {"id": tournament.id})
                row = cur.fetchone()
                prizes = self._read_prizes(cur, tournament_id=tournament.id)
                self._conn.commit()

                return self._build_tournament(row=row, prizes=prizes)
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while updating tournament: {exc}") from exc

    def update_status(self, tournament_id: int, status: TournamentStatus) -> Tournament:
        """Move a tournament to another status

        Args:
            tournament_id (int): tournament id
            status (TournamentStatus): new status
        Returns:
            Tournament: tournament as stored
        Raises:
            RepositoryException: when the update fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    UPDATE_TOURNAMENT_STATUS, {"id": tournament_id, "status": status.value}
                )
                cur.execute(GET_TOURNAMENT_BY_ID, {"id": tournament_id})
                row = cur.fetchone()
                prizes = self._read_prizes(cur, tournament_id=tournament_id)
                self._conn.commit()

                return self._build_tournament(row=row, prizes=prizes)
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(
                f"Error while updating tournament status: {exc}"
            ) from exc

    def start(self, tournament_id: int) -> Optional[Tournament]:
        """Put a tournament under way, once and only once

        The status change is conditional, exactly as the close is: the
        statement only moves a tournament that is still `open`, so the second
        of two clicks arriving together writes nothing and this answers None.
        The guard lives in the WHERE and not in a read before the write
        because a read would let both calls see `open` and both proceed.

        The same transaction cancels whoever still owes a decklist and hands
        the entry fee back as store credit, and cancels whoever had not paid
        yet, with nothing to hand back. It runs only behind the guard, so a
        start that wrote nothing refunds nothing, and starting twice pays
        once.

        The row is locked before the guarded update reads its status, the
        same lock a payment takes: a payment in flight finishes first and its
        seat is refunded or cancelled here, or it waits and finds the
        tournament under way.

        Args:
            tournament_id (int): tournament being started
        Returns:
            Optional[Tournament]: tournament as stored, now under way, or None
                when it was not published any more — a draft, a cancelled or
                finished one, or one somebody had already started
        Raises:
            RepositoryException: when the update fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(LOCK_TOURNAMENT, {"id": tournament_id})
                cur.execute(START_TOURNAMENT, {"id": tournament_id})

                if cur.rowcount == 0:
                    # Nothing was written, and the rollback frees the lock for
                    # whoever is waiting behind this call.
                    self._conn.rollback()
                    return None

                cur.execute(CANCEL_UNPAID_REGISTRATIONS, {"id": tournament_id})
                cur.execute(
                    REFUND_MISSING_DECKLISTS,
                    {
                        "id": tournament_id,
                        "reason": StoreCreditReason.DECKLIST_REFUND.value,
                        "created_at": datetime_utils.now(),
                    },
                )
                logger.info(
                    "Tournament %s started: %s decklist refund(s).",
                    tournament_id,
                    cur.rowcount,
                )

                cur.execute(GET_TOURNAMENT_BY_ID, {"id": tournament_id})
                row = cur.fetchone()
                prizes = self._read_prizes(cur, tournament_id=tournament_id)
                self._conn.commit()

                return self._build_tournament(row=row, prizes=prizes)
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while starting tournament: {exc}") from exc

    def finish(
        self,
        *,
        tournament_id: int,
        awards: list[TournamentAward],
        credit_entries: list[StoreCreditEntry],
    ) -> Optional[Tournament]:
        """Close a tournament and pay the points, the coins and the credit

        Everything happens in one transaction: a tournament closed with half
        the points paid, or with the coins credited and the placements
        missing, would be unrecoverable — there is no way to tell a total that
        was already added from one that was not. The store credit joins that
        same transaction for a sharper version of the reason: a cashback row
        written without the close going through would be a second row on the
        next attempt, and the statement of the player would show the same
        tournament paying twice.

        The status change comes first, and it is conditional. It is what makes
        closing idempotent: the statement only moves a tournament that is
        neither finished nor cancelled, so a second call writes nothing, pays
        nothing and credits nothing, and this answers None. It also takes the
        row lock, which serializes two calls arriving together.

        Args:
            tournament_id (int): tournament being closed
            awards (list[TournamentAward]): one priced award per player who
                took part, may be empty for a tournament nobody played
            credit_entries (list[StoreCreditEntry]): store credit movements the close
                hands out, empty when the tournament offers no cashback and
                no prize paid in credit
        Returns:
            Optional[Tournament]: tournament as stored, now finished, or None
                when it was already finished or cancelled
        Raises:
            RepositoryException: when the transaction fails, which includes a
                registration that stopped being placeable mid-flight
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(FINISH_TOURNAMENT, {"id": tournament_id})

                if cur.rowcount == 0:
                    # Nothing was written, and the rollback frees the lock for
                    # whoever is waiting behind this call.
                    self._conn.rollback()
                    return None

                self._pay_awards(cur, tournament_id=tournament_id, awards=awards)
                self._pay_store_credit(cur, credit_entries=credit_entries)

                cur.execute(GET_TOURNAMENT_BY_ID, {"id": tournament_id})
                row = cur.fetchone()
                prizes = self._read_prizes(cur, tournament_id=tournament_id)
                self._conn.commit()

                return self._build_tournament(row=row, prizes=prizes)
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while finishing tournament: {exc}") from exc

    @staticmethod
    def _pay_awards(cur, *, tournament_id: int, awards: list[TournamentAward]) -> None:
        """Write the awards and add the totals, on the cursor closing the tournament.

        The registration statement is guarded by the tournament and by the
        status of the registration, so a row that moved since the service
        priced it is not written. That has to abort the whole thing rather
        than pass quietly: crediting a player whose registration no longer
        exists is worse than answering an error to a request that raced.

        Args:
            cur: cursor already closing the tournament
            tournament_id (int): tournament the awards belong to
            awards (list[TournamentAward]): one priced award per player who
                took part
        Raises:
            RepositoryException: an award matched no active registration of
                this tournament
        """
        for award in awards:
            cur.execute(
                SET_REGISTRATION_AWARD,
                {
                    "id": award.registration_id,
                    "tournament_id": tournament_id,
                    "placement": award.placement,
                    "points": award.points,
                    "coins": award.coins,
                },
            )

            if cur.rowcount == 0:
                raise RepositoryException(
                    f"Registration {award.registration_id} is no longer an active "
                    f"registration of tournament {tournament_id}."
                )

            # A turnout below the floor of its category pays nothing to
            # anybody, and most of the field never places: an award worth
            # zero has no total to move, so it does not take the row lock on
            # the player either.
            if award.pays_nothing():
                continue

            # Vencer o torneio conta como vitória; as demais colocações só
            # pontuam. Derrota não entra: ninguém "perde" por ficar em 3º.
            cur.execute(
                ADD_PLAYER_RESULT,
                {
                    "id": award.player_id,
                    "points": award.points,
                    "wins": 1 if award.grants_win() else 0,
                    "coins": award.coins,
                },
            )

    @staticmethod
    def _pay_store_credit(cur, *, credit_entries: list[StoreCreditEntry]) -> None:
        """Write the store credit movements, on the cursor closing the tournament.

        Movements and never a balance, which is the whole design of the
        feature: there is no total to add to, so there is no row to lock and
        nothing to reconcile later. The insert is the unguarded one — these
        amounts are grants, so the rule about never going below zero has
        nothing to refuse, and a close that quietly skipped a cashback row
        would leave the store owing a player with no trace of the omission.

        An empty list writes nothing at all, which is the common case: it is
        what keeps a tournament with no cashback and no credit prize from
        touching this table on close.

        Args:
            cur: cursor already closing the tournament
            credit_entries (list[StoreCreditEntry]): movements the close hands out
        """
        for entry in credit_entries:
            cur.execute(CREATE_STORE_CREDIT_ENTRY, entry_params(entry))

    @staticmethod
    def _insert_prizes(
        cur, *, tournament_id: int, prizes: list[TournamentPrize]
    ) -> None:
        """Write the prize rows of a tournament on an open cursor.

        Args:
            cur: cursor already writing the tournament
            tournament_id (int): tournament the prizes belong to
            prizes (list[TournamentPrize]): prizes to store, may be empty
        """
        for prize in prizes:
            cur.execute(
                CREATE_TOURNAMENT_PRIZE,
                {
                    "tournament_id": tournament_id,
                    "placement": prize.placement,
                    "kind": prize.kind.value,
                    "amount_cents": prize.amount_cents,
                    "description": prize.description,
                },
            )

    @staticmethod
    def _read_prizes(cur, *, tournament_id: int) -> list[TournamentPrize]:
        """Read the prizes of one tournament, ordered by placement.

        Args:
            cur: open cursor
            tournament_id (int): tournament id
        Returns:
            list[TournamentPrize]: prizes of the tournament, may be empty
        """
        cur.execute(LIST_PRIZES_BY_TOURNAMENT, {"tournament_id": tournament_id})

        return [TournamentPrize.model_validate(row) for row in cur.fetchall()]

    @staticmethod
    def _read_prizes_of(
        cur, *, tournament_ids: list[int]
    ) -> dict[int, list[TournamentPrize]]:
        """Read the prizes of several tournaments in one trip, grouped by tournament.

        Args:
            cur: open cursor
            tournament_ids (list[int]): tournaments to read the prizes of
        Returns:
            dict[int, list[TournamentPrize]]: prizes by tournament id, each
                list ordered by placement
        """
        # An empty list has no array type for Postgres to infer, and there is
        # nothing to ask about anyway.
        if not tournament_ids:
            return {}

        cur.execute(LIST_PRIZES_BY_TOURNAMENTS, {"tournament_ids": tournament_ids})

        grouped: dict[int, list[TournamentPrize]] = defaultdict(list)

        for row in cur.fetchall():
            grouped[row["tournament_id"]].append(TournamentPrize.model_validate(row))

        return grouped

    @staticmethod
    def _editable_fields(tournament: Tournament) -> dict:
        """Columns written on both create and update.

        The prizes are not here: they are rows of another table, written by
        _insert_prizes.

        Args:
            tournament (Tournament): tournament being persisted
        Returns:
            dict: query parameters
        """
        return {
            "company_id": tournament.company.id,
            "name": tournament.name,
            "description": tournament.description,
            "game": tournament.game.value,
            "category": tournament.category.value,
            "structure": tournament.structure.value,
            "card_format": tournament.card_format.value,
            "rounds": tournament.rounds,
            "top_cut": tournament.top_cut,
            "max_players": tournament.max_players,
            "entry_fee": tournament.entry_fee,
            "cashback": tournament.cashback,
            "requires_decklist": tournament.requires_decklist,
            "allows_waitlist": tournament.allows_waitlist,
            "starts_at": tournament.starts_at,
            "ends_at": tournament.ends_at,
            "registration_closes_at": tournament.registration_closes_at,
        }

    @staticmethod
    def _build_tournament(
        row: dict, prizes: Optional[list[TournamentPrize]] = None
    ) -> Tournament:
        """Build the tournament from a row joined with its company and address.

        Args:
            row (dict): tournament row
            prizes (Optional[list[TournamentPrize]]): prizes read apart, left
                out by the reads that do not load them
        Returns:
            Tournament: tournament object
        """
        address = Address.model_validate(
            {
                "id": row["address_id"],
                "street": row["street"],
                "city": row["city"],
                "state": row["state"],
                "zip_code": row["zip_code"],
            }
        )

        company = Company.model_validate(
            {
                "id": row["company_id"],
                "organizer_id": row["company_organizer_id"],
                "name": row["company_name"],
                "email": row["company_email"],
                "cnpj": row["company_cnpj"],
                "phone": row["company_phone"],
                "is_headquarters": row["company_is_headquarters"],
                "active": row["company_active"],
                "address": address,
            }
        )

        return Tournament.model_validate(
            {**row, "company": company, "prizes": prizes or []}
        )
