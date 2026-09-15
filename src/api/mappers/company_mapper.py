"""
@module: company mapper

Translates between the API contract (request and response DTOs) and the
domain models. Controllers stay limited to handling the request.
"""

from typing import Optional

from api.schemas.company_request_schemas import AddressRequest
from api.schemas.company_response_schemas import AddressResponse, CompanyResponse
from application.domain.models.address import Address
from application.domain.models.company import Company


def to_address(request: AddressRequest) -> Address:
    """Map the address DTO to the domain model.

    Args:
        request (AddressRequest): address received in the request body
    Returns:
        Address: domain address, without id
    """
    return Address(
        street=request.street,
        city=request.city,
        state=request.state,
        zip_code=request.zip_code,
    )


def to_optional_address(request: Optional[AddressRequest]) -> Optional[Address]:
    """Map an address DTO that may be absent, as in partial updates.

    Args:
        request (Optional[AddressRequest]): address received, or None
    Returns:
        Optional[Address]: domain address, or None when nothing was sent
    """
    return to_address(request) if request is not None else None


def to_address_response(address: Address) -> AddressResponse:
    """Map the domain address to the response DTO.

    Args:
        address (Address): domain address
    Returns:
        AddressResponse: address as exposed by the API
    """
    return AddressResponse(
        street=address.street,
        city=address.city,
        state=address.state,
        zip_code=address.zip_code,
    )


def to_response(company: Company) -> CompanyResponse:
    """Map the domain company to the response DTO.

    Args:
        company (Company): domain company with its address
    Returns:
        CompanyResponse: company as exposed by the API
    """
    return CompanyResponse(
        id=company.id,
        organizer_id=company.organizer_id,
        name=company.name,
        email=company.email,
        cnpj=company.cnpj,
        phone=company.phone,
        is_headquarters=company.is_headquarters,
        active=company.active,
        address=to_address_response(company.address),
    )
