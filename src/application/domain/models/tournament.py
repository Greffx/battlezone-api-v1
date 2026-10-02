"""
@module: tournament domain
"""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel

from application.domain.enums.card_game import CardGame
from application.domain.enums.tournament_category import TournamentCategory
from application.domain.enums.tournament_status import TournamentStatus
from application.domain.enums.tournament_structure import TournamentStructure
from application.domain.models.company import Company


class Tournament(BaseModel):
    """Tournament hosted by a company. The owner and the address come from the company."""

    id: Optional[int] = None
    company: Company
    name: str
    description: Optional[str] = None
    game: CardGame
    category: TournamentCategory
    structure: TournamentStructure
    rounds: Optional[int] = None
    top_cut: Optional[int] = None
    max_players: int
    entry_fee: int = 0
    starts_at: datetime
    ends_at: datetime
    registration_closes_at: datetime
    status: TournamentStatus = TournamentStatus.DRAFT
    created_at: Optional[datetime] = None

    def is_editable(self) -> bool:
        """Whether the organizer can still change the tournament."""
        return self.status in (TournamentStatus.DRAFT, TournamentStatus.OPEN)

    def accepts_registrations(self) -> bool:
        """Whether players can see the tournament and sign up for it."""
        return (
            self.status == TournamentStatus.OPEN
            and self.company.active
            and self.registration_closes_at > datetime.now()
        )
