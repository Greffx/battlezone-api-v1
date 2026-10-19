"""
@module: address response schemas
"""

from api.schemas.common_schemas import ApiModel


class ZipCodeLookupResponse(ApiModel):
    """Address suggested for a zip code, meant to prefill a form.

    It carries no id because nothing is stored: the client still sends the
    address it wants when creating or updating a company.
    """

    street: str
    city: str
    state: str
    zip_code: str


class ZipCodePositionResponse(ApiModel):
    """Point a zip code sits on, used as the position of the person.

    The coordinates are floats here, and Decimal in the domain: this is what
    the client sends straight back as the `latitude` and `longitude` of the
    listing, which reads them as numbers.

    The city and the state travel along so the screen can name the place it
    is showing tournaments around, without a second request.
    """

    latitude: float
    longitude: float
    city: str
    state: str
    zip_code: str
