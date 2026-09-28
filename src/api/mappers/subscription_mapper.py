"""
@module: subscriptions.json mapper
"""

from api.schemas.subscription_response_schemas import (
    SubscriptionResponse,
)
from application.domain.models.subscription import (
    Subscription,
)


def to_response(
    subscription: Subscription,
) -> SubscriptionResponse:
    """
    Convert subscriptions.json domain object to response schema
    """

    return SubscriptionResponse(
        id=subscription.id,
        organizer_id=subscription.organizer.id,
        plan_id=subscription.plan.id,
        status=subscription.status.value,
        started_at=subscription.started_at,
        expires_at=subscription.expires_at,
        created_at=subscription.created_at,
    )
