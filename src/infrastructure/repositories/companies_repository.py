"""
@module: company repositories
"""

import logging
from typing import Optional

from application.domain.models.address import Address
from application.domain.models.company import Company
from infrastructure.db.queries.company_queries import (
    CLEAR_HEADQUARTERS,
    SET_HEADQUARTERS,
    CNPJ_EXISTS,
    COUNT_ACTIVE_COMPANIES_BY_ORGANIZER,
    CREATE_ADDRESS,
    CREATE_COMPANY,
    DEACTIVATE_COMPANY,
    GET_COMPANY_BY_ID,
    LIST_COMPANIES_BY_ORGANIZER,
    SET_COMPANY_ADDRESS,
    UPDATE_ADDRESS,
    UPDATE_COMPANY,
    ACTIVATE_COMPANY,
)
from utils.exceptions.common_exceptions import RepositoryException
from utils.sql_db_utils import DbUtils

logger = logging.getLogger(__name__)


class CompaniesRepository:
    """Companies repositories class"""

    def __init__(self, connection: Optional[DbUtils] = None):
        self._conn = connection or DbUtils.connect()

    def create(self, company: Company) -> Company:
        """Create a company and its address in the same transaction

        Args:
            company (Company): company to persist, carrying its address
        Returns:
            Company: company with the generated ids
        Raises:
            RepositoryException: when the insert fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(CREATE_ADDRESS, company.address.model_dump(exclude={"id"}))
                address = Address.model_validate(cur.fetchone())

                cur.execute(
                    CREATE_COMPANY,
                    {
                        "organizer_id": company.organizer_id,
                        "address_id": address.id,
                        "name": company.name,
                        "email": company.email,
                        "cnpj": company.cnpj,
                        "phone": company.phone,
                        "is_headquarters": company.is_headquarters,
                    },
                )
                row = cur.fetchone()
                self._conn.commit()
                return Company.model_validate(
                    {
                        **row,
                        "address": address,
                    }
                )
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

                if not row:
                    return None

                address = self._build_address(row)

                return Company.model_validate({**row, "address": address})
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(
                f"Error while searching company by id: {exc}"
            ) from exc

    def cnpj_exists(self, cnpj: str) -> bool:
        """Check whether a cnpj is already registered

        Args:
            cnpj (str): cnpj with digits only
        Returns:
            bool: True when some company already uses it
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(CNPJ_EXISTS, {"cnpj": cnpj})
                return cur.fetchone() is not None
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(f"Error while checking cnpj: {exc}") from exc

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
                companies = []

                for row in cur.fetchall():
                    address = self._build_address(row)

                    companies.append(
                        Company.model_validate(
                            {
                                **row,
                                "address": address,
                            }
                        )
                    )

                return companies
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
                cur.execute(
                    COUNT_ACTIVE_COMPANIES_BY_ORGANIZER, {"organizer_id": organizer_id}
                )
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

                stored_address = company.address
                if address:
                    stored_address = self._upsert_address(cur, company, address)

                self._conn.commit()
                return Company.model_validate(
                    {
                        **row,
                        "address": stored_address,
                    }
                )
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
            raise RepositoryException(
                f"Error while deactivating company: {exc}"
            ) from exc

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
                cur.execute(
                    CLEAR_HEADQUARTERS, {"organizer_id": organizer_id, "id": company_id}
                )
                self._conn.commit()
        except Exception as exc:
            self._conn.rollback()
            logger.error(exc)
            raise RepositoryException(
                f"Error while clearing headquarters: {exc}"
            ) from exc

    def set_headquarters(self, company_id: int, is_headquarters: bool) -> None:
        """Set or unset the headquarters flag of a single company

        Args:
            company_id (int): company id
            is_headquarters (bool): new value of the flag
        Raises:
            RepositoryException: when the update fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    SET_HEADQUARTERS,
                    {"id": company_id, "is_headquarters": is_headquarters},
                )
                self._conn.commit()
        except Exception as exc:
            self._conn.rollback()
            logger.error(exc)
            raise RepositoryException(
                f"Error while setting headquarters: {exc}"
            ) from exc

    def activate(self, company_id: int) -> None:
        """Activate a company again, taking back a plan slot

        Args:
            company_id (int): company id
        Raises:
            RepositoryException: when the update fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(ACTIVATE_COMPANY, {"id": company_id})
                self._conn.commit()
        except Exception as exc:
            self._conn.rollback()
            logger.error(exc)
            raise RepositoryException(
                f"Error while activating company: {exc}"
            ) from exc


    @staticmethod
    def _build_address(row: dict) -> Address:
        """Build the address of a company out of the joined columns.

        Args:
            row (dict): row of a company joined with its address
        Returns:
            Address: address of the company, coordinates included
        """
        return Address.model_validate(
            {
                "id": row["address_id"],
                "street": row["street"],
                "city": row["city"],
                "state": row["state"],
                "zip_code": row["zip_code"],
                "latitude": row["latitude"],
                "longitude": row["longitude"],
            }
        )

    @staticmethod
    def _upsert_address(cur, company: Company, address: Address) -> Address:
        """Update the address of a company, creating it when there is none yet.

        Returns:
            Address: the address as stored, with its id
        """
        payload = address.model_dump(exclude={"id"})

        if company.address and company.address.id:
            cur.execute(UPDATE_ADDRESS, {**payload, "id": company.address.id})
            return Address.model_validate(cur.fetchone())

        cur.execute(CREATE_ADDRESS, payload)
        created = Address.model_validate(cur.fetchone())
        cur.execute(SET_COMPANY_ADDRESS, {"id": company.id, "address_id": created.id})
        return created
