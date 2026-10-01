"""
@module: address domain
"""

from typing import Optional

from pydantic import BaseModel


class Address(BaseModel):
    """Address of a company."""

    id: Optional[int] = None
    street: str
    city: str
    state: str
    zip_code: str
