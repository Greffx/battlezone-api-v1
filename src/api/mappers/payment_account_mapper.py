"""
@module: payment account mapper
"""

from typing import Optional

from api.schemas.payment_account_response_schemas import (
    PaymentAccountConnectResponse,
    PaymentAccountResponse,
)
from application.domain.models.payment_account import PaymentAccount


def to_response(account: Optional[PaymentAccount]) -> PaymentAccountResponse:
    """Map the account of a store to its status, leaving the tokens out.

    Args:
        account (Optional[PaymentAccount]): the account, None when there is none
    Returns:
        PaymentAccountResponse: whether it is connected, since when, and whether it fell
    """
    return PaymentAccountResponse(
        connected=account is not None,
        connected_at=account.created_at if account else None,
        needs_reconnect=account.needs_reconnect if account else False,
    )


def to_connect_response(authorization_url: str) -> PaymentAccountConnectResponse:
    """Map the authorization url to its response.

    Args:
        authorization_url (str): Mercado Pago authorization page
    Returns:
        PaymentAccountConnectResponse: the url
    """
    return PaymentAccountConnectResponse(authorization_url=authorization_url)
