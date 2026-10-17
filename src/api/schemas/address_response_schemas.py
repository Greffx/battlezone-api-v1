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
