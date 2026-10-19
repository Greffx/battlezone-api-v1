"""
@module: player registration domain
"""

from datetime import datetime

from pydantic import BaseModel

from application.domain.enums.card_game import CardGame
from application.domain.enums.tournament_category import TournamentCategory
from application.domain.models.registration import Registration


class TournamentSummary(BaseModel):
    """The little a registration row shows about the tournament behind it.

    It is not a Tournament on purpose: a player reading their own list needs a
    title, a date and where to go, and loading the whole tournament would drag
    the company, the address and the seat counts into every row.
    """

    id: int
    name: str
    game: CardGame
    category: TournamentCategory
    entry_fee: int = 0
    starts_at: datetime
    ends_at: datetime
    store_name: str
    store_city: str


class PlayerRegistration(BaseModel):
    """A registration of a player together with the tournament it is for.

    Registration keeps only the tournament id, because it is always read
    inside one tournament. The list of a player is read the other way round,
    so each registration travels paired with the tournament it points at.
    """

    registration: Registration
    tournament: TournamentSummary
