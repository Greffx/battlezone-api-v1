"""
@module: address domain
"""

from typing import Optional

from pydantic import BaseModel


class Address(BaseModel):
    """Endereco de uma empresa."""

    id: Optional[int] = None
    street: str
    city: str
    state: str
    zip_code: str

    @classmethod
    def from_dict(cls, data: dict):
        """From a dictionary representation of the model class"""
        return cls(
            id=data.get("id"),
            street=data.get("street") or data.get("rua"),
            city=data.get("city") or data.get("cidade"),
            state=data.get("state") or data.get("estado"),
            zip_code=data.get("zip_code") or data.get("cep"),
        )
