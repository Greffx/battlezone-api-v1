"""
@module: player service class
"""

import logging
from typing import Optional

from application.domain.enums.card_game import CardGame
from application.domain.enums.showcase_key import ShowcaseKey
from application.domain.models.player_profile import (
    PlayerGamePosition,
    PlayerMonthlyRanking,
    PlayerPointsEntry,
    PlayerProfile,
    PlayerSearchResult,
)
from application.domain.models.player_registration import PlayedResult
from application.domain.models.public_customization import (
    FAVORITE_CARDS,
    FavoriteCard,
    FavoriteDecklist,
    Prestige,
    PublicCustomization,
    PublicEquipped,
)
from application.domain.models.ranking_entry import PlayerStanding, RankingEntry
from application.domain.models.user import User
from infrastructure.repositories.achievements_repository import AchievementsRepository
from infrastructure.repositories.customization_repository import CustomizationRepository
from infrastructure.repositories.players_repository import PlayersRepository
from infrastructure.repositories.registrations_repository import RegistrationsRepository
from infrastructure.repositories.saved_decklists_repository import SavedDecklistsRepository
from utils.exceptions.common_exceptions import NotFoundException

logger = logging.getLogger(__name__)

# How many places the ranking answers with. A leaderboard is read from the
# top: nobody scrolls to the four hundredth place, and paging a table that
# changes only when a tournament is closed would cost more than it returns.
RANKING_SIZE = 100

# How many tournaments a public profile lists. Capped for the same reason the
# ranking is: a profile is read from the top, and somebody who plays every
# weekend would otherwise hand every visitor years of rows.
PROFILE_HISTORY_SIZE = 50

# How many hits the search answers with. It feeds a dropdown under the
# magnifier in the navbar, and a dropdown nobody scrolls: whoever typed sees
# the ten most likely people and refines the text instead of paging.
PLAYER_SEARCH_SIZE = 10


def _overall_position(positions: list[PlayerGamePosition]) -> Optional[int]:
    """Pick the overall place out of the slices of the ranking.

    The profile answers one position and a list of them, and the single one is
    taken from the list instead of being read again: two reads could not
    disagree about a number, but they would be two round trips for one fact,
    and the day the overall slice stops being computed the same way the field
    would quietly keep the old answer.

    Args:
        positions (list[PlayerGamePosition]): slices the player appears in
    Returns:
        Optional[int]: the overall position, or None when the player has not
            scored anywhere
    """
    return next(
        (slice_.position for slice_ in positions if slice_.game is None), None
    )


def _to_points_over_time(results: list[PlayedResult]) -> list[PlayerPointsEntry]:
    """Turn what each tournament paid into the curve of the score.

    The running total is accumulated here and not by the database, because the
    rows arrive in the one order that makes it meaningful and summing them is
    a single pass: a window function would be a second way of saying the same
    thing. The results come oldest first, so each entry carries everything the
    player had earned by the end of that afternoon.

    Args:
        results (list[PlayedResult]): tournaments played, oldest first
    Returns:
        list[PlayerPointsEntry]: one entry per tournament, in the same order,
            empty for a player who never played
    """
    series = []
    total = 0

    for result in results:
        total += result.points_awarded
        series.append(
            PlayerPointsEntry(
                date=result.starts_at.date(),
                points=result.points_awarded,
                total=total,
            )
        )

    return series


class PlayersService:
    """Player service class"""

    def __init__(
        self,
        repo: Optional[PlayersRepository] = None,
        registrations_repo: Optional[RegistrationsRepository] = None,
        achievements_repo: Optional[AchievementsRepository] = None,
        customization_repo: Optional[CustomizationRepository] = None,
        decklists_repo: Optional[SavedDecklistsRepository] = None,
    ):
        self._repo = repo or PlayersRepository()
        self._registrations_repo = registrations_repo or RegistrationsRepository()
        self._achievements_repo = achievements_repo or AchievementsRepository()
        self._customization_repo = customization_repo or CustomizationRepository()
        self._decklists_repo = decklists_repo or SavedDecklistsRepository()

    def list_ranking(
        self, *, game: Optional[CardGame] = None, state: Optional[str] = None
    ) -> list[RankingEntry]:
        """List the players who scored, best first

        Open to anyone: the ranking is part of what the platform shows a
        visitor deciding whether to play here.

        A game or a state narrows it to what was won there, and the overall
        ranking is the same query with neither filter: one source for every
        version of the table, so "1st at Magic" and "1st overall" can never be
        computed two different ways.

        Args:
            game (Optional[CardGame]): count only tournaments of this game
            state (Optional[str]): count only tournaments hosted in this state
        Returns:
            list[RankingEntry]: top of the ranking, empty while nobody scored
        """
        return self._repo.list_ranking(limit=RANKING_SIZE, game=game, state=state)

    def get_standing(self, user: User) -> PlayerStanding:
        """Read the standing of the logged-in player

        Args:
            user (User): logged-in user
        Returns:
            PlayerStanding: score, record and position
        Raises:
            NotFoundException: the account has no player profile, which is
                the case for an organizer and for anyone who never signed up
        """
        player = self._repo.get_by_user_id(user_id=user.id)

        if not player:
            raise NotFoundException("Player profile not found.")

        return PlayerStanding(
            player_id=player.id,
            name=player.name,
            # The denormalized totals on the player row, not a sum over the
            # registrations: this is the screen the navbar reads on every
            # page, and the closing transaction is what keeps them true.
            score=player.score,
            wins=player.wins,
            coins=player.coins,
            # None while the player has not scored: the ranking only lists
            # who has points, so there is no place to report yet.
            position=self._repo.get_position(player_id=player.id),
        )

    def get_public_profile(self, player_id: int) -> PlayerProfile:
        """Read the public profile of a player, with what they have played

        Open to anyone: it is the page a visitor lands on from the ranking.
        Everything a login would add — the e-mail and the phone copied from
        the account, and the coin balance — stays out, which is why this
        answers a `PlayerProfile` and not the player row.

        The history is the same read the player gets of their own
        registrations, narrowed to finished tournaments they really played and
        capped at `PROFILE_HISTORY_SIZE`. The counters and the points curve
        are built from a second, uncapped read of the very same registrations,
        so the header cannot describe a different set of afternoons than the
        list below it.

        Args:
            player_id (int): player id, as the ranking reports it
        Returns:
            PlayerProfile: the player, their standing in every slice of the
                ranking, what they have played and what they have earned, with
                empty lists and zeroed counters when they never played
        Raises:
            NotFoundException: there is no player with this id
        """
        player = self._repo.get_by_id(player_id=player_id)

        if not player:
            raise NotFoundException("Player not found.")

        # Every slice of the ranking the player is in, read through the query
        # the ranking itself uses: the overall place and one per game they
        # have points in. Empty for somebody on zero.
        positions = self._repo.list_positions(player_id=player.id)

        # Every tournament they played, oldest first. The counters and the
        # curve are three answers to one read, instead of three statements
        # free to count three different things.
        results = self._registrations_repo.list_played_results_by_player(
            player_id=player.id
        )

        return PlayerProfile(
            player_id=player.id,
            name=player.name,
            # The denormalized totals on the player row, the same numbers
            # `/players/me` reports, so a player and a visitor never read two
            # different scores for the same person.
            score=player.score,
            wins=player.wins,
            # None while the player has not scored: the ranking only lists
            # who has points, so there is no place to report yet.
            position=_overall_position(positions),
            positions=positions,
            tournaments_played=len(results),
            # The rule is on the result and not spelled out here: a podium is
            # the top three of a tournament, wherever the question is asked.
            podiums=sum(1 for result in results if result.is_podium()),
            points_over_time=_to_points_over_time(results),
            monthly_ranking=self._monthly_ranking(player.id, positions),
            # Read from the table, which has no rows for anybody yet. An empty
            # list is the answer, and a profile that made one up would be
            # claiming something the player never did.
            achievements=self._achievements_repo.list_by_player(player_id=player.id),
            history=self._registrations_repo.list_played_by_player(
                player_id=player.id, limit=PROFILE_HISTORY_SIZE
            ),
            customization=self._public_customization(
                player.id,
                prestige=Prestige.of(
                    tournaments_played=len(results),
                    podiums=sum(1 for result in results if result.is_podium()),
                    wins=player.wins,
                ),
            ),
        )

    def _public_customization(
        self, player_id: int, *, prestige: Prestige
    ) -> Optional[PublicCustomization]:
        """How a visitor sees the page of a player

        Only what is equipped comes, and only the sections the player left visible. The
        favorite decklist comes as its name, its size and a few cards, and only when its
        section is visible: the whole list is never public.

        Args:
            player_id (int): player id
            prestige (Prestige): the level, worked out from the counters of the profile
        Returns:
            Optional[PublicCustomization]: None when the player never saved a customization
        """
        saved = self._customization_repo.get_customization(player_id)

        if saved is None:
            return None

        showcases = [entry for entry in saved.showcases if entry.visible]
        slots = {
            "background": saved.background_id,
            "border": saved.border_id,
            "frame": saved.frame_id,
            "title": saved.title_id,
        }
        ids = [slot for slot in (*slots.values(), *saved.emblem_ids) if slot is not None]
        # An equipped item that is no longer active is not among the possessions found.
        owned = {}

        if ids:
            owned = {
                item.id: item for item in self._customization_repo.find_owned(player_id, ids)
            }

        favorite = None

        if saved.favorite_decklist_id and any(
            entry.key == ShowcaseKey.DECKLIST for entry in showcases
        ):
            favorite = self._favorite_decklist(saved.favorite_decklist_id, player_id)

        return PublicCustomization(
            bio=saved.bio,
            has_avatar=saved.avatar_ext is not None,
            avatar_version=int(saved.updated_at.timestamp() * 1000) if saved.updated_at else 0,
            equipped=PublicEquipped(
                **{slot: owned.get(item_id) for slot, item_id in slots.items()},
                emblems=[owned[item_id] for item_id in saved.emblem_ids if item_id in owned],
            ),
            dim_percent=saved.dim_percent,
            motion=saved.motion,
            accent=saved.accent,
            showcases=showcases,
            favorite_decklist=favorite,
            prestige=prestige,
        )

    def _favorite_decklist(self, decklist_id: int, player_id: int) -> Optional[FavoriteDecklist]:
        """The decklist a player shows, cut down to what the public may see.

        Args:
            decklist_id (int): the saved decklist
            player_id (int): its owner
        Returns:
            Optional[FavoriteDecklist]: None when it is gone or is not the player's
        """
        decklist = self._decklists_repo.get(decklist_id, player_id)

        if decklist is None:
            return None

        return FavoriteDecklist(
            id=decklist.id,
            name=decklist.name,
            game=decklist.game,
            card_count=sum(card.qty for card in decklist.cards),
            cards=[
                FavoriteCard(id=card.api_id, name=card.name)
                for card in decklist.cards[:FAVORITE_CARDS]
            ],
        )

    def _monthly_ranking(
        self, player_id: int, positions: list[PlayerGamePosition]
    ) -> PlayerMonthlyRanking:
        """Read the month-by-month standing, one statement per slice

        The slices are the positions already read for the profile: the
        overall one and every game the player has points in. A game they never
        scored at is not asked, and is not in the answer.

        Args:
            player_id (int): player id
            positions (list[PlayerGamePosition]): slices the player is in
        Returns:
            PlayerMonthlyRanking: the overall series and one per game, both
                empty for somebody on zero
        """
        series = {
            slice_.game: self._repo.list_monthly_ranking(
                player_id=player_id, game=slice_.game
            )
            for slice_ in positions
        }

        return PlayerMonthlyRanking(all=series.pop(None, []), games=series)

    def search_by_name(self, term: str) -> list[PlayerSearchResult]:
        """Find players by a piece of their name, best scored first

        Open to anyone, like the ranking and the profile it leads to: it is
        how a visitor gets from a name they heard at the store to the page
        about that person.

        The minimum length is enforced before this, by the request schema: one
        letter would match most of the platform, and a cap of ten would then
        answer ten arbitrary people instead of the right ones.

        Args:
            term (str): text typed in the search box
        Returns:
            list[PlayerSearchResult]: players found, capped at
                `PLAYER_SEARCH_SIZE`, empty when nobody matches
        """
        return self._repo.search_by_name(term=term, limit=PLAYER_SEARCH_SIZE)
