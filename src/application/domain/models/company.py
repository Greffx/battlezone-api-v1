"""
@module: company domain
"""

from typing import Optional

from pydantic import BaseModel, EmailStr

from application.domain.models.address import Address


class Company(BaseModel):
    """Empresa, ou loja, administrada por um organizador."""

    id: Optional[int] = None
    organizer_id: int
    name: str
    email: Optional[EmailStr] = None
    cnpj: str
    phone: Optional[str] = None
    is_headquarters: bool = False
    active: bool = True
    address_id: Optional[int] = None
    address: Optional[Address] = None

    @classmethod
    def from_dict(cls, data: dict):
        """From a dictionary representation of the model class"""
        address = None
        if data.get("rua") or data.get("street"):
            address = Address.from_dict({**data, "id": data.get("id_endereco")})

        return cls(
            id=data.get("id"),
            organizer_id=data.get("organizer_id") or data.get("id_organizador"),
            name=data.get("name") or data.get("nome"),
            email=data.get("email"),
            cnpj=data.get("cnpj"),
            phone=data.get("phone") or data.get("telefone"),
            is_headquarters=bool(data.get("is_headquarters") or data.get("matriz")),
            active=bool(
                data.get("active") if data.get("active") is not None else data.get("ativo")
            ),
            address_id=data.get("address_id") or data.get("id_endereco"),
            address=address,
        )
