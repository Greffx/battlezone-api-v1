"""
@module: company payment accounts repository
"""

import logging
from typing import Optional

from application.domain.models.payment_account import PaymentAccount
from infrastructure.db.queries.company_payment_account_queries import (
    CREATE_COMPANY_PAYMENT_ACCOUNT,
    GET_COMPANY_PAYMENT_ACCOUNT_BY_COMPANY_ID,
    GET_COMPANY_PAYMENT_ACCOUNT_BY_ID,
    MARK_COMPANY_PAYMENT_ACCOUNT_RECONNECT,
    UPDATE_COMPANY_PAYMENT_ACCOUNT_TOKENS,
)
from utils import token_cipher
from utils.exceptions.common_exceptions import RepositoryException
from utils.sql_db_utils import DbUtils

logger = logging.getLogger(__name__)


class CompanyPaymentAccountsRepository:
    """Company payment accounts repository class

    The tokens are encrypted here on every write and decrypted on every read,
    so nothing above this layer ever handles them encrypted, and nothing in
    the table is readable without the key.
    """

    def __init__(self, connection: Optional[DbUtils] = None):
        self._conn = connection or DbUtils.connect()

    def save(self, account: PaymentAccount) -> PaymentAccount:
        """Store the account of a store, replacing the one it had

        Args:
            account (PaymentAccount): account with plain tokens
        Returns:
            PaymentAccount: account as stored
        Raises:
            RepositoryException: when the write fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    CREATE_COMPANY_PAYMENT_ACCOUNT,
                    {
                        "company_id": account.company_id,
                        "mp_user_id": account.mp_user_id,
                        "access_token": token_cipher.encrypt(account.access_token),
                        "refresh_token": token_cipher.encrypt(account.refresh_token),
                        "expires_at": account.expires_at,
                        "created_at": account.created_at,
                        "updated_at": account.updated_at,
                    },
                )
                account_id = cur.fetchone()["id"]

                cur.execute(GET_COMPANY_PAYMENT_ACCOUNT_BY_ID, {"id": account_id})
                row = cur.fetchone()
                self._conn.commit()

                return self._build_account(row)
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while saving payment account: {exc}") from exc

    def update_tokens(self, account: PaymentAccount) -> PaymentAccount:
        """Store renewed tokens of an account

        Args:
            account (PaymentAccount): account with the new plain tokens
        Returns:
            PaymentAccount: account as stored
        Raises:
            RepositoryException: when the update fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    UPDATE_COMPANY_PAYMENT_ACCOUNT_TOKENS,
                    {
                        "id": account.id,
                        "access_token": token_cipher.encrypt(account.access_token),
                        "refresh_token": token_cipher.encrypt(account.refresh_token),
                        "expires_at": account.expires_at,
                        "updated_at": account.updated_at,
                    },
                )
                cur.execute(GET_COMPANY_PAYMENT_ACCOUNT_BY_ID, {"id": account.id})
                row = cur.fetchone()
                self._conn.commit()

                return self._build_account(row)
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(
                f"Error while updating payment account tokens: {exc}"
            ) from exc

    def get_by_company_id(self, company_id: int) -> Optional[PaymentAccount]:
        """Get the account a store connected

        Args:
            company_id (int): company id
        Returns:
            Optional[PaymentAccount]: account with plain tokens, None when the
                store never connected one
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    GET_COMPANY_PAYMENT_ACCOUNT_BY_COMPANY_ID, {"company_id": company_id}
                )
                row = cur.fetchone()

                return self._build_account(row) if row else None
        except Exception as exc:
            # The connection is shared with the writes that follow (a refund loop): a failed
            # read must not leave the transaction aborted for them.
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(
                f"Error while searching payment account by company: {exc}"
            ) from exc

    def mark_reconnect_required(self, company_id: int, access_token: Optional[str]) -> bool:
        """Mark the connection of a store as lost, unless it already is

        Args:
            company_id (int): company id
            access_token (Optional[str]): plain token the gateway refused; an account that
                holds another one (the store connected again) is not marked
        Returns:
            bool: True when this call made the mark, False when the store has no
                account, it was marked before or it holds another token
        Raises:
            RepositoryException: when the update fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    GET_COMPANY_PAYMENT_ACCOUNT_BY_COMPANY_ID, {"company_id": company_id}
                )
                row = cur.fetchone()
                marked = False

                # Encryption is not deterministic: the token is compared in plain here, and
                # the update matches the stored text, so a reconnect in between marks nothing.
                if row and token_cipher.decrypt(row["access_token"]) == access_token:
                    cur.execute(
                        MARK_COMPANY_PAYMENT_ACCOUNT_RECONNECT,
                        {"company_id": company_id, "access_token": row["access_token"]},
                    )
                    marked = cur.fetchone() is not None

                self._conn.commit()

                return marked
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(
                f"Error while marking payment account as lost: {exc}"
            ) from exc

    def release(self) -> None:
        """End the open transaction without writing, so a failure does not poison the next write"""
        self._conn.rollback()

    @staticmethod
    def _build_account(row: dict) -> PaymentAccount:
        """Build the account from a row, decrypting its tokens.

        Args:
            row (dict): company_payment_account row
        Returns:
            PaymentAccount: account with plain tokens
        """
        return PaymentAccount.model_validate(
            {
                **row,
                "access_token": token_cipher.decrypt(row["access_token"]),
                "refresh_token": token_cipher.decrypt(row["refresh_token"]),
            }
        )
