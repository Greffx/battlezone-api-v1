"""
@module: subscriptions.json domain
"""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel

from application.domain.enums.subscription_status import SubscriptionStatus
from application.domain.models.organizer import Organizer
from application.domain.models.plan import Plan


class Subscription(BaseModel):
    """Subscription linked to an organizer and a plan."""

    id: Optional[int] = None
    organizer: Organizer
    plan: Plan
    status: SubscriptionStatus
    started_at: datetime
    expires_at: datetime
    created_at: datetime
    payment_reference: Optional[str] = None

    def is_active(self) -> bool:
        return (
            self.status == SubscriptionStatus.ACTIVE
            and self.expires_at > datetime.now()
        )

    def can_use_platform(self) -> bool:
        return (
            self.status
            in (
                SubscriptionStatus.TRIAL,
                SubscriptionStatus.ACTIVE,
            )
            and self.expires_at > datetime.now()
        )

    @classmethod
    def from_dict(cls, data: dict):
        """Build a Subscription from a joined database row."""
        return cls(
            id=data.get("id"),
            organizer=Organizer.from_dict(
                {
                    "id": data.get("organizador_id"),
                    "id_usuario": data.get("id_usuario"),
                    "nome": data.get("nome"),
                    "email": data.get("email"),
                    "telefone": data.get("telefone"),
                }
            ),
            plan=Plan.from_dict(data, prefix="plano_"),
            status=SubscriptionStatus(data.get("status")),
            started_at=data.get("started_at"),
            expires_at=data.get("expires_at"),
            created_at=data.get("created_at"),
            payment_reference=data.get("payment_reference"),
        )
