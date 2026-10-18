"""
@module: registration repositories
"""

import logging
from datetime import datetime
from typing import Optional

from application.domain.enums.registration_status import RegistrationStatus
from application.domain.models.player import Player
from application.domain.models.player_registration import (
    PlayerRegistration,
    TournamentSummary,
)
from application.domain.models.registration import Registration
from infrastructure.db.queries.registration_queries import (
    COUNT_OCCUPIED_SEATS,
    COUNT_WAITLISTED_REGISTRATIONS,
    CREATE_REGISTRATION,
    GET_REGISTRATION_BY_ID,
    GET_REGISTRATION_BY_PLAYER_AND_TOURNAMENT,
    LIST_REGISTRATIONS_BY_PLAYER,
    LIST_REGISTRATIONS_BY_TOURNAMENT,
    LIST_WAITLISTED_REGISTRATIONS,
    MARK_WAITLIST_NOTIFIED,
    REACTIVATE_REGISTRATION,
    SET_WAITLIST_EMAIL_ID,
    UPDATE_REGISTRATION_STATUS,
)
from infrastructure.db.queries.tournament_queries import LOCK_TOURNAMENT
from utils.exceptions.common_exceptions import RepositoryException
from utils.sql_db_utils import DbUtils

logger = logging.getLogger(__name__)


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
                    },
                )
                return [self._build_registration(row=row) for row in cur.fetchall()]
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(
                f"Error while listing registrations by tournament: {exc}"
            ) from exc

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

    def list_waitlisted(self, tournament_id: int) -> list[Registration]:
        """List the waitlist of a tournament, in the order people joined it

        Args:
            tournament_id (int): tournament id
        Returns:
            list[Registration]: waitlisted registrations with their players
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(LIST_WAITLISTED_REGISTRATIONS, {"tournament_id": tournament_id})

                return [self._build_registration(row=row) for row in cur.fetchall()]
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(f"Error while listing the waitlist: {exc}") from exc

    def count_occupied_seats(self, tournament_id: int, now: datetime) -> int:
        """Count the seats of a tournament that are taken right now

        Args:
            tournament_id (int): tournament id
            now (datetime): reference time, which decides whether a hold still counts
        Returns:
            int: seats taken by confirmed, checked in and held registrations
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
    ) -> Registration:
        """Bring a cancelled registration back to life

        Args:
            registration_id (int): registration id
            status (RegistrationStatus): status the player signs up into
            registered_at (datetime): moment of the new registration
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
                    },
                )
                cur.execute(GET_REGISTRATION_BY_ID, {"id": registration_id})
                row = cur.fetchone()
                self._conn.commit()

                return self._build_registration(row=row)
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while reactivating registration: {exc}") from exc

    def claim_seat(
        self,
        *,
        registration_id: int,
        tournament_id: int,
        max_players: int,
        now: datetime,
        held_until: datetime,
    ) -> Optional[Registration]:
        """Take a free seat for a waitlisted registration, or answer that there is none

        The whole decision lives in a single transaction on purpose. The
        tournament row is locked first, so two players claiming at the same
        instant are serialized: the second one only counts the seats after the
        first one already took its own, and finds the tournament full.

        Args:
            registration_id (int): registration claiming the seat
            tournament_id (int): tournament the seat belongs to
            max_players (int): player limit of the tournament
            now (datetime): reference time, which decides whether a hold still counts
            held_until (datetime): deadline the player gets to finish
        Returns:
            Optional[Registration]: registration holding the seat, or None when
                somebody else took the last one
        Raises:
            RepositoryException: when the transaction fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(LOCK_TOURNAMENT, {"id": tournament_id})
                cur.execute(
                    COUNT_OCCUPIED_SEATS, {"tournament_id": tournament_id, "now": now}
                )

                if cur.fetchone()["total"] >= max_players:
                    # Nothing was written, and the rollback is what frees the
                    # lock for whoever is waiting behind this claim.
                    self._conn.rollback()
                    return None

                cur.execute(
                    UPDATE_REGISTRATION_STATUS,
                    {
                        "id": registration_id,
                        "status": RegistrationStatus.HELD.value,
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
            raise RepositoryException(f"Error while claiming a seat: {exc}") from exc

    def mark_waitlist_notified(self, registration_id: int, notified_at: datetime) -> None:
        """Write down that this player was told a seat opened

        Args:
            registration_id (int): registration id
            notified_at (datetime): moment of the notice
        Raises:
            RepositoryException: when the update fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    MARK_WAITLIST_NOTIFIED,
                    {"id": registration_id, "waitlist_notified_at": notified_at},
                )
                self._conn.commit()
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(
                f"Error while marking the waitlist notice: {exc}"
            ) from exc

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
                category=row["tournament_category"],
                entry_fee=row["tournament_entry_fee"],
                starts_at=row["tournament_starts_at"],
                ends_at=row["tournament_ends_at"],
                store_name=row["store_name"],
                store_city=row["store_city"],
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
            }
        )

        return Registration.model_validate({**row, "player": player})
