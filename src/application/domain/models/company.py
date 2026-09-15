"""
@module: company domain
"""

from typing import Optional

from pydantic import BaseModel, EmailStr

from application.domain.models.address import Address


class Company(BaseModel):
    """Company, or store, managed by an organizer. Always has an address."""

    id: Optional[int] = None
    organizer_id: int
    name: str
    email: Optional[EmailStr] = None
    cnpj: str
    phone: Optional[str] = None
    is_headquarters: bool = False
    active: bool = True
    address: Address

    @classmethod
    def from_dict(cls, data: dict, address: Optional[Address] = None):
        """From a dictionary representation of the model class

        Args:
            data (dict): row of the company, optionally joined with its address
            address (Optional[Address]): address already loaded, when the row
                does not carry the joined address columns
        """
        if address is None:
            address = Address.from_dict({**data, "id": data.get("id_endereco")})

        active = data.get("active")
        if active is None:
            active = data.get("ativo")

        return cls(
            id=data.get("id"),
            organizer_id=data.get("organizer_id") or data.get("id_organizador"),
            name=data.get("name") or data.get("nome"),
            email=data.get("email"),
            cnpj=data.get("cnpj"),
            phone=data.get("phone") or data.get("telefone"),
            is_headquarters=bool(data.get("is_headquarters") or data.get("matriz")),
            active=bool(active),
            address=address,
        )
