"""
@module: company repositories
"""

import logging
from typing import Optional

from application.domain.models.address import Address
from application.domain.models.company import Company
from infrastructure.db.queries.company_queries import (
    CLEAR_HEADQUARTERS,
    COUNT_ACTIVE_COMPANIES_BY_ORGANIZER,
    CREATE_ADDRESS,
    CREATE_COMPANY,
    DEACTIVATE_COMPANY,
    GET_COMPANY_BY_CNPJ,
    GET_COMPANY_BY_ID,
    LIST_COMPANIES_BY_ORGANIZER,
    SET_COMPANY_ADDRESS,
    UPDATE_ADDRESS,
    UPDATE_COMPANY,
)
from utils.exceptions.common_exceptions import RepositoryException
from utils.sql_db_utils import DbUtils

logger = logging.getLogger(__name__)


class CompaniesRepository:
    """Companies repositories class"""

    def __init__(self, connection: Optional[DbUtils] = None):
        self._conn = connection or DbUtils.connect()

    def create(self, company: Company, address: Optional[Address] = None) -> Company:
        """Create a company and, when given, its address in the same transaction

        Args:
            company (Company): company to persist
            address (Optional[Address]): address of the company
        Returns:
            Company: company with the generated id
        Raises:
            RepositoryException: when the insert fails
        """
        try:
            with self._conn.cursor() as cur:
                address_id = None
                if address:
                    cur.execute(CREATE_ADDRESS, address.model_dump(exclude={"id"}))
                    address_id = cur.fetchone()["id"]

                cur.execute(
                    CREATE_COMPANY,
                    {
                        "organizer_id": company.organizer_id,
                        "address_id": address_id,
                        "name": company.name,
                        "email": company.email,
                        "cnpj": company.cnpj,
                        "phone": company.phone,
                        "is_headquarters": company.is_headquarters,
                    },
                )
                row = cur.fetchone()
                self._conn.commit()
                return Company.from_dict(row)
        except Exception as exc:
            self._conn.rollback()
            logger.error(exc)
            raise RepositoryException(f"Error while creating company: {exc}") from exc

    def get_by_id(self, company_id: int) -> Optional[Company]:
        """Get a company with its address

        Args:
            company_id (int): company id
        Returns:
            Optional[Company]: company, or None when not found
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(GET_COMPANY_BY_ID, {"id": company_id})
                row = cur.fetchone()
                return Company.from_dict(row) if row else None
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(f"Error while searching company by id: {exc}") from exc

    def get_by_cnpj(self, cnpj: str) -> Optional[Company]:
        """Get a company by its cnpj

        Args:
            cnpj (str): cnpj of the company
        Returns:
            Optional[Company]: company, or None when not found
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(GET_COMPANY_BY_CNPJ, {"cnpj": cnpj})
                row = cur.fetchone()
                return Company.from_dict(row) if row else None
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(f"Error while searching company by cnpj: {exc}") from exc

    def list_by_organizer(self, organizer_id: int) -> list[Company]:
        """List every company of an organizer, headquarters first

        Args:
            organizer_id (int): organizer id
        Returns:
            list[Company]: companies of the organizer
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(LIST_COMPANIES_BY_ORGANIZER, {"organizer_id": organizer_id})
                return [Company.from_dict(row) for row in cur.fetchall()]
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(f"Error while listing companies: {exc}") from exc

    def count_active_by_organizer(self, organizer_id: int) -> int:
        """Count the active companies of an organizer, used by the plan limit

        Args:
            organizer_id (int): organizer id
        Returns:
            int: number of active companies
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(COUNT_ACTIVE_COMPANIES_BY_ORGANIZER, {"organizer_id": organizer_id})
                return int(cur.fetchone()["total"])
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(f"Error while counting companies: {exc}") from exc

    def update(self, company: Company, address: Optional[Address] = None) -> Company:
        """Update a company and, when given, its address

        Args:
            company (Company): company with the new values
            address (Optional[Address]): address with the new values
        Returns:
            Company: company as stored
        Raises:
            RepositoryException: when the update fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    UPDATE_COMPANY,
                    {
                        "id": company.id,
                        "name": company.name,
                        "email": company.email,
                        "phone": company.phone,
                        "is_headquarters": company.is_headquarters,
                    },
                )
                row = cur.fetchone()

                if address:
                    self._upsert_address(cur, company, address)

                self._conn.commit()
                return Company.from_dict(row)
        except Exception as exc:
            self._conn.rollback()
            logger.error(exc)
            raise RepositoryException(f"Error while updating company: {exc}") from exc

    def deactivate(self, company_id: int) -> None:
        """Deactivate a company, keeping its history and freeing a plan slot

        Args:
            company_id (int): company id
        Raises:
            RepositoryException: when the update fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(DEACTIVATE_COMPANY, {"id": company_id})
                self._conn.commit()
        except Exception as exc:
            self._conn.rollback()
            logger.error(exc)
            raise RepositoryException(f"Error while deactivating company: {exc}") from exc

    def clear_other_headquarters(self, organizer_id: int, company_id: int) -> None:
        """Keep a single headquarters per organizer

        Args:
            organizer_id (int): organizer id
            company_id (int): company that stays as headquarters
        Raises:
            RepositoryException: when the update fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(CLEAR_HEADQUARTERS, {"organizer_id": organizer_id, "id": company_id})
                self._conn.commit()
        except Exception as exc:
            self._conn.rollback()
            logger.error(exc)
            raise RepositoryException(f"Error while clearing headquarters: {exc}") from exc

    @staticmethod
    def _upsert_address(cur, company: Company, address: Address) -> None:
        """Update the address of a company, creating it when there is none yet."""
        payload = address.model_dump(exclude={"id"})

        if company.address_id:
            cur.execute(UPDATE_ADDRESS, {**payload, "id": company.address_id})
            return

        cur.execute(CREATE_ADDRESS, payload)
        cur.execute(SET_COMPANY_ADDRESS, {"id": company.id, "address_id": cur.fetchone()["id"]})
