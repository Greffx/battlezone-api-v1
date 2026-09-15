"""
@module: organizer mapper

Translates the organizer domain model into the response DTO.
"""

from api.schemas.organizer_response_schemas import OrganizerResponse
from application.domain.enums.plans import company_limit
from application.domain.models.organizer import Organizer


def to_response(organizer: Organizer) -> OrganizerResponse:
    """Map the domain organizer to the response DTO.

    Args:
        organizer (Organizer): domain organizer
    Returns:
        OrganizerResponse: organizer as exposed by the API, with the company
            limit of its plan
    """
    return OrganizerResponse(
        id=organizer.id,
        name=organizer.name,
        email=organizer.email,
        phone=organizer.phone,
        plan=organizer.plan,
        company_limit=company_limit(organizer.plan),
    )
