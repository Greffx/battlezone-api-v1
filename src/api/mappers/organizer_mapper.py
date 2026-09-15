"""
@module: organizer mapper

Translates the organizer domain model into the response DTO.
"""

from api.mappers import plan_mapper
from api.schemas.organizer_response_schemas import OrganizerResponse
from application.domain.models.organizer import Organizer


def to_response(organizer: Organizer) -> OrganizerResponse:
    """Map the domain organizer to the response DTO.

    Args:
        organizer (Organizer): domain organizer with its plan
    Returns:
        OrganizerResponse: organizer as exposed by the API
    """
    return OrganizerResponse(
        id=organizer.id,
        name=organizer.name,
        email=organizer.email,
        phone=organizer.phone,
        plan=plan_mapper.to_response(organizer.plan),
    )
