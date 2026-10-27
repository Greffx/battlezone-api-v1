"""
@module: saved decklists service class
"""

import logging
from typing import Optional

from application.domain.enums.card_game import CardGame
from application.domain.models.decklist import DecklistCard
from application.domain.models.player import Player
from application.domain.models.saved_decklist import SavedDecklist, SavedDecklistSummary
from application.domain.models.user import User
from application.interfaces.task_scheduler import TaskScheduler
from application.services.card_images_service import CardImagesService
from application.services.organizers_service import OrganizersService
from application.services.registrations_service import require_game_sections
from infrastructure.repositories.players_repository import PlayersRepository
from infrastructure.repositories.saved_decklists_repository import SavedDecklistsRepository
from utils.datetime_utils import now, now_ms
from utils.exceptions.common_exceptions import (
    ConflictException,
    DuplicateRecordException,
    ForbiddenException,
    NotFoundException,
)

logger = logging.getLogger(__name__)

# Stable identifiers of the two refusals the screen tells apart.
DECKLIST_NAME_TAKEN_REASON = "decklist_name_taken"
DECKLIST_LIMIT_REACHED_REASON = "decklist_limit_reached"

# shortcut: a flat sanity ceiling per player, not a product rule; it becomes a
# limit of the plan if anybody ever needs more.
MAX_SAVED_DECKLISTS = 50

# Appended to the name of the copy, in the language of the screens.
COPY_SUFFIX = " (cópia)"
MAX_NAME_LENGTH = 60


def copy_name(name: str, taken: set[str]) -> str:
    """The first name of a copy that no list of the game holds yet.

    "<name> (cópia)", then "<name> (cópia 2)", "(cópia 3)"…, the name cut so
    the suffix always fits in the 60 characters of the column.

    Args:
        name (str): name of the list being copied
        taken (set[str]): names of the lists of the player in that game
    Returns:
        str: the name of the copy
    """
    number = 1

    while True:
        suffix = COPY_SUFFIX if number == 1 else f" (cópia {number})"
        candidate = name[: MAX_NAME_LENGTH - len(suffix)].rstrip() + suffix

        if candidate not in taken:
            return candidate

        number += 1


class SavedDecklistsService:
    """Saved decklists service class

    The decklists a player keeps per game, outside any tournament. They follow
    the rules of the decklist of a registration (sections per game, picture
    addresses, which of two saves wins) except the minimum of the Main, which
    only sending a registration list requires. Using one in a registration is
    the screen copying its cards, so nothing here touches a registration.
    """

    def __init__(
        self,
        repo: Optional[SavedDecklistsRepository] = None,
        *,
        players_repo: Optional[PlayersRepository] = None,
        organizers_service: Optional[OrganizersService] = None,
        card_images_service: Optional[CardImagesService] = None,
    ):
        self._repo = repo or SavedDecklistsRepository()
        self._players_repo = players_repo or PlayersRepository()
        self._organizers_service = organizers_service or OrganizersService()
        self._card_images_service = card_images_service or CardImagesService()

    def list_my_decklists(
        self, user: User, *, game: Optional[CardGame] = None
    ) -> list[SavedDecklistSummary]:
        """List the decklists of the logged-in player, latest change first

        Args:
            user (User): logged-in user
            game (Optional[CardGame]): only the lists of this game
        Returns:
            list[SavedDecklistSummary]: summaries, empty when there are none
        Raises:
            ForbiddenException: the account is an organizer
        """
        player = self._player(user, create=False)

        if not player:
            return []

        return [
            decklist.summarize(
                self._card_images_service.localize_cards(decklist.game, decklist.cover())
            )
            for decklist in self._repo.list_by_player(player.id, game=game)
        ]

    def get_my_decklist(self, user: User, *, decklist_id: int) -> SavedDecklist:
        """Get a decklist of the logged-in player

        Args:
            user (User): logged-in user
            decklist_id (int): decklist id
        Returns:
            SavedDecklist: the decklist, with our picture addresses where stored
        Raises:
            ForbiddenException: the account is an organizer
            NotFoundException: no such decklist of this player
        """
        decklist = self._require_own(self._require_player(user), decklist_id)

        return self._card_images_service.localize(decklist.game, decklist)

    def create_my_decklist(self, user: User, *, name: str, game: CardGame) -> SavedDecklist:
        """Create an empty decklist for the logged-in player

        The player profile is created here when the account has none yet, the
        way a first registration does.

        Args:
            user (User): logged-in user
            name (str): name, already trimmed
            game (CardGame): game of the decklist, fixed from now on
        Returns:
            SavedDecklist: the decklist created
        Raises:
            ForbiddenException: the account is an organizer
            ConflictException: the player has a list of this game with this
                name (reason `decklist_name_taken`) or already keeps the
                most decklists allowed (reason `decklist_limit_reached`)
        """
        player = self._player(user, create=True)

        return self._create(SavedDecklist(player_id=player.id, game=game, name=name))

    def duplicate_my_decklist(self, user: User, *, decklist_id: int) -> SavedDecklist:
        """Copy a decklist of the logged-in player under "<name> (cópia)"

        Copied again, the next free one: "(cópia 2)", "(cópia 3)". The name is
        taken only by a copy made at the same instant (409).

        Args:
            user (User): logged-in user
            decklist_id (int): decklist to copy
        Returns:
            SavedDecklist: the copy
        Raises:
            ForbiddenException: the account is an organizer
            NotFoundException: no such decklist of this player
            ConflictException: see create_my_decklist
        """
        source = self._require_own(self._require_player(user), decklist_id)
        taken = {
            decklist.name
            for decklist in self._repo.list_by_player(source.player_id, game=source.game)
        }

        copy = self._create(
            SavedDecklist(
                player_id=source.player_id,
                game=source.game,
                name=copy_name(source.name, taken),
                cards=source.cards,
            )
        )

        return self._card_images_service.localize(copy.game, copy)

    def save_my_decklist(
        self,
        user: User,
        *,
        decklist_id: int,
        cards: Optional[list[DecklistCard]] = None,
        name: Optional[str] = None,
        saved_at: Optional[int] = None,
        tasks: Optional[TaskScheduler] = None,
    ) -> SavedDecklist:
        """Save the cards and the name of a decklist of the logged-in player

        A save whose `saved_at` is not newer than the stored one writes nothing
        and answers the stored list (see StampedCards.takes_draft). The game
        never changes. The pictures of the cards are downloaded after the
        response.

        Args:
            user (User): logged-in user
            decklist_id (int): decklist id
            cards (Optional[list[DecklistCard]]): the whole list; None keeps it
            name (Optional[str]): new name, already trimmed; None keeps it
            saved_at (Optional[int]): browser clock of the change, in ms
            tasks (Optional[TaskScheduler]): queue that downloads the pictures
        Returns:
            SavedDecklist: decklist as stored
        Raises:
            ForbiddenException: the account is an organizer
            NotFoundException: no such decklist of this player
            UnprocessableException: a card sits in a section the game has not
            ConflictException: another list of the game has this name (reason
                `decklist_name_taken`)
        """
        player = self._require_player(user)

        try:
            stored = self._repo.get(decklist_id, player.id, lock=True)

            if not stored:
                raise NotFoundException("Decklist not found.")

            if cards is not None:
                cards = self._card_images_service.restore(stored.game, cards)
                require_game_sections(stored.game, (card.section for card in cards))

            if (cards is None and name is None) or not stored.takes_draft(saved_at, now_ms()):
                logger.info(
                    "Nothing written to saved decklist %s (%s, stored %s).",
                    stored.id,
                    saved_at,
                    stored.client_saved_at,
                )
                return self._card_images_service.localize(stored.game, stored)

            logger.info("Saving saved decklist %s.", stored.id)
            saved = self._write_name(
                self._repo.update,
                stored.model_copy(
                    update={
                        "cards": stored.cards if cards is None else cards,
                        "name": stored.name if name is None else name,
                        "client_saved_at": saved_at,
                        "updated_at": now(),
                    }
                ),
            )
        finally:
            # A refusal that wrote nothing still holds the lock.
            self._repo.release()

        if cards is not None and tasks is not None:
            # After the response: the save never waits on, nor fails by, a picture.
            tasks.add_task(
                self._card_images_service.download_missing,
                saved.game,
                [card.api_id for card in saved.cards],
            )

        return self._card_images_service.localize(saved.game, saved)

    def delete_my_decklist(self, user: User, *, decklist_id: int) -> None:
        """Delete a decklist of the logged-in player

        Args:
            user (User): logged-in user
            decklist_id (int): decklist id
        Raises:
            ForbiddenException: the account is an organizer
            NotFoundException: no such decklist of this player
        """
        player = self._require_player(user)

        logger.info("Deleting saved decklist %s.", decklist_id)

        if not self._repo.delete(decklist_id, player.id):
            raise NotFoundException("Decklist not found.")

    def _create(self, decklist: SavedDecklist) -> SavedDecklist:
        """Insert a decklist, within the ceiling per player.

        Args:
            decklist (SavedDecklist): decklist to insert, without dates
        Returns:
            SavedDecklist: decklist as stored
        Raises:
            ConflictException: see create_my_decklist
        """
        # shortcut: counted before the insert, so two creates at the same
        # instant can pass 50 by one; lock the player row if that ever matters.
        if self._repo.count_by_player(decklist.player_id) >= MAX_SAVED_DECKLISTS:
            raise ConflictException(
                f"A player keeps at most {MAX_SAVED_DECKLISTS} decklists.",
                reason=DECKLIST_LIMIT_REACHED_REASON,
            )

        reference = now()
        logger.info("Creating saved decklist of player %s.", decklist.player_id)

        return self._write_name(
            self._repo.create,
            decklist.model_copy(update={"created_at": reference, "updated_at": reference}),
        )

    @staticmethod
    def _write_name(write, decklist: SavedDecklist) -> SavedDecklist:
        """Run a write that may break the unique name, turning that into a 409.

        Args:
            write (Callable[[SavedDecklist], SavedDecklist]): create or update
            decklist (SavedDecklist): decklist to write
        Returns:
            SavedDecklist: decklist as stored
        Raises:
            ConflictException: the name is taken (reason `decklist_name_taken`)
        """
        try:
            return write(decklist)
        except DuplicateRecordException as exc:
            raise ConflictException(
                "You already have a decklist of this game with this name.",
                reason=DECKLIST_NAME_TAKEN_REASON,
            ) from exc

    def _require_own(self, player: Player, decklist_id: int) -> SavedDecklist:
        """A decklist of the player, refusing the lists of anybody else.

        Args:
            player (Player): player profile of the logged-in user
            decklist_id (int): decklist id
        Returns:
            SavedDecklist: the decklist
        Raises:
            NotFoundException: no such decklist of this player
        """
        decklist = self._repo.get(decklist_id, player.id)

        if not decklist:
            raise NotFoundException("Decklist not found.")

        return decklist

    def _require_player(self, user: User) -> Player:
        """The player profile of the logged-in user, which a list by id needs.

        Args:
            user (User): logged-in user
        Returns:
            Player: player profile
        Raises:
            ForbiddenException: the account is an organizer
            NotFoundException: the account has no player profile, so no list
        """
        player = self._player(user, create=False)

        if not player:
            raise NotFoundException("Decklist not found.")

        return player

    def _player(self, user: User, *, create: bool) -> Optional[Player]:
        """The player profile of the logged-in user.

        Args:
            user (User): logged-in user
            create (bool): whether to create the profile when there is none
        Returns:
            Optional[Player]: player profile, None when there is none and
                `create` is False
        Raises:
            ForbiddenException: the account is an organizer, and the two
                profiles are mutually exclusive
        """
        # Asked before get_or_create_by_user, which would hand the organizer
        # the very player profile that keeps the two roles apart.
        if self._organizers_service.get_profile(user=user):
            raise ForbiddenException("An organizer account has no player decklists.")

        if create:
            return self._players_repo.get_or_create_by_user(user=user)

        return self._players_repo.get_by_user_id(user_id=user.id)
