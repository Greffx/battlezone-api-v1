"""
@module: address_controller
"""

from fastapi import APIRouter, Depends

from api.mappers import address_mapper
from api.schemas.address_response_schemas import (
    ZipCodeLookupResponse,
    ZipCodePositionResponse,
)
from api.validation.user_auth import get_current_user
from application.services.addresses_service import AddressesService

# The guard sits on each route instead of the router: the lookup that
# prefills the store form is for organizers, while the position is what an
# anonymous visitor uses to see the tournaments near them.
address_controller = APIRouter(prefix="/addresses", tags=["addresses"])


@address_controller.get(
    "/{zip_code}",
    response_model=ZipCodeLookupResponse,
    dependencies=[Depends(get_current_user)],
)
def get_address_by_zip_code(zip_code: str) -> ZipCodeLookupResponse:
    """Resolve a zip code into street, city and state

    Used to prefill the store form. Logged in only, so the API does not become
    a public proxy for the zip code directory.

    Args:
        zip_code (str): zip code, with or without formatting
    Returns:
        ZipCodeLookupResponse: address suggested for the zip code
    Raises:
        NotFoundException: 404 when the zip code does not exist
        ExternalServiceException: 503 when the directory is unreachable
    """
    service = AddressesService()
    return address_mapper.to_zip_code_lookup_response(
        service.find_by_zip_code(zip_code=zip_code)
    )


@address_controller.get("/{zip_code}/position", response_model=ZipCodePositionResponse)
def get_position_by_zip_code(zip_code: str) -> ZipCodePositionResponse:
    """Resolve a zip code into the point it sits on

    This is how a person says where they are when the browser cannot tell.
    A desktop has no GPS, so the browser guesses the position from the
    network and can answer a point kilometres away, which would order the
    listing by the wrong distances.

    It is open on purpose: the home page lists tournaments near the visitor
    before there is any login. The service caches each zip code, so the
    geocoder behind it is not called twice for the same one.

    Args:
        zip_code (str): zip code, with or without formatting
    Returns:
        ZipCodePositionResponse: coordinates and city of the zip code
    Raises:
        NotFoundException: 404 when the zip code does not exist or cannot be placed
        ExternalServiceException: 503 when the directory or the geocoder is unreachable
    """
    service = AddressesService()
    return address_mapper.to_zip_code_position_response(
        service.locate_zip_code(zip_code=zip_code)
    )
