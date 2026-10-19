"""
@module: address domain
"""

from decimal import Decimal
from typing import Optional

from pydantic import BaseModel


class Address(BaseModel):
    """Address of a company.

    The coordinates are derived by the server from the zip code, never taken
    from the client, and stay empty when the directory cannot locate it. They
    are Decimal on purpose: a position is exact data, and binary floats drift
    on every conversion.
    """

    id: Optional[int] = None
    street: str
    city: str
    state: str
    zip_code: str
    latitude: Optional[Decimal] = None
    longitude: Optional[Decimal] = None
