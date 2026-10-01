"""
@module: subscriptions.json request schemas
"""

from api.schemas.common_schemas import ApiModel


class SubscriptionRequest(ApiModel):
    """
    Create subscriptions.json request schema
    """

    plan_id: int
