"""
@module: company response schemas
"""

from typing import Optional

from pydantic import EmailStr

from api.schemas.common_schemas import ApiModel


class AddressResponse(ApiModel):
    """Address as returned by the API."""

    street: str
    city: str
    state: str
    zip_code: str


class CompanyResponse(ApiModel):
    """Company as returned by the API."""

    id: Optional[int] = None
    organizer_id: int
    name: str
    email: Optional[EmailStr] = None
    cnpj: str
    phone: Optional[str] = None
    is_headquarters: bool
    active: bool
    address: AddressResponse
