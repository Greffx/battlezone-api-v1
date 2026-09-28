"""
@module: organizer domain
"""

from typing import Optional

from pydantic import BaseModel, EmailStr


class Organizer(BaseModel):
    """Organizer profile used to manage companies."""

    id: Optional[int] = None
    user_id: int
    name: str
    email: EmailStr
    phone: Optional[str] = None

    @classmethod
    def from_dict(cls, data: dict):
        """From a dictionary representation of the model class

        Args:
            data (dict): organizer database row
        """
        return cls(
            id=data.get("id"),
            user_id=data.get("user_id") or data.get("id_usuario"),
            name=data.get("name") or data.get("nome"),
            email=data.get("email"),
            phone=data.get("phone") or data.get("telefone"),
        )
