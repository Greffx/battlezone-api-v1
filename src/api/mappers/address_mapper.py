"""
@module: address mapper

Translates the address domain model into the zip code lookup DTO.
"""

from api.schemas.address_response_schemas import (
    ZipCodeLookupResponse,
    ZipCodePositionResponse,
)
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


def to_zip_code_position_response(address: Address) -> ZipCodePositionResponse:
    """Map a located address to the position DTO.

    The caller only reaches this with an address the geocoder placed, so the
    coordinates are never empty here.

    Args:
        address (Address): address with its coordinates already filled
    Returns:
        ZipCodePositionResponse: position the client sends back when listing
    """
    return ZipCodePositionResponse(
        latitude=float(address.latitude),
        longitude=float(address.longitude),
        city=address.city,
        state=address.state,
        zip_code=address.zip_code,
    )
