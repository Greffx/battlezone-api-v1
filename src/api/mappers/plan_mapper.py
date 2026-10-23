"""
@module: plan mapper

Translates the plan domain model into the response DTO.
"""

from api.schemas.plan_response_schemas import PlanResponse
from application.domain.models.plan import Plan


def to_response(plan: Plan) -> PlanResponse:
    """Map the domain plan to the response DTO.

    Args:
        plan (Plan): domain plan
    Returns:
        PlanResponse: plan as exposed by the API
    """
    return PlanResponse(
        id=plan.id,
        name=plan.name,
        price=float(plan.price),
        billing_period=plan.billing_period,
        company_limit=plan.company_limit,
        free_tournament_limit=plan.free_tournament_limit,
        active=plan.active,
    )
