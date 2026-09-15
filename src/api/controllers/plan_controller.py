"""
@module: plan_controller
"""

from fastapi import APIRouter

from api.mappers import plan_mapper
from api.schemas.plan_response_schemas import PlanResponse
from application.services.plans_service import PlansService

plan_controller = APIRouter(prefix="/plans", tags=["plans"])


@plan_controller.get("", response_model=list[PlanResponse])
def get_plans() -> list[PlanResponse]:
    """List the plans an organizer can choose, cheapest first

    Public on purpose: the pricing page shows it before sign up.

    Returns:
        list[PlanResponse]: active plans
    """
    service = PlansService()
    return [plan_mapper.to_response(plan) for plan in service.list_active()]
