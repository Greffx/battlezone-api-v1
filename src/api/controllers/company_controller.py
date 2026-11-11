"""
@module: company_controller
"""

from http import HTTPStatus
from typing import Optional

from fastapi import APIRouter, Depends, Header, Response

from api.validation.user_auth import get_current_user
from api.mappers import company_mapper
from api.schemas.company_request_schemas import CompanyRequest, CompanyUpdateRequest
from api.schemas.company_response_schemas import CompanyResponse
from application.domain.models.user import User
from application.services.companies_service import CompaniesService
from application.services.company_images_service import CompanyImagesService
from utils.image_response import image_response

company_controller = APIRouter(prefix="/companies", tags=["companies"])


@company_controller.post("", status_code=HTTPStatus.CREATED, response_model=CompanyResponse)
def post_company(
    request: CompanyRequest,
    user: User = Depends(get_current_user),
) -> CompanyResponse:
    """Create a company for the logged-in organizer

    How many active companies are allowed comes from the plan: one on normal,
    three on gold, unlimited on diamond. The address is mandatory.

    Args:
        request (CompanyRequest): company data with its address
        user (User): logged-in user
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
        address=company_mapper.to_address(request.address),
    )

    return company_mapper.to_response(company)


@company_controller.get("", response_model=list[CompanyResponse])
def get_companies(user: User = Depends(get_current_user)) -> list[CompanyResponse]:
    """List the companies of the logged-in organizer, headquarters first

    Args:
        user (User): logged-in user
    Returns:
        list[CompanyResponse]: companies of the organizer
    Raises:
        ForbiddenException: 403 when the account is not an organizer
    """
    service = CompaniesService()
    return [company_mapper.to_response(company) for company in service.list_companies(user=user)]


@company_controller.get("/{company_id}", response_model=CompanyResponse)
def get_company(
    company_id: int,
    user: User = Depends(get_current_user),
) -> CompanyResponse:
    """Get one company of the logged-in organizer

    Args:
        company_id (int): company id
        user (User): logged-in user
    Returns:
        CompanyResponse: company with its address
    Raises:
        NotFoundException: 404 when the company does not belong to the organizer
    """
    service = CompaniesService()
    return company_mapper.to_response(service.get_company(user=user, company_id=company_id))


@company_controller.get("/{company_id}/image")
def get_company_image(
    company_id: int, if_none_match: Optional[str] = Header(default=None)
) -> Response:
    """Serve the picture of a store

    Public, like the art of a tournament and for the same reason: it is drawn
    next to a store on screens a visitor sees before signing in, and on the
    wallet of a player, where a token on an image tag is a nuisance. A single
    URL whatever format was uploaded, so the client never guesses an
    extension.

    Args:
        company_id (int): company id
        if_none_match (Optional[str]): the tag of the picture the client already has
    Returns:
        Response: the image streamed from the open file, or 304 when the client has this one
    Raises:
        NotFoundException: 404 when the store has no picture
    """
    handle, media_type = CompanyImagesService().read(company_id=company_id)

    return image_response(handle, media_type, if_none_match)


@company_controller.put("/{company_id}", response_model=CompanyResponse)
def put_company(
    company_id: int,
    request: CompanyUpdateRequest,
    user: User = Depends(get_current_user),
) -> CompanyResponse:
    """Update a company of the logged-in organizer

    Args:
        company_id (int): company id
        request (CompanyUpdateRequest): fields to change
        user (User): logged-in user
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
        address=company_mapper.to_optional_address(request.address),
    )

    return company_mapper.to_response(company)


@company_controller.delete("/{company_id}", status_code=HTTPStatus.NO_CONTENT)
def delete_company(
    company_id: int,
    user: User = Depends(get_current_user),
) -> Response:
    """Deactivate a company of the logged-in organizer

    The record is kept, so tournaments and history stay readable, and the plan
    slot is freed for another company.

    Args:
        company_id (int): company id
        user (User): logged-in user
    Returns:
        Response: empty 204 response
    Raises:
        NotFoundException: 404 when the company does not belong to the organizer
        ConflictException: 409 when the headquarters still has active siblings
    """
    service = CompaniesService()
    service.deactivate_company(user=user, company_id=company_id)

    return Response(status_code=HTTPStatus.NO_CONTENT)

@company_controller.patch("/{company_id}", status_code=HTTPStatus.NO_CONTENT)
def activate_company(
    company_id: int,
    user: User = Depends(get_current_user),
) -> Response:
    """Activate a company of the logged-in organizer"""
    service = CompaniesService()
    service.activate_company(user=user, company_id=company_id)

    return Response(status_code=HTTPStatus.NO_CONTENT)

