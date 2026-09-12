"""
@module: organizer domain
"""

from typing import Optional

from pydantic import BaseModel, EmailStr

from application.domain.enums.planos import Plano


class Organizer(BaseModel):
    """Perfil de organizador, vinculado a um usuario."""

    id: Optional[int] = None
    user_id: int
    name: str
    email: EmailStr
    phone: Optional[str] = None
    plan: Plano = Plano.NORMAL

    @classmethod
    def from_dict(cls, data: dict):
        """From a dictionary representation of the model class"""
        return cls(
            id=data.get("id"),
            user_id=data.get("user_id") or data.get("id_usuario"),
            name=data.get("name") or data.get("nome"),
            email=data.get("email"),
            phone=data.get("phone") or data.get("telefone"),
            plan=Plano(data.get("plan") or data.get("plano") or Plano.NORMAL),
        )
