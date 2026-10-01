"""
@module: abacate_pay_webhook
"""

from http import HTTPStatus

from fastapi import APIRouter, Response

from application.services.subscriptions_service import (
    SubscriptionsService,
)

abacate_pay_webhook = APIRouter(
    prefix="/webhooks",
    tags=["webhooks"],
)


@abacate_pay_webhook.post("/abacatepay")
def receive_abacate_pay_webhook(payload: dict) -> Response:
    """Receive AbacatePay webhook notifications

    Args:
        payload (dict): webhook payload

    Returns:
        Response: response object
    """

    # NEED TO VERIFY WHEN THIS HAPPENS
    event = payload.get("event")

    if event != "checkout.completed":
        return Response(
            status_code=HTTPStatus.NO_CONTENT,
        )

    service = SubscriptionsService()

    service.activate_subscription_by_payment_reference(
        payment_reference=payload["data"]["checkout"]["id"]
    )

    return Response(status_code=HTTPStatus.OK)
