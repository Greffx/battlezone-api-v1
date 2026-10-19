"""
@module: tournament prize domain
"""

from typing import Optional

from pydantic import BaseModel

from application.domain.enums.prize_kind import PrizeKind


class TournamentPrize(BaseModel):
    """What one placement of a tournament takes home.

    A prize is either money or a product, and the kind says which of the two
    fields carries it: money fills amount_cents, a product fills description.
    The other one stays None, so nothing has to guess which half to read.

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
