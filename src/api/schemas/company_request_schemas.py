"""
@module: company request schemas
"""

import re
from typing import Annotated, Optional

from pydantic import EmailStr, Field, field_validator

from api.schemas.common_schemas import PUBLIC_NAME, PUBLIC_TEXT, ApiModel

CNPJ_DIGITS = 14


def _only_digits(value: str) -> str:
    """Strip every formatting character from a document number."""
    return re.sub(r"\D", "", value or "")


class AddressRequest(ApiModel):
    """Address of a company."""

    street: Annotated[str, PUBLIC_TEXT] = Field(min_length=3, max_length=255)
    city: Annotated[str, PUBLIC_TEXT] = Field(min_length=2, max_length=120)
    state: str = Field(min_length=2, max_length=2)
    zip_code: str = Field(min_length=8, max_length=9)

    @field_validator("state")
    @classmethod
    def upper_state(cls, value: str) -> str:
        """Keep the state as the two uppercase letters used by the schema."""
        return value.upper()

    @field_validator("zip_code")
    @classmethod
    def normalize_zip_code(cls, value: str) -> str:
        """Store the zip code with digits only."""
        digits = _only_digits(value)

        if len(digits) != 8:
            raise ValueError("zip code must have 8 digits")

        return digits


class CompanyRequest(ApiModel):
    """Body used to create a company for the logged in organizer. The address is mandatory."""

    name: Annotated[str, PUBLIC_NAME] = Field(min_length=2, max_length=255)
    cnpj: str = Field(min_length=14, max_length=18)
    email: Optional[EmailStr] = None
    phone: Optional[str] = Field(default=None, min_length=8, max_length=20)
    is_headquarters: bool = False
    address: AddressRequest

    @field_validator("cnpj")
    @classmethod
    def normalize_cnpj(cls, value: str) -> str:
        """Store the cnpj with digits only, so formatting never breaks uniqueness."""
        digits = _only_digits(value)

        if len(digits) != CNPJ_DIGITS:
            raise ValueError("cnpj must have 14 digits")

        return digits


class CompanyUpdateRequest(ApiModel):
    """Body used to update a company. The cnpj identifies it, so it is not editable."""

    name: Optional[Annotated[str, Field(min_length=2, max_length=255), PUBLIC_NAME]] = None
    email: Optional[EmailStr] = None
    phone: Optional[str] = Field(default=None, min_length=8, max_length=20)
    is_headquarters: Optional[bool] = None
    address: Optional[AddressRequest] = None
