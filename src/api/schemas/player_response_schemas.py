"""
@module: player response schemas
"""

from datetime import date, datetime
from typing import Optional

from api.schemas.common_schemas import ApiModel


class RankingEntryResponse(ApiModel):
    """One place in the public ranking.

    Carries no contact data on purpose: this is readable without a login.

    With a game or a state filter on, every number is what the player earned
    there and not their lifetime total, so a row never mixes the two.

    No coin balance: a balance is the player's own business, and this payload
    is served to anyone. Only `/players/me` reports coins, to their owner.
    """

    position: int
    player_id: int
    name: Optional[str] = None
    score: int
    wins: int


class RankingResponse(ApiModel):
    """The ranking in an envelope, the same shape the notifications use."""

    items: list[RankingEntryResponse]


class PlayerStandingResponse(ApiModel):
    """What a player reads about their own standing.

    `position` is null while the player has not scored, because the ranking
    lists who has points. The score still comes, so the screen can say "no
    points yet" instead of showing nothing.

    `coins` is reported here and nowhere public: this payload answers the
    logged-in player about themselves, and it is what the navbar and the
    account menu read.
    """

    id: int
    name: Optional[str] = None
    score: int
    wins: int
    coins: int
    position: Optional[int] = None


class PlayerHistoryEntryResponse(ApiModel):
    """One tournament a player disputed, as the public profile prints it.

    Deliberately narrower than the row the player reads about themselves:
    there is no `coinsAwarded` here, because coins are a balance and this
    payload is served to anyone. Points are the public measure of how somebody
    plays, and the ranking is summed from the very same column.

    Only finished tournaments reach this list, so `placement` is the result
    and not a promise. It is null for a player who took part without placing,
    which is most of a field.
    """

    tournament_id: int
    name: str
    game: str
    category: str
    starts_at: datetime
    store_name: str
    store_city: str
    state: str
    placement: Optional[int] = None
    points_awarded: int = 0


class PlayerGamePositionResponse(ApiModel):
    """One place a player holds in the ranking, overall or in a single game.

    `game` is null for the overall ranking — the same slice the table shows
    with no filter on — and the game's own name otherwise, so the screen
    prints "Geral #38" and "Yu-Gi-Oh! #12" from one list.

    Only the slices the player is really in are listed: a Magic-only player
    has no Pokémon row, because the ranking filtered by Pokémon does not
    mention them either.
    """

    game: Optional[str] = None
    position: int


class PlayerPointsEntryResponse(ApiModel):
    """One point of the curve the profile draws of a player's score.

    `points` is what that tournament paid and `total` is everything earned up
    to and including it, so the chart plots the climb without adding anything
    up. Oldest first, which is the order the totals were accumulated in.

    The date is the day the tournament was played, which is what the axis of
    the chart is about, and not the day the organizer closed it.
    """

    date: date
    points: int = 0
    total: int = 0


class PlayerMonthResponse(ApiModel):
    """One month of the chart of a profile: what it paid, the total, the place.

    `month` is "YYYY-MM". A month without a tournament is still here, with
    `points` at zero and the position recounted.
    """

    month: str
    points: int = 0
    total: int = 0
    position: int


class PlayerMonthlyRankingResponse(ApiModel):
    """The month-by-month standing: overall, and per game the player scored in.

    The keys of `games` are the game values, the same ones `positions` uses.
    """

    all: list[PlayerMonthResponse] = []
    games: dict[str, list[PlayerMonthResponse]] = {}


class PlayerAchievementResponse(ApiModel):
    """One badge on a public profile.

    Everything but the id is nullable, because every column of the table is:
    nothing awards an achievement yet, and a payload that demanded a name
    would turn the first half-filled row into a 500 on a public page.

    Newest first. The list is empty for every player today, which is what the
    table says and all the profile is willing to claim.
    """

    id: Optional[int] = None
    name: Optional[str] = None
    description: Optional[str] = None
    acquired_at: Optional[datetime] = None


class PublicItemResponse(ApiModel):
    """An item a player has equipped, as a visitor reads it: no possession id, no price."""

    slug: str
    style_slug: str
    kind: str
    name: str
    rarity: str
    # The year of the yearly Champion award; empty in every other item.
    variant: str


class PublicEquippedResponse(ApiModel):
    """What is equipped on a public profile: one item per slot and up to three emblems."""

    background: Optional[PublicItemResponse] = None
    border: Optional[PublicItemResponse] = None
    frame: Optional[PublicItemResponse] = None
    title: Optional[PublicItemResponse] = None
    emblems: list[PublicItemResponse] = []


class PublicShowcaseResponse(ApiModel):
    """A section of the profile that is shown; the hidden ones are not in the list."""

    key: str
    visible: bool


class FavoriteCardResponse(ApiModel):
    """A card of the favorite decklist: its id on the API of the game, to find the picture."""

    id: str
    name: str


class FavoriteDecklistResponse(ApiModel):
    """The decklist a player shows: a handful of cards, never the whole list."""

    id: int
    name: str
    game: str
    card_count: int
    cards: list[FavoriteCardResponse]


class PrestigeResponse(ApiModel):
    """The level of a player: the XP inside the level over the XP the level takes."""

    level: int
    xp: int
    level_xp: int
    next_level_xp: int


class PublicCustomizationResponse(ApiModel):
    """How a player dressed the public page. No balance and no unequipped possession."""

    bio: Optional[str] = None
    has_avatar: bool
    avatar_version: int
    equipped: PublicEquippedResponse
    dim_percent: int
    motion: str
    accent: int
    showcases: list[PublicShowcaseResponse]
    favorite_decklist: Optional[FavoriteDecklistResponse] = None


class PlayerProfileResponse(ApiModel):
    """The public profile of a player, with the tournaments they played.

    Readable without a login, so it carries no contact data and no balance:
    the e-mail and the phone live on the account, and `coins` is reported by
    `/players/me` alone, to its owner. Neither is there a city: every player
    row on the platform points at a null address, and a field that is always
    null promises a place the profile cannot name. The stores in the history
    already say where somebody plays.

    `position` is the overall place and null while the player has not scored;
    `positions` says the same thing per slice of the ranking and is empty for
    them. `history` is empty for somebody who exists but never played, the
    counters are zero and the curve has no points. All of that is a valid
    profile, which is why none of it is a 404.
    """

    player_id: int
    name: Optional[str] = None
    position: Optional[int] = None
    positions: list[PlayerGamePositionResponse] = []
    score: int
    wins: int
    # Finished tournaments the player disputed, and how many of those ended in
    # the top three. Counted over every one of them and not over the capped
    # history below, so the header does not stop at fifty.
    #
    # There is no count of defeats and no win rate beside them: the platform
    # records where somebody finished a tournament, not who beat whom in a
    # match, so a loss is not a thing it knows. `wins` is tournaments won.
    tournaments_played: int = 0
    podiums: int = 0
    points_over_time: list[PlayerPointsEntryResponse] = []
    monthly_ranking: PlayerMonthlyRankingResponse = PlayerMonthlyRankingResponse()
    achievements: list[PlayerAchievementResponse] = []
    history: list[PlayerHistoryEntryResponse] = []
    # Null for who never personalized the page: the screen shows the default.
    customization: Optional[PublicCustomizationResponse] = None
    # There for everybody, personalized or not.
    prestige: PrestigeResponse


class PlayerSearchResultResponse(ApiModel):
    """One hit of the player search.

    The minimum to draw a result row and to open the profile behind it: no
    contact data and no balance, for the same reason the ranking carries
    neither — this answers without a login.

    `position` is null for a player who has not scored yet. They are listed
    all the same: the search box is the only way to reach their profile.
    """

    player_id: int
    name: Optional[str] = None
    position: Optional[int] = None
    score: int


class PlayerSearchResponse(ApiModel):
    """The hits in an envelope, the same shape the ranking uses."""

    items: list[PlayerSearchResultResponse]
