"""
@module: tournament repositories
"""

import logging
from datetime import datetime
from typing import Optional

from application.domain.enums.card_game import CardGame
from application.domain.enums.tournament_status import TournamentStatus
from application.domain.models.address import Address
from application.domain.models.company import Company
from application.domain.models.tournament import Tournament
from infrastructure.db.queries.tournament_queries import (
    CREATE_TOURNAMENT,
    GET_TOURNAMENT_BY_ID,
    LIST_OPEN_TOURNAMENTS,
    LIST_TOURNAMENTS_BY_ORGANIZER,
    UPDATE_TOURNAMENT,
    UPDATE_TOURNAMENT_STATUS,
)
from utils.exceptions.common_exceptions import RepositoryException
from utils.sql_db_utils import DbUtils

logger = logging.getLogger(__name__)


class TournamentsRepository:
    """Tournaments repository class"""

    def __init__(self, connection: Optional[DbUtils] = None):
        self._conn = connection or DbUtils.connect()

    def create(self, tournament: Tournament) -> Tournament:
        """Create a tournament

        Args:
            tournament (Tournament): tournament to persist, carrying its company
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

                cur.execute(GET_TOURNAMENT_BY_ID, {"id": tournament_id})
                row = cur.fetchone()
                self._conn.commit()

                return self._build_tournament(row=row)
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while creating tournament: {exc}") from exc

    def get_by_id(self, tournament_id: int) -> Optional[Tournament]:
        """Get a tournament with its company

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

                return self._build_tournament(row=row) if row else None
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
                their distance when there was a position to measure it from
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

        Args:
            organizer_id (int): organizer id
            company_id (Optional[int]): only tournaments of this company
        Returns:
            list[Tournament]: tournaments of the organizer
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
                return [self._build_tournament(row=row) for row in cur.fetchall()]
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(
                f"Error while listing tournaments by organizer: {exc}"
            ) from exc

    def update(self, tournament: Tournament) -> Tournament:
        """Update the editable fields of a tournament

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
                cur.execute(GET_TOURNAMENT_BY_ID, {"id": tournament.id})
                row = cur.fetchone()
                self._conn.commit()

                return self._build_tournament(row=row)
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
                self._conn.commit()

                return self._build_tournament(row=row)
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(
                f"Error while updating tournament status: {exc}"
            ) from exc

    @staticmethod
    def _editable_fields(tournament: Tournament) -> dict:
        """Columns written on both create and update.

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
            "rounds": tournament.rounds,
            "top_cut": tournament.top_cut,
            "max_players": tournament.max_players,
            "entry_fee": tournament.entry_fee,
            "requires_decklist": tournament.requires_decklist,
            "allows_waitlist": tournament.allows_waitlist,
            "starts_at": tournament.starts_at,
            "ends_at": tournament.ends_at,
            "registration_closes_at": tournament.registration_closes_at,
        }

    @staticmethod
    def _build_tournament(row: dict) -> Tournament:
        """Build the tournament from a row joined with its company and address.

        Args:
            row (dict): tournament row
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

        return Tournament.model_validate({**row, "company": company})
