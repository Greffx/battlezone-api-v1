"""
@module: subscriptions.json mapper
"""

from typing import Optional

from api.schemas.subscription_response_schemas import (
    SubscriptionResponse,
)
from application.domain.enums.plan_state import PlanState
from application.domain.models.subscription import (
    Subscription,
)


def to_response(
    subscription: Optional[Subscription],
) -> SubscriptionResponse:
    """Map a subscription, or the lack of one, to the response

    Args:
        subscription (Optional[Subscription]): subscription, None when the organizer has none
    Returns:
        SubscriptionResponse: response with the state of the plan
    """
    if subscription is None:
        return SubscriptionResponse(state=PlanState.NONE.value, can_renew=True)

    state = subscription.state()

    return SubscriptionResponse(
        id=subscription.id,
        organizer_id=subscription.organizer.id,
        plan_id=subscription.plan.id,
        status=subscription.status.value,
        started_at=subscription.started_at,
        expires_at=subscription.expires_at,
        created_at=subscription.created_at,
        state=state.value,
        days_left=subscription.days_left(),
        can_renew=state != PlanState.ACTIVE,
        plan_name=subscription.plan.name,
        plan_price=subscription.plan.price / 100,
    )
