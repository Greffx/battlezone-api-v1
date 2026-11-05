"""
@module: public customization domain
"""

from typing import Optional

from pydantic import BaseModel, Field

from application.domain.enums.card_game import CardGame
from application.domain.enums.profile_motion import ProfileMotion
from application.domain.models.player_customization import Showcase
from application.domain.models.player_item import PlayerItem

# The XP the public profile sums, with the numbers of its own counters, and the XP of a level.
XP_PER_TOURNAMENT = 10
XP_PER_PODIUM = 25
XP_PER_WIN = 50
XP_PER_LEVEL = 100
# The cards of the favorite decklist the public profile shows: never the whole list.
FAVORITE_CARDS = 4


class Prestige(BaseModel):
    """The level of a player, worked out from what the profile already counts.

    The level starts at 1 and rises every 100 XP. `level_xp` is the XP inside the current
    level and `next_level_xp` the XP a level takes, so `level_xp / next_level_xp` is the bar.
    """

    level: int
    xp: int
    level_xp: int
    next_level_xp: int = XP_PER_LEVEL

    @classmethod
    def of(cls, *, tournaments_played: int, podiums: int, wins: int) -> "Prestige":
        """The prestige of a player.

        Args:
            tournaments_played (int): finished tournaments played
            podiums (int): of those, the ones that ended in the top three
            wins (int): tournaments won
        Returns:
            Prestige: 10 XP per tournament, 25 per podium and 50 per win
        """
        xp = (
            XP_PER_TOURNAMENT * tournaments_played
            + XP_PER_PODIUM * podiums
            + XP_PER_WIN * wins
        )

        return cls(level=xp // XP_PER_LEVEL + 1, xp=xp, level_xp=xp % XP_PER_LEVEL)


class FavoriteCard(BaseModel):
    """A card of the favorite decklist: the id on the API of its game and its name."""

    id: str
    name: str


class FavoriteDecklist(BaseModel):
    """The decklist a player chose to show: its size and a few cards, never the list."""

    id: int
    name: str
    game: CardGame
    card_count: int
    cards: list[FavoriteCard] = Field(default_factory=list)


class PublicEquipped(BaseModel):
    """What a player has equipped, as a visitor sees it: possessions with their items."""

    background: Optional[PlayerItem] = None
    border: Optional[PlayerItem] = None
    frame: Optional[PlayerItem] = None
    title: Optional[PlayerItem] = None
    emblems: list[PlayerItem] = Field(default_factory=list)


class PublicCustomization(BaseModel):
    """The personalization of a profile that anybody can read.

    Nothing of the balance, the e-mail or the possessions that are not equipped.
    """

    bio: Optional[str] = None
    has_avatar: bool = False
    avatar_version: int = 0
    equipped: PublicEquipped
    dim_percent: int
    motion: ProfileMotion
    accent: int
    # Only the visible sections, in the order the player saved.
    showcases: list[Showcase] = Field(default_factory=list)
    favorite_decklist: Optional[FavoriteDecklist] = None
    prestige: Prestige
