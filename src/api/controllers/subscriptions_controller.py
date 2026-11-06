"""
@module: subscriptions_controller
"""

from http import HTTPStatus

from fastapi import APIRouter, Depends

from api.mappers import subscription_mapper
from api.schemas.subscription_request_schemas import SubscriptionRequest
from api.schemas.subscription_response_schemas import (
    SubscriptionResponse,
    CreateSubscriptionResponse,
)
from api.validation.user_auth import get_current_user
from application.domain.models.user import User
from application.services.organizers_service import OrganizersService
from application.services.subscriptions_service import SubscriptionsService

subscriptions_controller = APIRouter(prefix="/subscriptions", tags=["subscriptions"])


@subscriptions_controller.post("", status_code=HTTPStatus.CREATED)
def create_subscription(
    request: SubscriptionRequest,
    user: User = Depends(get_current_user),
) -> CreateSubscriptionResponse:
    """
    Create a subscriptions.json for the logged-in organizer.

    Args:
        request (SubscriptionRequest): selected plan
        user (User): logged-in user

    Returns:
        CreateSubscriptionResponse: created subscription response
    """
    organizer_service = OrganizersService()
    organizer = organizer_service.require_profile(user=user)

    result = SubscriptionsService().create_subscription(
        organizer=organizer,
        plan_id=request.plan_id,
    )

    return CreateSubscriptionResponse(
        subscription=subscription_mapper.to_response(result["subscription"]),
        checkout_url=result["checkout_url"],
    )


@subscriptions_controller.get(
    "/me",
    response_model=SubscriptionResponse,
)
def get_my_subscription(
    user: User = Depends(get_current_user),
) -> SubscriptionResponse:
    """Get the plan of the logged-in organizer, with its state.

    Args:
        user (User): logged-in user
    Returns:
        SubscriptionResponse: the plan, or state none when the organizer has none
    """

    organizer_service = OrganizersService()
    organizer = organizer_service.require_profile(
        user=user,
    )

    subscription_service = SubscriptionsService()
    subscription = subscription_service.find_subscription_by_organizer_id(organizer.id)

    return subscription_mapper.to_response(subscription)
