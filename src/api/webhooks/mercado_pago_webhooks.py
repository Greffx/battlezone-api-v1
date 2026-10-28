"""
@module: mercado_pago_webhooks
"""

from http import HTTPStatus

from fastapi import APIRouter, Depends, Request, Response

from api.validation.mercado_pago_signature import verify_mercado_pago_signature
from application.services.subscriptions_service import SubscriptionsService

mercado_pago_webhook = APIRouter(
    prefix="/webhooks",
    tags=["webhooks"],
    dependencies=[Depends(verify_mercado_pago_signature)],
)


@mercado_pago_webhook.post("/mercadopago")
def receive_mercado_pago_webhook(request: Request) -> Response:
    """Receive Mercado Pago notifications

    The payment id is read from the data.id query parameter, the value the
    signature covers, and the body is never trusted: the service reads the
    payment back from the gateway before touching a subscription.

    Args:
        request (Request): incoming request
    Returns:
        Response: 200, so the gateway stops resending the notification
    """
    if request.query_params.get("type") == "payment":
        service = SubscriptionsService()
        service.confirm_payment(payment_id=request.query_params["data.id"])

    return Response(status_code=HTTPStatus.OK)
