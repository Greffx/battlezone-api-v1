"""
@module: company domain
"""

from typing import Optional

from pydantic import BaseModel, EmailStr

from application.domain.models.address import Address


class Company(BaseModel):
    """Company, or store, managed by an organizer. Always has an address."""

    id: Optional[int] = None
    #ROOT/OWNER
    organizer_id: int
    name: str
    email: Optional[EmailStr] = None
    cnpj: str
    phone: Optional[str] = None
    is_headquarters: bool = False
    active: bool = True
    address: Address
