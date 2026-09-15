"""
@module: organizer domain
"""

from typing import Optional

from pydantic import BaseModel, EmailStr

from application.domain.models.plan import Plan


class Organizer(BaseModel):
    """Organizer profile, linked to a user and holding a subscription plan."""

    id: Optional[int] = None
    user_id: int
    name: str
    email: EmailStr
    phone: Optional[str] = None
    plan: Plan

    @classmethod
    def from_dict(cls, data: dict):
        """From a dictionary representation of the model class

        Args:
            data (dict): organizer row joined with its plan, whose columns
                arrive prefixed with "plano_"
        """
        return cls(
            id=data.get("id"),
            user_id=data.get("user_id") or data.get("id_usuario"),
            name=data.get("name") or data.get("nome"),
            email=data.get("email"),
            phone=data.get("phone") or data.get("telefone"),
            plan=Plan.from_dict(data, prefix="plano_"),
        )
