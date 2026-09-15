"""
@module: organizer_controller
"""

from http import HTTPStatus

from fastapi import APIRouter, Depends

from api.dependencies.auth import get_current_user
from api.mappers import organizer_mapper
from api.schemas.organizer_request_schemas import (
    OrganizerRequest,
    OrganizerUpdateRequest,
    PlanRequest,
)
from api.schemas.organizer_response_schemas import OrganizerResponse
from application.domain.models.user import User
from application.services.organizers_service import OrganizersService

organizer_controller = APIRouter(prefix="/organizers", tags=["organizers"])


@organizer_controller.post("", status_code=HTTPStatus.CREATED, response_model=OrganizerResponse)
def post_organizer(
    request: OrganizerRequest,
    user: User = Depends(get_current_user),
) -> OrganizerResponse:
    """Create the organizer profile of the logged in user

    Args:
        request (OrganizerRequest): contact data and plan
        user (User): logged in user
    Returns:
        OrganizerResponse: created organizer
    Raises:
        ConflictException: 409 when the user already is an organizer
    """
    service = OrganizersService()

    organizer = service.create_profile(
        user,
        name=request.name,
        email=request.email,
        phone=request.phone,
        plan_id=request.plan_id,
    )

    return organizer_mapper.to_response(organizer)


@organizer_controller.get("/me", response_model=OrganizerResponse)
def get_my_organizer(user: User = Depends(get_current_user)) -> OrganizerResponse:
    """Get the organizer profile of the logged in user

    Args:
        user (User): logged in user
    Returns:
        OrganizerResponse: organizer profile
    Raises:
        ForbiddenException: 403 when the account is not an organizer
    """
    service = OrganizersService()
    return organizer_mapper.to_response(service.require_profile(user=user))


@organizer_controller.put("/me", response_model=OrganizerResponse)
def put_my_organizer(
    request: OrganizerUpdateRequest,
    user: User = Depends(get_current_user),
) -> OrganizerResponse:
    """Update the contact data of the organizer profile

    Args:
        request (OrganizerUpdateRequest): fields to change
        user (User): logged in user
    Returns:
        OrganizerResponse: organizer as stored
    Raises:
        ForbiddenException: 403 when the account is not an organizer
    """
    service = OrganizersService()

    organizer = service.update_profile(
        user,
        name=request.name,
        email=request.email,
        phone=request.phone,
    )

    return organizer_mapper.to_response(organizer)


@organizer_controller.put("/me/plan", response_model=OrganizerResponse)
def put_my_plan(
    request: PlanRequest,
    user: User = Depends(get_current_user),
) -> OrganizerResponse:
    """Change the subscription plan of the organizer

    Downgrading is allowed even with more companies than the new plan permits.
    The extra ones stay readable, and creating another is blocked until the
    active count drops below the limit.

    Args:
        request (PlanRequest): new plan
        user (User): logged in user
    Returns:
        OrganizerResponse: organizer as stored
    Raises:
        ForbiddenException: 403 when the account is not an organizer
    """
    service = OrganizersService()
    return organizer_mapper.to_response(service.change_plan(user=user, plan_id=request.plan_id))
