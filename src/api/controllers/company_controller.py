"""
@module: company_controller
"""

from http import HTTPStatus
from typing import Optional

from fastapi import APIRouter, Depends, Response

from api.dependencies.auth import get_current_user
from api.schemas.company_request_schemas import (
    AddressRequest,
    AddressResponse,
    CompanyRequest,
    CompanyResponse,
    CompanyUpdateRequest,
)
from application.domain.models.address import Address
from application.domain.models.company import Company
from application.domain.models.user import User
from application.services.companies_service import CompaniesService

company_controller = APIRouter(prefix="/companies", tags=["companies"])


def _to_address(request: Optional[AddressRequest]) -> Optional[Address]:
    """Map the address payload to the domain model."""
    if request is None:
        return None

    return Address(
        street=request.street,
        city=request.city,
        state=request.state,
        zip_code=request.zip_code,
    )


def _to_response(company: Company) -> CompanyResponse:
    """Map the domain company to the API contract."""
    address = None
    if company.address:
        address = AddressResponse(
            street=company.address.street,
            city=company.address.city,
            state=company.address.state,
            zip_code=company.address.zip_code,
        )

    return CompanyResponse(
        id=company.id,
        organizer_id=company.organizer_id,
        name=company.name,
        email=company.email,
        cnpj=company.cnpj,
        phone=company.phone,
        is_headquarters=company.is_headquarters,
        active=company.active,
        address=address,
    )


@company_controller.post("", status_code=HTTPStatus.CREATED, response_model=CompanyResponse)
def post_company(
    request: CompanyRequest,
    user: User = Depends(get_current_user),
) -> CompanyResponse:
    """Create a company for the logged in organizer

    How many active companies are allowed comes from the plan: one on normal,
    three on gold, unlimited on diamante.

    Args:
        request (CompanyRequest): company data, with an optional address
        user (User): logged in user
    Returns:
        CompanyResponse: created company
    Raises:
        ForbiddenException: 403 when the account is not an organizer, or 403
            when the plan does not allow another company
        ConflictException: 409 when the cnpj already exists
    """
    service = CompaniesService()

    company = service.create_company(
        user,
        name=request.name,
        cnpj=request.cnpj,
        email=request.email,
        phone=request.phone,
        is_headquarters=request.is_headquarters,
        address=_to_address(request.address),
    )

    return _to_response(company)


@company_controller.get("", response_model=list[CompanyResponse])
def get_companies(user: User = Depends(get_current_user)) -> list[CompanyResponse]:
    """List the companies of the logged in organizer, headquarters first

    Args:
        user (User): logged in user
    Returns:
        list[CompanyResponse]: companies of the organizer
    Raises:
        ForbiddenException: 403 when the account is not an organizer
    """
    service = CompaniesService()
    return [_to_response(company) for company in service.list_companies(user=user)]


@company_controller.get("/{company_id}", response_model=CompanyResponse)
def get_company(
    company_id: int,
    user: User = Depends(get_current_user),
) -> CompanyResponse:
    """Get one company of the logged in organizer

    Args:
        company_id (int): company id
        user (User): logged in user
    Returns:
        CompanyResponse: company with its address
    Raises:
        NotFoundException: 404 when the company does not belong to the organizer
    """
    service = CompaniesService()
    return _to_response(service.get_company(user=user, company_id=company_id))


@company_controller.put("/{company_id}", response_model=CompanyResponse)
def put_company(
    company_id: int,
    request: CompanyUpdateRequest,
    user: User = Depends(get_current_user),
) -> CompanyResponse:
    """Update a company of the logged in organizer

    Args:
        company_id (int): company id
        request (CompanyUpdateRequest): fields to change
        user (User): logged in user
    Returns:
        CompanyResponse: company as stored
    Raises:
        NotFoundException: 404 when the company does not belong to the organizer
        ConflictException: 409 when demoting the headquarters directly
    """
    service = CompaniesService()

    company = service.update_company(
        user,
        company_id,
        name=request.name,
        email=request.email,
        phone=request.phone,
        is_headquarters=request.is_headquarters,
        address=_to_address(request.address),
    )

    return _to_response(company)


@company_controller.delete("/{company_id}", status_code=HTTPStatus.NO_CONTENT)
def delete_company(
    company_id: int,
    user: User = Depends(get_current_user),
) -> Response:
    """Deactivate a company of the logged in organizer

    The record is kept, so tournaments and history stay readable, and the plan
    slot is freed for another company.

    Args:
        company_id (int): company id
        user (User): logged in user
    Returns:
        Response: empty 204 response
    Raises:
        NotFoundException: 404 when the company does not belong to the organizer
        ConflictException: 409 when the headquarters still has active siblings
    """
    service = CompaniesService()
    service.deactivate_company(user=user, company_id=company_id)

    return Response(status_code=HTTPStatus.NO_CONTENT)
