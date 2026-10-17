"""
@module: address_controller
"""

from fastapi import APIRouter, Depends

from api.mappers import address_mapper
from api.schemas.address_response_schemas import ZipCodeLookupResponse
from api.validation.user_auth import get_current_user
from application.services.addresses_service import AddressesService

address_controller = APIRouter(
    prefix="/addresses",
    tags=["addresses"],
    dependencies=[Depends(get_current_user)],
)


@address_controller.get("/{zip_code}", response_model=ZipCodeLookupResponse)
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
