"""
@module: player repositories
"""

import logging
from typing import Optional

from application.domain.enums.card_game import CardGame
from application.domain.models.player import Player
from application.domain.models.player_profile import (
    PlayerGamePosition,
    PlayerMonthEntry,
    PlayerSearchResult,
)
from application.domain.models.user import User
from application.domain.models.ranking_entry import RankingEntry
from infrastructure.db.queries.player_queries import (
    GET_PLAYER_POSITION,
    LIST_MONTHLY_RANKING,
    LIST_RANKING,
    SEARCH_PLAYERS_BY_NAME,
    UPDATE_PLAYER_NAME,
    CREATE_PLAYER,
    GET_PLAYER_BY_ID,
    GET_PLAYER_BY_ID_ANY_STATE,
    GET_PLAYER_BY_USER,
    PLAYER_EXISTS_BY_USER,
)
from utils.exceptions.common_exceptions import RepositoryException
from utils.sql_db_utils import DbUtils

logger = logging.getLogger(__name__)


def _escape_like(term: str) -> str:
    """Make the typed text literal inside a LIKE pattern.

    A name is free text, and `%` and `_` are wildcards in LIKE: without this,
    somebody typing a single `%` would match every player on the platform and
    the minimum length guarding the search would mean nothing. The backslash
    goes first, or it would escape the escapes added after it.

    Args:
        term (str): text as it was typed
    Returns:
        str: text with the three LIKE metacharacters escaped
    """
    for character in ("\\", "%", "_"):
        term = term.replace(character, "\\" + character)

    return term


class PlayersRepository:
    """Players repositories class"""

    def __init__(self, connection: Optional[DbUtils] = None):
        self._conn = connection or DbUtils.connect()

    def exists_by_user_id(self, user_id: int) -> bool:
        """Whether a user already has a player profile

        Args:
            user_id (int): user id
        Returns:
            bool: True when the user plays, False otherwise
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(PLAYER_EXISTS_BY_USER, {"user_id": user_id})
                return cur.fetchone() is not None
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(f"Error while searching player by user: {exc}") from exc

    def get_by_user_id(self, user_id: int) -> Optional[Player]:
        """Get the player profile of a user

        Args:
            user_id (int): user id
        Returns:
            Optional[Player]: player, or None when the user has no profile
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(GET_PLAYER_BY_USER, {"user_id": user_id})
                row = cur.fetchone()

                return Player.model_validate(row) if row else None
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(f"Error while searching player by user: {exc}") from exc

    def get_by_id(self, player_id: int) -> Optional[Player]:
        """Get a player by id, for the profile anyone can open

        The query brings only the public columns, so the player it builds
        carries no e-mail, no phone and no balance at all: what is never read
        cannot be published by accident.

        Args:
            player_id (int): player id
        Returns:
            Optional[Player]: player, or None when there is no such player
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(GET_PLAYER_BY_ID, {"id": player_id})
                row = cur.fetchone()

                return Player.model_validate(row) if row else None
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(f"Error while searching player by id: {exc}") from exc

    def get_by_id_any_state(self, player_id: int) -> Optional[Player]:
        """Get a player by id even when the account was deleted

        Only for the organizer following store credit to a player who left: the row is
        anonymized, so it carries no e-mail, no phone and no name that identifies anyone.
        Anything public reads through `get_by_id`, which hides the deleted.

        Args:
            player_id (int): player id
        Returns:
            Optional[Player]: player, or None when there is no such player
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(GET_PLAYER_BY_ID_ANY_STATE, {"id": player_id})
                row = cur.fetchone()

                return Player.model_validate(row) if row else None
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(f"Error while searching player by id: {exc}") from exc

    def update_name(self, player_id: int, name: str) -> None:
        """Rename a player, inside the open transaction (the caller ends it)

        Args:
            player_id (int): player id
            name (str): new display name
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(UPDATE_PLAYER_NAME, {"id": player_id, "name": name})
        except Exception as exc:
            self._conn.rollback()
            logger.error(exc)
            raise RepositoryException(f"Error while renaming player: {exc}") from exc

    def get_or_create_by_user(self, user: User) -> Player:
        """Get the player profile of a user, creating it on the first call

        Signing up for a tournament is what turns an account into a player, so
        there is no profile form: the contact data is copied from the account.

        Args:
            user (User): logged-in user
        Returns:
            Player: player profile of the user
        Raises:
            RepositoryException: when the query fails
        """
        existing = self.get_by_user_id(user_id=user.id)

        if existing:
            return existing

        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    CREATE_PLAYER,
                    {
                        "user_id": user.id,
                        "name": user.name,
                        "email": user.email,
                        "phone": user.phone,
                    },
                )
                player_id = cur.fetchone()["id"]
                self._conn.commit()

                logger.info("Player profile created for user %s.", user.id)

                return Player(
                    id=player_id,
                    user_id=user.id,
                    name=user.name,
                    email=user.email,
                    phone=user.phone,
                )
        except Exception as exc:
            self._conn.rollback()
            logger.error(exc)
            raise RepositoryException(f"Error while creating player: {exc}") from exc

    def list_ranking(
        self,
        limit: int,
        *,
        game: Optional[CardGame] = None,
        state: Optional[str] = None,
    ) -> list[RankingEntry]:
        """Read the public ranking, best first

        The totals are summed from what each registration was awarded, so a
        game or a state is a filter on the tournaments behind those awards.
        With neither filter the very same sum answers the overall ranking,
        which is what keeps the screens from disagreeing.

        Args:
            limit (int): how many places to read
            game (Optional[CardGame]): count only tournaments of this game
            state (Optional[str]): count only tournaments hosted by a store in
                this state, as the two-letter UF of its address
        Returns:
            list[RankingEntry]: players who scored, in order
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    LIST_RANKING,
                    {
                        "limit": limit,
                        # The enum is passed as its value, because the column
                        # holds the string and psycopg2 would otherwise send
                        # the Python repr of a StrEnum member.
                        "game": game.value if game else None,
                        "state": state,
                    },
                )

                return [RankingEntry.model_validate(row) for row in cur.fetchall()]
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(f"Error while listing the ranking: {exc}") from exc

    def search_by_name(self, term: str, limit: int) -> list[PlayerSearchResult]:
        """Find players whose name contains this text, best scored first

        The match ignores case, and a player who never scored is part of the
        answer with no position: the search box is the only way to reach their
        profile, so hiding them would hide everybody new.

        Args:
            term (str): text typed in the search box
            limit (int): how many hits to answer with at most
        Returns:
            list[PlayerSearchResult]: players found, empty when none match
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    SEARCH_PLAYERS_BY_NAME,
                    {
                        "pattern": f"%{_escape_like(term)}%",
                        "limit": limit,
                        # The position runs over the unfiltered totals, which
                        # is the one number a result row can show: a hit is a
                        # person, not a person inside a game or a state.
                        "game": None,
                        "state": None,
                    },
                )

                return [
                    PlayerSearchResult.model_validate(row) for row in cur.fetchall()
                ]
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(f"Error while searching players: {exc}") from exc

    def get_position(self, player_id: int, *, game: Optional[CardGame] = None) -> Optional[int]:
        """Where a player stands in the ranking, overall or inside one game

        Counted over the same source as the listing, through the same
        statement: with no game it is the overall position the player reads on
        their own screen, and with one it is the position the table shows when
        a visitor filters it by that game. One query answers both, which is
        what keeps "1st at Magic" from being computed two ways.

        Args:
            player_id (int): player id
            game (Optional[CardGame]): count only tournaments of this game
        Returns:
            Optional[int]: position, or None when the player has not scored in
                that slice of the ranking
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    GET_PLAYER_POSITION,
                    {
                        "player_id": player_id,
                        # The enum travels as its value, because the column
                        # holds the string and psycopg2 would otherwise send
                        # the Python repr of a StrEnum member.
                        "game": game.value if game else None,
                        "state": None,
                    },
                )
                row = cur.fetchone()

                return row["position"] if row else None
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(f"Error while reading the position: {exc}") from exc

    def list_monthly_ranking(
        self, player_id: int, *, game: Optional[CardGame] = None
    ) -> list[PlayerMonthEntry]:
        """Where a player stood at the end of every month, in one slice

        One statement for the whole series: the ranking itself, cut at the end
        of each month, from the first month the player scored in up to the
        current one, the months without a tournament included.

        Args:
            player_id (int): player id
            game (Optional[CardGame]): count only tournaments of this game
        Returns:
            list[PlayerMonthEntry]: oldest month first, empty when the player
                has not scored in that slice
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    LIST_MONTHLY_RANKING,
                    {
                        "player_id": player_id,
                        "game": game.value if game else None,
                        # No state: the chart is about the player, wherever
                        # they played.
                        "state": None,
                    },
                )

                return [PlayerMonthEntry.model_validate(row) for row in cur.fetchall()]
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(
                f"Error while reading the monthly ranking: {exc}"
            ) from exc

    def list_positions(self, player_id: int) -> list[PlayerGamePosition]:
        """Every slice of the ranking a player appears in, overall first

        The profile prints "Geral #38, Yu-Gi-Oh! #12, Pokémon #77", and each
        of those numbers is the position the ranking shows with that filter
        on. They are read by asking the ranking itself, once per slice,
        instead of by a statement that would group the totals by game: the
        filtered table and the profile then cannot disagree, because there is
        only one way to count.

        Which games the player scored in is not asked separately. Every game
        is tried and the ranking answers nothing for the ones they have no
        points in — the same HAVING that keeps a player on zero out of the
        table keeps them out of this list, so a Magic-only player is listed
        under Magic and nowhere else.

        Args:
            player_id (int): player id
        Returns:
            list[PlayerGamePosition]: the overall position first, then one per
                game the player has points in, empty for somebody on zero
        Raises:
            RepositoryException: when a query fails
        """
        slices = [None, *CardGame]
        positions = []

        for game in slices:
            position = self.get_position(player_id=player_id, game=game)

            if position is not None:
                positions.append(PlayerGamePosition(game=game, position=position))

        return positions
