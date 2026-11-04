"""
@module: mercado_pago_webhooks
"""

from http import HTTPStatus
from typing import Optional

from fastapi import APIRouter, Depends, Request, Response

from api.validation.mercado_pago_signature import verify_mercado_pago_signature
from application.services.registrations_service import RegistrationsService
from application.services.subscriptions_service import SubscriptionsService
from utils.sql_db_utils import DbUtils

mercado_pago_webhook = APIRouter(
    prefix="/webhooks",
    tags=["webhooks"],
    dependencies=[Depends(verify_mercado_pago_signature)],
)


@mercado_pago_webhook.post("/mercadopago")
def receive_mercado_pago_webhook(
    request: Request, company_id: Optional[int] = None
) -> Response:
    """Receive Mercado Pago notifications

    The payment id is read from the data.id query parameter, the value the
    signature covers, and the body is never trusted: the services read the
    payment back from the gateway before touching anything.

    A `company_id` in the query is the notification of a registration paid to
    a store, the url its checkout was created with; without it, the payment
    is of a plan subscription.

    Args:
        request (Request): incoming request
        company_id (Optional[int]): store that received the payment
    Returns:
        Response: 200, so the gateway stops resending the notification
    """
    if request.query_params.get("type") == "payment":
        payment_id = request.query_params["data.id"]

        if company_id is None:
            SubscriptionsService().confirm_payment(payment_id=payment_id)
        else:
            # Reentrant: the scope of the request (main.py) is already open, so this
            # reuses its connection and does not close it; it only matters off a request.
            with DbUtils.shared():
                RegistrationsService().confirm_payment(
                    company_id=company_id, payment_id=payment_id
                )

    return Response(status_code=HTTPStatus.OK)
