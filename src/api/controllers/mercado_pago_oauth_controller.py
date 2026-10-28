"""
@module: mercado_pago_oauth_controller
"""

import logging
from http import HTTPStatus
from typing import Optional

from fastapi import APIRouter
from fastapi.responses import RedirectResponse

from application.services.payment_accounts_service import PaymentAccountsService
from utils.config import ApiConfig
from utils.exceptions.common_exceptions import BaseApiException

logger = logging.getLogger(__name__)

mercado_pago_oauth_controller = APIRouter(prefix="/mercadopago", tags=["mercado pago"])


@mercado_pago_oauth_controller.get("/oauth/callback")
def get_mercado_pago_oauth_callback(
    code: Optional[str] = None,
    state: Optional[str] = None,
) -> RedirectResponse:
    """Receive the browser back from Mercado Pago after a store authorized it

    Public: the browser arrives with no bearer token, and the signed state is
    what authenticates the call. The answer is always a redirect to the web
    app; the reason of a failure only goes to the log.

    Args:
        code (Optional[str]): authorization code
        state (Optional[str]): state built when the connection started
    Returns:
        RedirectResponse: 302 to the store list of the organizer, saying
            whether the store was connected
    """
    error_url = f"{ApiConfig.app_link()}/organizador/lojas?mercadoPago=error"

    try:
        service = PaymentAccountsService()
        company_id = service.connect(code=code, state=state)
    except BaseApiException as exc:
        logger.warning("Mercado Pago OAuth callback refused: %s", exc.error_message)
        return RedirectResponse(error_url, status_code=HTTPStatus.FOUND)
    except Exception as exc:  # pylint: disable=broad-exception-caught
        # The organizer's browser is on this page, so nothing may answer a 500;
        # only the type is logged, since a message could carry the code or a token.
        logger.error("Mercado Pago OAuth callback failed: %s", type(exc).__name__)
        return RedirectResponse(error_url, status_code=HTTPStatus.FOUND)

    return RedirectResponse(
        f"{ApiConfig.app_link()}/organizador/lojas"
        f"?mercadoPago=connected&companyId={company_id}",
        status_code=HTTPStatus.FOUND,
    )
