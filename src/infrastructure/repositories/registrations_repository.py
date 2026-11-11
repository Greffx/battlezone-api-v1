"""
@module: registration repositories
"""

import logging
from datetime import datetime
from typing import Optional, Sequence

from psycopg2.extras import Json

from application.domain.enums.refund_status import RefundStatus
from application.domain.enums.registration_status import RegistrationStatus
from application.domain.models.decklist import Decklist, DecklistSummary
from application.domain.models.player import Player
from application.domain.models.player_registration import (
    PlayedResult,
    PlayerRegistration,
    TournamentSummary,
)
from application.domain.models.payment_check import PaymentCheck, PaymentCheckList
from application.domain.models.registered_tournament import TournamentStanding
from application.domain.models.registration import PAYMENT_GRACE, Registration
from infrastructure.db.queries.decklist_queries import (
    DELETE_DECKLIST_BY_REGISTRATION,
    GET_DECKLIST_BY_REGISTRATION,
    SAVE_DECKLIST,
)
from infrastructure.db.queries.registration_queries import (
    CHECK_IN_REGISTRATIONS,
    CONFIRM_REGISTRATION_PAYMENT,
    COUNT_OCCUPIED_SEATS,
    COUNT_OVERDUE_AMONG,
    COUNT_OVERDUE_CHECKOUTS,
    COUNT_SEATS_TAKEN_BY_OTHERS,
    COUNT_WAITLISTED_REGISTRATIONS,
    CREATE_REGISTRATION,
    EXPIRE_ABANDONED_CHECKOUTS,
    EXPIRE_OFFERS,
    LIST_CANCELLED_PAYMENT_CHECKS,
    LIST_DUPLICATE_PAYMENT_CHECKS,
    LIST_FAILED_REFUND_CHECKS,
    LIST_GIVEN_BACK_PAYMENT_CHECKS,
    LIST_SEAT_PAYMENT_CHECKS,
    GET_REGISTRATION_BY_ID,
    GET_REGISTRATION_BY_PAYMENT_REFERENCE,
    GET_REGISTRATION_BY_PLAYER_AND_TOURNAMENT,
    HAS_DECKLIST_CREDIT,
    LIST_PLAYED_REGISTRATIONS_BY_PLAYER,
    LIST_PLAYED_RESULTS_BY_PLAYER,
    LIST_REFUNDABLE_REGISTRATIONS_BY_TOURNAMENT,
    LIST_REGISTRATIONS_BY_IDS,
    LIST_REGISTRATIONS_BY_PLAYER,
    LIST_REGISTRATIONS_BY_TOURNAMENT,
    LIST_STANDINGS_BY_TOURNAMENT,
    LIST_OVERDUE_CHECKOUTS,
    LIST_TOURNAMENTS_WITH_WAITLIST,
    LOCK_REGISTRATION,
    OFFER_SEATS_TO_WAITLIST,
    REACTIVATE_REGISTRATION,
    RELEASE_WAITLIST_LOCK,
    SET_REGISTRATION_PAYMENT_REFERENCE,
    SET_REGISTRATION_PAYMENT_STATE,
    SET_REGISTRATION_REFUND,
    SET_WAITLIST_EMAIL_ID,
    TRY_WAITLIST_LOCK,
    UPDATE_REGISTRATION_STATUS,
)
from infrastructure.db.queries.tournament_queries import LOCK_TOURNAMENT
from utils.exceptions.common_exceptions import RepositoryException
from utils.sql_db_utils import DbUtils

logger = logging.getLogger(__name__)

_PAYMENT_CHECK_QUERIES = {
    PaymentCheckList.CANCELLED: LIST_CANCELLED_PAYMENT_CHECKS,
    PaymentCheckList.FAILED_REFUND: LIST_FAILED_REFUND_CHECKS,
    PaymentCheckList.SEAT: LIST_SEAT_PAYMENT_CHECKS,
    PaymentCheckList.DUPLICATE: LIST_DUPLICATE_PAYMENT_CHECKS,
    PaymentCheckList.GIVEN_BACK: LIST_GIVEN_BACK_PAYMENT_CHECKS,
}

# The key of the advisory lock of the waitlist job: 64 for the task, 1 for the job.
WAITLIST_LOCK_KEY = 640001


class RegistrationsRepository:
    """Registrations repository class"""

    def __init__(self, connection: Optional[DbUtils] = None):
        self._conn = connection or DbUtils.connect()

    def create(self, registration: Registration) -> Registration:
        """Create a registration

        Args:
            registration (Registration): registration to persist, carrying its player
        Returns:
            Registration: registration as stored, with the generated id
        Raises:
            RepositoryException: when the insert fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    CREATE_REGISTRATION,
                    {
                        "player_id": registration.player.id,
                        "tournament_id": registration.tournament_id,
                        "status": registration.status.value,
                        "registered_at": registration.registered_at,
                        "held_until": registration.held_until,
                        "waitlist_rules_accepted_at": registration.waitlist_rules_accepted_at,
                    },
                )
                registration_id = cur.fetchone()["id"]

                cur.execute(GET_REGISTRATION_BY_ID, {"id": registration_id})
                row = cur.fetchone()
                self._conn.commit()

                return self._build_registration(row=row)
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while creating registration: {exc}") from exc

    def get_by_id(self, registration_id: int) -> Optional[Registration]:
        """Get a registration with its player

        Args:
            registration_id (int): registration id
        Returns:
            Optional[Registration]: registration, or None when not found
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(GET_REGISTRATION_BY_ID, {"id": registration_id})
                row = cur.fetchone()

                return self._build_registration(row=row) if row else None
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(
                f"Error while searching registration by id: {exc}"
            ) from exc

    def get_by_player_and_tournament(
        self, player_id: int, tournament_id: int
    ) -> Optional[Registration]:
        """Get the registration of a player in a tournament, in any status

        There is at most one, since (player_id, tournament_id) is unique, and a
        cancelled one is still the row a new registration has to reuse.

        Args:
            player_id (int): player id
            tournament_id (int): tournament id
        Returns:
            Optional[Registration]: registration, or None when the player never signed up
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    GET_REGISTRATION_BY_PLAYER_AND_TOURNAMENT,
                    {"player_id": player_id, "tournament_id": tournament_id},
                )
                row = cur.fetchone()

                return self._build_registration(row=row) if row else None
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(
                f"Error while searching registration by player: {exc}"
            ) from exc

    def list_by_tournament(
        self,
        tournament_id: int,
        *,
        status: Optional[RegistrationStatus] = None,
    ) -> list[Registration]:
        """List the registrations of a tournament, oldest first

        Each player arrives with the place they hold in the public ranking,
        joined in by the same statement: the organizer screen prints it beside
        every name, and asking for it one player at a time would turn a
        tournament of 32 into 32 extra queries. A player who has never scored
        is still listed, with no position.

        Args:
            tournament_id (int): tournament id
            status (Optional[RegistrationStatus]): only registrations in this status
        Returns:
            list[Registration]: registrations with their players
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    LIST_REGISTRATIONS_BY_TOURNAMENT,
                    {
                        "tournament_id": tournament_id,
                        "status": status.value if status else None,
                        # The two filters of the ranking, sent as None: the
                        # position next to a name here is the overall one, the
                        # same number the unfiltered public table shows.
                        "game": None,
                        "state": None,
                    },
                )
                return [self._build_registration(row=row) for row in cur.fetchall()]
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(
                f"Error while listing registrations by tournament: {exc}"
            ) from exc

    def list_by_ids(
        self, *, tournament_id: int, registration_ids: list[int]
    ) -> list[Registration]:
        """Read the named registrations of one tournament, oldest sign-up first

        What a batch check-in validates before it writes. The tournament
        narrows the read, so ids belonging to somebody else's tournament come
        back missing rather than readable, and the service answers 404 for
        them. A missing id is simply absent from the result.

        Args:
            tournament_id (int): tournament the registrations must belong to
            registration_ids (list[int]): registrations to read
        Returns:
            list[Registration]: registrations found, with their players
        Raises:
            RepositoryException: when the query fails
        """
        # An empty list has no array type for Postgres to infer, and there is
        # nothing to read anyway.
        if not registration_ids:
            return []

        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    LIST_REGISTRATIONS_BY_IDS,
                    {"tournament_id": tournament_id, "ids": registration_ids},
                )

                return [self._build_registration(row=row) for row in cur.fetchall()]
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(
                f"Error while listing registrations by id: {exc}"
            ) from exc

    def check_in_many(
        self, *, tournament_id: int, registration_ids: list[int]
    ) -> list[Registration]:
        """Check a whole selection of confirmed players in, all or nothing

        One statement for the selection and one commit, so the organizer
        ticking twelve names never ends up with seven of them checked in and
        no way to tell which. The statement only moves rows that are still
        `confirmed`; a row that changed since the service read it is skipped,
        the row count falls short, and the whole transaction is given up on
        rather than reporting a check-in that did not happen.

        Args:
            tournament_id (int): tournament the registrations belong to
            registration_ids (list[int]): confirmed registrations to check in
        Returns:
            list[Registration]: registrations as stored, oldest sign-up first
        Raises:
            RepositoryException: when the update fails, which includes a
                registration that stopped being confirmed mid-flight
        """
        if not registration_ids:
            return []

        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    CHECK_IN_REGISTRATIONS,
                    {"tournament_id": tournament_id, "ids": registration_ids},
                )

                if cur.rowcount != len(registration_ids):
                    self._conn.rollback()
                    raise RepositoryException(
                        f"Only {cur.rowcount} of {len(registration_ids)} "
                        "registrations were still confirmed."
                    )

                cur.execute(
                    LIST_REGISTRATIONS_BY_IDS,
                    {"tournament_id": tournament_id, "ids": registration_ids},
                )
                rows = cur.fetchall()
                self._conn.commit()

                return [self._build_registration(row=row) for row in rows]
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while checking players in: {exc}") from exc

    def list_by_player(self, player_id: int) -> list[PlayerRegistration]:
        """List every registration of a player, latest first

        Args:
            player_id (int): player id
        Returns:
            list[PlayerRegistration]: registrations with a summary of the
                tournament each one is for
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(LIST_REGISTRATIONS_BY_PLAYER, {"player_id": player_id})

                return [self._build_player_registration(row=row) for row in cur.fetchall()]
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(
                f"Error while listing registrations by player: {exc}"
            ) from exc

    def list_standings(self, tournament_id: int) -> list[TournamentStanding]:
        """List the placed players of a tournament, first place first

        Args:
            tournament_id (int): tournament id
        Returns:
            list[TournamentStanding]: one line per registration with a placement,
                empty when nobody was placed
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(LIST_STANDINGS_BY_TOURNAMENT, {"tournament_id": tournament_id})

                return [TournamentStanding.model_validate(row) for row in cur.fetchall()]
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(
                f"Error while listing the standings of a tournament: {exc}"
            ) from exc

    def list_played_by_player(self, player_id: int, limit: int) -> list[PlayerRegistration]:
        """List the finished tournaments a player really played, latest first

        The public half of `list_by_player`: same table, same build, narrowed
        to what a visitor may read. A cancelled registration is left out
        because the player did not play it, and a tournament that has not been
        closed is left out because it is not a result yet.

        Args:
            player_id (int): player id
            limit (int): how many tournaments to read at most
        Returns:
            list[PlayerRegistration]: registrations with a summary of the
                tournament each one is for, empty when the player never played
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    LIST_PLAYED_REGISTRATIONS_BY_PLAYER,
                    {"player_id": player_id, "limit": limit},
                )

                return [self._build_player_registration(row=row) for row in cur.fetchall()]
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(
                f"Error while listing the tournaments a player played: {exc}"
            ) from exc

    def list_played_results_by_player(self, player_id: int) -> list[PlayedResult]:
        """List what every tournament a player played was worth, oldest first

        The same registrations as `list_played_by_player`, through the same
        filter, with three columns instead of a tournament summary and with no
        cap: these feed the counters in the profile header and the points
        curve, and both have to describe the whole career. A running total
        built from the capped list would start in the middle of it.

        Args:
            player_id (int): player id
        Returns:
            list[PlayedResult]: date, placement and points of each tournament
                played, oldest first, empty when the player never played
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(LIST_PLAYED_RESULTS_BY_PLAYER, {"player_id": player_id})

                return [PlayedResult.model_validate(row) for row in cur.fetchall()]
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(
                f"Error while listing the results of a player: {exc}"
            ) from exc

    def count_occupied_seats(self, tournament_id: int, now: datetime) -> int:
        """Count the seats of a tournament that are taken right now

        Args:
            tournament_id (int): tournament id
            now (datetime): reference time, which decides whether a hold still counts
        Returns:
            int: seats taken by confirmed and checked in registrations, by
                holds and payments inside their deadline, and by decklists
                that are not due yet
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    COUNT_OCCUPIED_SEATS, {"tournament_id": tournament_id, "now": now}
                )

                return cur.fetchone()["total"]
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(f"Error while counting seats: {exc}") from exc

    def count_overdue_checkouts(self, tournament_id: int, now: datetime) -> int:
        """Count the checkouts of a tournament past their deadline that nobody resolved yet

        Args:
            tournament_id (int): tournament id
            now (datetime): reference time
        Returns:
            int: held or awaiting payment, with a payment reference, past `held_until`
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    COUNT_OVERDUE_CHECKOUTS, {"tournament_id": tournament_id, "now": now}
                )

                return cur.fetchone()["total"]
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(
                f"Error while counting the overdue checkouts: {exc}"
            ) from exc

    def count_seats_taken_by_others(
        self, tournament_id: int, registration_id: int, now: datetime
    ) -> int:
        """Count the seats every registration but one takes, overdue checkouts included

        Args:
            tournament_id (int): tournament id
            registration_id (int): the registration left out of the count
            now (datetime): reference time
        Returns:
            int: seats the others take
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    COUNT_SEATS_TAKEN_BY_OTHERS,
                    {
                        "tournament_id": tournament_id,
                        "registration_id": registration_id,
                        "now": now,
                    },
                )

                return cur.fetchone()["total"]
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(
                f"Error while counting the seats of the others: {exc}"
            ) from exc

    def count_waitlisted(self, tournament_id: int) -> int:
        """Count how many players are waiting in the queue of a tournament

        Args:
            tournament_id (int): tournament id
        Returns:
            int: waitlisted registrations
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(COUNT_WAITLISTED_REGISTRATIONS, {"tournament_id": tournament_id})

                return cur.fetchone()["total"]
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(f"Error while counting the waitlist: {exc}") from exc

    def update_status(
        self,
        registration_id: int,
        status: RegistrationStatus,
        *,
        held_until: Optional[datetime] = None,
    ) -> Registration:
        """Move a registration to another status

        Args:
            registration_id (int): registration id
            status (RegistrationStatus): new status
            held_until (Optional[datetime]): deadline of the hold, cleared when omitted
        Returns:
            Registration: registration as stored
        Raises:
            RepositoryException: when the update fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    UPDATE_REGISTRATION_STATUS,
                    {
                        "id": registration_id,
                        "status": status.value,
                        "held_until": held_until,
                    },
                )
                cur.execute(GET_REGISTRATION_BY_ID, {"id": registration_id})
                row = cur.fetchone()
                self._conn.commit()

                return self._build_registration(row=row)
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(
                f"Error while updating registration status: {exc}"
            ) from exc

    def reactivate(
        self,
        registration_id: int,
        status: RegistrationStatus,
        registered_at: datetime,
        *,
        held_until: Optional[datetime] = None,
        waitlist_rules_accepted_at: Optional[datetime] = None,
    ) -> Registration:
        """Bring a cancelled registration, or a payment that ran out of time, back to life

        Its decklist, if it had one, is deleted in the same transaction, cards
        and send: the player starts the list over, or takes a saved decklist.

        Args:
            registration_id (int): registration id
            status (RegistrationStatus): status the player signs up into
            registered_at (datetime): moment of the new registration
            held_until (Optional[datetime]): payment deadline, None when the
                player signs up into anything but awaiting payment
            waitlist_rules_accepted_at (Optional[datetime]): when the player accepted
                the rules of the waitlist, None when the sign-up skips the queue
        Returns:
            Registration: registration as stored
        Raises:
            RepositoryException: when the update fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    REACTIVATE_REGISTRATION,
                    {
                        "id": registration_id,
                        "status": status.value,
                        "registered_at": registered_at,
                        "held_until": held_until,
                        "waitlist_rules_accepted_at": waitlist_rules_accepted_at,
                    },
                )
                # Same transaction: the registration owes its list again, from scratch.
                cur.execute(DELETE_DECKLIST_BY_REGISTRATION, {"registration_id": registration_id})
                cur.execute(GET_REGISTRATION_BY_ID, {"id": registration_id})
                row = cur.fetchone()
                self._conn.commit()

                return self._build_registration(row=row)
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while reactivating registration: {exc}") from exc

    def lock_for_payment(
        self, *, registration_id: int, tournament_id: int
    ) -> Optional[Registration]:
        """Lock the tournament, then the registration, and read the registration

        The transaction is left open on purpose: the locks have to last until
        the payment is written, so the caller ends it with the write —
        update_status commits — or with release.

        The tournament comes first, in the order the start of a tournament
        and an offer take it, so the paths never wait on each other crosswise.

        Args:
            registration_id (int): registration being paid
            tournament_id (int): tournament the registration belongs to
        Returns:
            Optional[Registration]: registration as it stands under the lock,
                None when it does not exist
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(LOCK_TOURNAMENT, {"id": tournament_id})
                cur.execute(LOCK_REGISTRATION, {"id": registration_id})
                row = cur.fetchone()

                return self._build_registration(row=row) if row else None
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(
                f"Error while locking a registration for payment: {exc}"
            ) from exc

    def get_by_payment_reference(self, payment_reference: Optional[str]) -> Optional[Registration]:
        """Get the registration a checkout reference belongs to

        Args:
            payment_reference (Optional[str]): external_reference of the payment
        Returns:
            Optional[Registration]: registration, or None when no row holds it
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    GET_REGISTRATION_BY_PAYMENT_REFERENCE,
                    {"payment_reference": payment_reference},
                )
                row = cur.fetchone()

                return self._build_registration(row=row) if row else None
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(
                f"Error while searching registration by payment reference: {exc}"
            ) from exc

    def list_refundable(self, tournament_id: int) -> list[Registration]:
        """List the registrations of a tournament paid and not refunded yet

        Args:
            tournament_id (int): tournament id
        Returns:
            list[Registration]: registrations with a payment and no refund status
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    LIST_REFUNDABLE_REGISTRATIONS_BY_TOURNAMENT,
                    {"tournament_id": tournament_id},
                )

                return [self._build_registration(row=row) for row in cur.fetchall()]
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(
                f"Error while listing refundable registrations: {exc}"
            ) from exc

    def set_payment_reference(
        self, *, registration_id: int, payment_reference: str
    ) -> Registration:
        """Store the reference of a new checkout

        Commits, which also ends the transaction a lock_for_payment opened.

        Args:
            registration_id (int): registration id
            payment_reference (str): reference sent as external_reference
        Returns:
            Registration: registration as stored
        Raises:
            RepositoryException: when the update fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    SET_REGISTRATION_PAYMENT_REFERENCE,
                    {"id": registration_id, "payment_reference": payment_reference},
                )
                cur.execute(GET_REGISTRATION_BY_ID, {"id": registration_id})
                row = cur.fetchone()
                self._conn.commit()

                return self._build_registration(row=row)
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(
                f"Error while storing the payment reference: {exc}"
            ) from exc

    def mark_paid(
        self, *, registration_id: int, status: RegistrationStatus, payment_id: str
    ) -> Registration:
        """Move a registration to its paid status and store the payment, together

        Commits, which also ends the transaction a lock_for_payment opened.

        Args:
            registration_id (int): registration id
            status (RegistrationStatus): status after the payment
            payment_id (str): id of the approved payment
        Returns:
            Registration: registration as stored
        Raises:
            RepositoryException: when the update fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    CONFIRM_REGISTRATION_PAYMENT,
                    {"id": registration_id, "status": status.value, "payment_id": payment_id},
                )
                cur.execute(GET_REGISTRATION_BY_ID, {"id": registration_id})
                row = cur.fetchone()
                self._conn.commit()

                return self._build_registration(row=row)
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while storing the payment: {exc}") from exc

    def set_refund(
        self,
        *,
        registration_id: int,
        payment_id: str,
        refund_status: RefundStatus,
        refund_reason: Optional[str] = None,
    ) -> bool:
        """Store how the refund of a payment went, and why it was made

        Left alone when the row already holds another payment, and when it is already
        refunded: a repeated notification neither turns a refund into a failure nor
        counts twice.

        Args:
            registration_id (int): registration id
            payment_id (str): payment that was refunded
            refund_status (RefundStatus): refunded, or failed
            refund_reason (Optional[str]): why the back refunded it (RefundReason)
        Returns:
            bool: True when the row was changed
        Raises:
            RepositoryException: when the update fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    SET_REGISTRATION_REFUND,
                    {
                        "id": registration_id,
                        "payment_id": payment_id,
                        "refund_status": refund_status.value,
                        "refund_reason": refund_reason,
                    },
                )
                changed = cur.rowcount > 0
                self._conn.commit()

                return changed
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while storing the refund: {exc}") from exc

    def set_payment_state(
        self,
        *,
        registration_id: int,
        status: str,
        payment_id: str,
        created_at: Optional[datetime],
        expires_at: Optional[datetime],
    ) -> None:
        """Store the last state of a payment of a registration, as the webhook reported it

        Commits. A payment older than the one already stored changes nothing.

        Args:
            registration_id (int): registration id
            status (str): status of the payment at the gateway
            payment_id (str): payment id
            created_at (Optional[datetime]): when the gateway says it was created
            expires_at (Optional[datetime]): when a Pix expires, None for a card
        Raises:
            RepositoryException: when the update fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    SET_REGISTRATION_PAYMENT_STATE,
                    {
                        "id": registration_id,
                        "status": status,
                        "payment_id": payment_id,
                        "created_at": created_at,
                        "expires_at": expires_at,
                    },
                )
                self._conn.commit()
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while storing the payment state: {exc}") from exc

    def release(self) -> None:
        """End the open transaction without writing, freeing any lock it holds

        A no-op once the transaction was committed.
        """
        self._conn.rollback()

    def get_decklist(self, registration_id: int) -> Optional[Decklist]:
        """Get the decklist of a registration, draft or sent

        Nothing is committed, so the read can sit inside the transaction a
        lock_for_payment left open.

        Args:
            registration_id (int): registration id
        Returns:
            Optional[Decklist]: decklist, or None when the player never saved one
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(GET_DECKLIST_BY_REGISTRATION, {"registration_id": registration_id})
                row = cur.fetchone()

                return Decklist.model_validate(row) if row else None
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(f"Error while searching decklist: {exc}") from exc

    def save_decklist(
        self, decklist: Decklist, *, status: Optional[RegistrationStatus] = None
    ) -> Decklist:
        """Write the decklist of a registration and, when given, its new status

        Both writes share one commit, which also ends the transaction a
        lock_for_payment opened: a list sent and the registration it confirms
        land together or not at all.

        Args:
            decklist (Decklist): list to store; a null `submitted_at` or
                `client_saved_at` keeps the one already stored
            status (Optional[RegistrationStatus]): new status of the
                registration, untouched when omitted
        Returns:
            Decklist: decklist as stored
        Raises:
            RepositoryException: when a write fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    SAVE_DECKLIST,
                    {
                        "registration_id": decklist.registration_id,
                        "cards": Json(
                            [card.model_dump(by_alias=True, mode="json") for card in decklist.cards]
                        ),
                        "submitted_at": decklist.submitted_at,
                        "updated_at": decklist.updated_at,
                        "client_saved_at": decklist.client_saved_at,
                    },
                )

                if status:
                    cur.execute(
                        UPDATE_REGISTRATION_STATUS,
                        {
                            "id": decklist.registration_id,
                            "status": status.value,
                            "held_until": None,
                        },
                    )

                cur.execute(
                    GET_DECKLIST_BY_REGISTRATION, {"registration_id": decklist.registration_id}
                )
                row = cur.fetchone()
                self._conn.commit()

                return Decklist.model_validate(row)
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while saving decklist: {exc}") from exc

    def lock_tournament(self, tournament_id: int) -> None:
        """Lock the row of a tournament, which serializes everything that hands out its seats

        The transaction is left open on purpose, so the count of the free seats
        and the offers that follow it happen under the lock: the caller ends it
        with `commit` or `release`.

        Args:
            tournament_id (int): tournament id
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(LOCK_TOURNAMENT, {"id": tournament_id})
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while locking a tournament: {exc}") from exc

    def expire_offers(
        self, tournament_id: int, now: datetime, keep_ids: Sequence[int] = ()
    ) -> list[Registration]:
        """Cancel the offers of a seat whose time ran out

        An offer with a checkout open waits `PAYMENT_GRACE` more. The cancellation keeps
        `held_until`: it is how a late payment tells it was the deadline that cost the seat.

        Writes inside the transaction `lock_tournament` opened, without ending it.

        Args:
            tournament_id (int): tournament id
            now (datetime): reference time, which decides whether an offer ran out
            keep_ids (Sequence[int]): offers a live payment is holding, left alone
        Returns:
            list[Registration]: the registrations that lost their turn, oldest first
        Raises:
            RepositoryException: when the update fails
        """
        return self._write_and_read(
            EXPIRE_OFFERS,
            {
                "tournament_id": tournament_id,
                "now": now,
                "keep": list(keep_ids),
                "grace": PAYMENT_GRACE,
            },
            tournament_id,
            "expiring the offers",
        )

    def expire_abandoned_checkouts(
        self, tournament_id: int, now: datetime, keep_ids: Sequence[int] = ()
    ) -> int:
        """Cancel the payments due that were never paid

        One with a checkout open waits `PAYMENT_GRACE` more, and the cancellation keeps
        `held_until`, as in `expire_offers`.

        Writes inside the transaction `lock_tournament` opened, without ending it.

        Args:
            tournament_id (int): tournament id
            now (datetime): reference time, which decides whether the deadline passed
            keep_ids (Sequence[int]): checkouts a live payment is holding, left alone
        Returns:
            int: how many registrations were cancelled
        Raises:
            RepositoryException: when the update fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    EXPIRE_ABANDONED_CHECKOUTS,
                    {
                        "tournament_id": tournament_id,
                        "now": now,
                        "keep": list(keep_ids),
                        "grace": PAYMENT_GRACE,
                    },
                )

                return cur.rowcount
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(
                f"Error while expiring the abandoned checkouts: {exc}"
            ) from exc

    def offer_seats(
        self, tournament_id: int, *, seats: int, now: datetime, held_until: datetime
    ) -> list[Registration]:
        """Offer free seats to the first of the waitlist, one each

        Writes inside the transaction `lock_tournament` opened, without ending it.

        Args:
            tournament_id (int): tournament id
            seats (int): free seats to offer
            now (datetime): moment of the offer
            held_until (datetime): deadline of the offer
        Returns:
            list[Registration]: the registrations that received an offer, first in line first
        Raises:
            RepositoryException: when the update fails
        """
        return self._write_and_read(
            OFFER_SEATS_TO_WAITLIST,
            {"tournament_id": tournament_id, "seats": seats, "now": now, "held_until": held_until},
            tournament_id,
            "offering the seats",
        )

    def _write_and_read(
        self, statement: str, params: dict, tournament_id: int, action: str
    ) -> list[Registration]:
        """Run an UPDATE ... RETURNING id and read back the rows it changed.

        Args:
            statement (str): statement that returns the ids it changed
            params (dict): its parameters
            tournament_id (int): tournament the rows belong to
            action (str): what is being done, for the error
        Returns:
            list[Registration]: the changed registrations with their players
        Raises:
            RepositoryException: when a statement fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(statement, params)
                ids = [row["id"] for row in cur.fetchall()]

                if not ids:
                    return []

                cur.execute(
                    LIST_REGISTRATIONS_BY_IDS, {"tournament_id": tournament_id, "ids": ids}
                )

                return [self._build_registration(row=row) for row in cur.fetchall()]
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while {action}: {exc}") from exc

    def list_overdue_checkouts(self, tournament_id: int, now: datetime) -> list[Registration]:
        """List the offers and payments due whose deadline passed with a checkout open

        Args:
            tournament_id (int): tournament id
            now (datetime): reference time
        Returns:
            list[Registration]: held or awaiting payment, with a payment reference
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    LIST_OVERDUE_CHECKOUTS, {"tournament_id": tournament_id, "now": now}
                )

                return [self._build_registration(row=row) for row in cur.fetchall()]
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(f"Error while listing the overdue checkouts: {exc}") from exc

    def count_overdue_among(self, ids: Sequence[int], now: datetime) -> int:
        """Count how many of these registrations are still waiting past their deadline

        Reads inside the open transaction, so it agrees with the count of the seats.

        Args:
            ids (Sequence[int]): registrations a live payment is holding
            now (datetime): reference time
        Returns:
            int: those still held or awaiting payment
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(COUNT_OVERDUE_AMONG, {"ids": list(ids), "now": now})

                return cur.fetchone()["total"]
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(f"Error while counting the held seats: {exc}") from exc

    def commit(self) -> None:
        """End the open transaction writing what it did, which frees its locks

        Raises:
            RepositoryException: when the commit fails
        """
        try:
            self._conn.commit()
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while committing: {exc}") from exc

    def list_payment_checks(
        self, *, which: PaymentCheckList, since: datetime, limit: int
    ) -> tuple[list[PaymentCheck], set[int]]:
        """List the paid registrations of one list the daily reconciliation has to look at

        Reads only, and ends the transaction: nothing here holds a lock. The ids the limit
        left out come back too, so a registration cut from two lists is counted once.

        Args:
            which (PaymentCheckList): the list
            since (datetime): only registrations made from this moment on
            limit (int): how many at most, the newest first
        Returns:
            tuple[list[PaymentCheck], set[int]]: the registrations to check, and the ids of the
                ones the limit left out
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(_PAYMENT_CHECK_QUERIES[which], {"since": since})
                rows = cur.fetchall()

            self._conn.commit()

            return (
                [PaymentCheck.model_validate(row) for row in rows[:limit]],
                {row["registration_id"] for row in rows[limit:]},
            )
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while listing the payments to check: {exc}") from exc

    def has_decklist_credit(self, *, tournament_id: int, player_id: int) -> bool:
        """Whether the start refunded the seat of this player in this tournament as store credit

        Reads only, and ends the transaction.

        Args:
            tournament_id (int): tournament
            player_id (int): player
        Returns:
            bool: True when a decklist refund of this tournament credited this player
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    HAS_DECKLIST_CREDIT, {"tournament_id": tournament_id, "player_id": player_id}
                )
                found = cur.fetchone()["found"]

            self._conn.commit()

            return found
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while reading the decklist credit: {exc}") from exc

    def list_tournament_ids_with_waitlist(self, now: datetime) -> list[int]:
        """List the open tournaments that have somebody queued or holding an offer

        A tournament with a checkout past its deadline that nobody resolved is
        listed too: the job is what lets that seat go.

        Args:
            now (datetime): reference time
        Returns:
            list[int]: tournament ids, the oldest first
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(LIST_TOURNAMENTS_WITH_WAITLIST, {"now": now, "grace": PAYMENT_GRACE})
                ids = [row["id"] for row in cur.fetchall()]

            self._conn.commit()

            return ids
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while listing the waitlists: {exc}") from exc

    def try_lock_waitlists(self) -> bool:
        """Take the lock of the waitlist job, if nobody holds it

        The lock belongs to this connection until `unlock_waitlists` or until
        the connection closes, and survives the commits in between.

        Returns:
            bool: True when taken, False when another run holds it
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(TRY_WAITLIST_LOCK, {"key": WAITLIST_LOCK_KEY})
                locked = cur.fetchone()["locked"]

            self._conn.commit()

            return locked
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while locking the waitlists: {exc}") from exc

    def unlock_waitlists(self) -> None:
        """Let go of the lock of the waitlist job

        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(RELEASE_WAITLIST_LOCK, {"key": WAITLIST_LOCK_KEY})

            self._conn.commit()
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while unlocking the waitlists: {exc}") from exc

    def set_waitlist_email_id(self, registration_id: int, email_id: str) -> None:
        """Store the id the email provider gave to the seat notice

        It is written apart from the notice itself because the email leaves
        after the response, and only then does the provider answer with an id.

        Args:
            registration_id (int): registration id
            email_id (str): id of the email at the provider
        Raises:
            RepositoryException: when the update fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    SET_WAITLIST_EMAIL_ID,
                    {"id": registration_id, "waitlist_email_id": email_id},
                )
                self._conn.commit()
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(
                f"Error while storing the waitlist email id: {exc}"
            ) from exc

    @classmethod
    def _build_player_registration(cls, row: dict) -> PlayerRegistration:
        """Build the registration and the summary of its tournament from one row.

        Args:
            row (dict): registration row joined with its tournament and store
        Returns:
            PlayerRegistration: registration paired with its tournament
        """
        return PlayerRegistration(
            registration=cls._build_registration(row=row),
            tournament=TournamentSummary(
                id=row["tournament_id"],
                name=row["tournament_name"],
                game=row["tournament_game"],
                card_format=row["tournament_card_format"],
                category=row["tournament_category"],
                entry_fee=row["tournament_entry_fee"],
                requires_decklist=row["tournament_requires_decklist"],
                starts_at=row["tournament_starts_at"],
                ends_at=row["tournament_ends_at"],
                registration_closes_at=row["tournament_registration_closes_at"],
                status=row["tournament_status"],
                store_name=row["store_name"],
                store_city=row["store_city"],
                store_state=row["store_state"],
            ),
            # Only the player's own list joins the decklist; the public
            # history has no such column and no list.
            decklist=(
                DecklistSummary(
                    card_count=row["decklist_card_count"],
                    updated_at=row["decklist_updated_at"],
                    submitted_at=row["decklist_submitted_at"],
                )
                if row.get("decklist_id")
                else None
            ),
        )

    @staticmethod
    def _build_registration(row: dict) -> Registration:
        """Build the registration from a row joined with its player.

        Args:
            row (dict): registration row
        Returns:
            Registration: registration object
        """
        player = Player.model_validate(
            {
                "id": row["player_id"],
                "user_id": row["player_user_id"],
                "name": row["player_name"],
                "email": row["player_email"],
                "phone": row["player_phone"],
                "score": row["player_score"],
                "wins": row["player_wins"],
                "coins": row["player_coins"],
                # Only the organizer list joins the ranking, so this column
                # is absent from every other read of a registration. Absent
                # and null both mean "no position to print here", which is
                # why it is read with `get` and not asked for by name.
                "position": row.get("player_position"),
            }
        )

        return Registration.model_validate({**row, "player": player})
