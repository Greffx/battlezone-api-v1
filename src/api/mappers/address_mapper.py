"""
@module: address mapper

Translates the address domain model into the zip code lookup DTO.
"""

from api.schemas.address_response_schemas import ZipCodeLookupResponse
from application.domain.models.address import Address


def to_zip_code_lookup_response(address: Address) -> ZipCodeLookupResponse:
    """Map the domain address to the lookup DTO.

    Args:
        address (Address): address resolved from the zip code
    Returns:
        ZipCodeLookupResponse: address as suggested by the API
    """
    return ZipCodeLookupResponse(
        street=address.street,
        city=address.city,
        state=address.state,
        zip_code=address.zip_code,
    )
