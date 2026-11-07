"""
@module: flagged item
"""

from pydantic import BaseModel


class FlaggedItem(BaseModel):
    """A stored name or picture that the filters of today would refuse.

    `kind` is the table of a name (`user`, `player`, `organizer`, `company`, `tournament`,
    `saved_decklist`) or the folder of a picture (`player_image`, `company_image`,
    `tournament_image`); `ref` is the id; `value` is the name or the path of the file; `reason`
    is the category of the term, or the class and score of the detection.
    """

    kind: str
    ref: int
    value: str
    reason: str
