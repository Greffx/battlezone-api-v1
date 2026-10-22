"""
@module: tournament prize domain
"""

from typing import Optional

from pydantic import BaseModel

from application.domain.enums.prize_kind import PrizeKind


class TournamentPrize(BaseModel):
    """What one placement of a tournament takes home.

    The kind says which of the two fields carries the prize: the kinds paid in
    cents, money and credit at the store, fill amount_cents, and a product
    fills description. The other one stays None, so nothing has to guess which
    half to read.

    A placement with no prize has no prize object at all, which is why
    amount_cents is never a meaningful zero here.
    """

    id: Optional[int] = None
    # 1 to 5: the ranking rules do not pay past the top five.
    placement: int
    kind: PrizeKind
    # Money in cents, the same unit as the entry fee.
    amount_cents: Optional[int] = None
    description: Optional[str] = None
