"""
@module: test_saved_decklists_service
"""

from datetime import datetime
from unittest import TestCase
from unittest.mock import MagicMock, patch

from application.domain.enums.card_game import CardGame
from application.domain.enums.decklist_section import DecklistSection
from application.domain.models.decklist import DecklistCard
from application.domain.models.organizer import Organizer
from application.domain.models.player import Player
from application.domain.models.saved_decklist import SavedDecklist
from application.domain.models.user import User
from application.services.saved_decklists_service import (
    SavedDecklistsService,
    copy_name,
)
from utils.exceptions.common_exceptions import (
    ConflictException,
    DuplicateRecordException,
    ForbiddenException,
    NotFoundException,
    UnprocessableException,
)

MODULE = "application.services.saved_decklists_service"
NOW = datetime(2099, 10, 1, 12)
NOW_MS = 4_000_000_000_000

USER = User(id=1, name="Gilson", email="gilson@email.com", phone="5551999", status=True)
PLAYER = Player(id=40, user_id=1, name="Gilson")


def _card(api_id: str, section: DecklistSection = DecklistSection.MAIN, qty: int = 1):
    """A card of a list."""
    return DecklistCard(
        api_id=api_id,
        name=f"Card {api_id}",
        image_url=f"https://images.ygoprodeck.com/{api_id}.jpg",
        section=section,
        qty=qty,
    )


def _decklist(**overrides) -> SavedDecklist:
    """A decklist as the repository answers it."""
    data = {
        "id": 7,
        "player_id": 40,
        "game": CardGame.YUGIOH,
        "name": "Dragões",
        "cards": [_card("1")],
        "created_at": NOW,
        "updated_at": NOW,
    }
    data.update(overrides)
    return SavedDecklist(**data)


class TestSavedDecklistsService(TestCase):
    """Test class for SavedDecklistsService"""

    def setUp(self):
        self.repo = MagicMock()
        self.players_repo = MagicMock()
        self.organizers_service = MagicMock()
        self.card_images = MagicMock()

        self.organizers_service.get_profile.return_value = None
        self.players_repo.get_by_user_id.return_value = PLAYER
        self.players_repo.get_or_create_by_user.return_value = PLAYER
        self.repo.count_by_player.return_value = 0
        # Pictures stay on the address of the API unless a test says otherwise.
        self.card_images.localize.side_effect = lambda game, decklist: decklist
        self.card_images.localize_cards.side_effect = lambda game, cards: cards
        self.card_images.restore.side_effect = lambda game, cards: cards

        self.sut = SavedDecklistsService(
            self.repo,
            players_repo=self.players_repo,
            organizers_service=self.organizers_service,
            card_images_service=self.card_images,
        )

        for target, value in (("now", NOW), ("now_ms", NOW_MS)):
            patcher = patch(f"{MODULE}.{target}", return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    # --- the player -------------------------------------------------------

    def test_every_operation_refuses_an_organizer(self):
        """An organizer account is refused with 403 before anything is read"""
        self.organizers_service.get_profile.return_value = MagicMock(spec=Organizer)

        for call in (
            lambda: self.sut.list_my_decklists(USER),
            lambda: self.sut.create_my_decklist(USER, name="A", game=CardGame.MAGIC),
            lambda: self.sut.get_my_decklist(USER, decklist_id=7),
            lambda: self.sut.save_my_decklist(USER, decklist_id=7, name="A"),
            lambda: self.sut.duplicate_my_decklist(USER, decklist_id=7),
            lambda: self.sut.delete_my_decklist(USER, decklist_id=7),
        ):
            with self.assertRaises(ForbiddenException):
                call()

        self.players_repo.get_or_create_by_user.assert_not_called()
        self.repo.get.assert_not_called()

    def test_an_account_with_no_player_profile(self):
        """No profile yet: the list is empty, a list by id is not found, and
        creating one makes the profile the way a first registration does"""
        self.players_repo.get_by_user_id.return_value = None
        self.repo.create.return_value = _decklist(cards=[])

        self.assertEqual(self.sut.list_my_decklists(USER), [])

        for call in (
            lambda: self.sut.get_my_decklist(USER, decklist_id=7),
            lambda: self.sut.save_my_decklist(USER, decklist_id=7, name="A"),
            lambda: self.sut.duplicate_my_decklist(USER, decklist_id=7),
            lambda: self.sut.delete_my_decklist(USER, decklist_id=7),
        ):
            with self.assertRaises(NotFoundException):
                call()

        self.sut.create_my_decklist(USER, name="A", game=CardGame.MAGIC)
        self.players_repo.get_or_create_by_user.assert_called_once_with(user=USER)

    # --- ownership --------------------------------------------------------

    def test_a_list_of_another_player_is_not_found(self):
        """Every read and write asks for the id with the player of the account,
        and the repository finding nothing is a 404"""
        self.repo.get.return_value = None
        self.repo.delete.return_value = False

        for call in (
            lambda: self.sut.get_my_decklist(USER, decklist_id=99),
            lambda: self.sut.save_my_decklist(USER, decklist_id=99, name="A"),
            lambda: self.sut.duplicate_my_decklist(USER, decklist_id=99),
            lambda: self.sut.delete_my_decklist(USER, decklist_id=99),
        ):
            with self.assertRaises(NotFoundException):
                call()

        for call in self.repo.get.call_args_list:
            self.assertEqual(call.args, (99, PLAYER.id))
        self.repo.delete.assert_called_once_with(99, PLAYER.id)
        self.repo.update.assert_not_called()
        self.repo.create.assert_not_called()

    # --- list ---------------------------------------------------------------

    def test_list_counts_each_section_and_localizes_only_the_cover(self):
        """The summary adds the copies per section, and only the cover cards
        go through the picture lookup"""
        cards = [
            _card("1", qty=3),
            _card("x", DecklistSection.EXTRA, qty=2),
            _card("2", qty=2),
            _card("s", DecklistSection.SIDE, qty=1),
            _card("3"),
            _card("4", qty=4),
        ]
        self.repo.list_by_player.return_value = [_decklist(cards=cards)]
        self.card_images.localize_cards.side_effect = lambda game, cards: [
            card.model_copy(update={"image_url": f"/cards/{game.value}/{card.api_id}/image"})
            for card in cards
        ]

        [summary] = self.sut.list_my_decklists(USER, game=CardGame.YUGIOH)

        self.repo.list_by_player.assert_called_once_with(PLAYER.id, game=CardGame.YUGIOH)
        self.assertEqual(
            (summary.main_count, summary.extra_count, summary.side_count), (10, 2, 1)
        )
        self.assertEqual(
            summary.cover,
            ["/cards/yugioh/1/image", "/cards/yugioh/2/image", "/cards/yugioh/3/image"],
        )
        self.card_images.localize_cards.assert_called_once()
        self.assertEqual(len(self.card_images.localize_cards.call_args.args[1]), 3)

    # --- create -------------------------------------------------------------

    def test_create_stamps_both_dates_and_starts_empty(self):
        """An empty list of the game, created and updated now"""
        self.repo.create.return_value = _decklist(cards=[])

        result = self.sut.create_my_decklist(USER, name="Dragões", game=CardGame.YUGIOH)

        written = self.repo.create.call_args.args[0]
        self.assertEqual(
            (written.player_id, written.game, written.name, written.cards),
            (PLAYER.id, CardGame.YUGIOH, "Dragões", []),
        )
        self.assertEqual((written.created_at, written.updated_at), (NOW, NOW))
        self.assertEqual(result, _decklist(cards=[]))

    def test_create_refuses_a_name_taken(self):
        """The unique name of the table becomes 409 decklist_name_taken"""
        self.repo.create.side_effect = DuplicateRecordException("taken")

        with self.assertRaises(ConflictException) as ctx:
            self.sut.create_my_decklist(USER, name="Dragões", game=CardGame.YUGIOH)

        self.assertEqual(ctx.exception.reason, "decklist_name_taken")
        self.assertEqual(ctx.exception.status_code, 409)

    def test_create_stops_at_the_ceiling(self):
        """The 50th list is created, the 51st is 409 decklist_limit_reached"""
        self.repo.create.return_value = _decklist()

        self.repo.count_by_player.return_value = 49
        self.sut.create_my_decklist(USER, name="A", game=CardGame.MAGIC)

        self.repo.count_by_player.return_value = 50
        with self.assertRaises(ConflictException) as ctx:
            self.sut.create_my_decklist(USER, name="B", game=CardGame.MAGIC)

        self.assertEqual(ctx.exception.reason, "decklist_limit_reached")
        self.repo.count_by_player.assert_called_with(PLAYER.id)
        self.assertEqual(self.repo.create.call_count, 1)

    # --- get ----------------------------------------------------------------

    def test_get_answers_the_list_localized(self):
        """The list is answered with our picture addresses where stored"""
        stored = _decklist()
        self.repo.get.return_value = stored
        self.card_images.localize.side_effect = None
        self.card_images.localize.return_value = "localized"

        self.assertEqual(self.sut.get_my_decklist(USER, decklist_id=7), "localized")
        self.card_images.localize.assert_called_once_with(CardGame.YUGIOH, stored)
        self.repo.get.assert_called_once_with(7, PLAYER.id)

    # --- duplicate ----------------------------------------------------------

    def test_duplicate_copies_cards_and_game_under_the_copy_name(self):
        """The copy is "<name> (cópia)" with the same game and cards"""
        cards = [_card("1", qty=3), _card("x", DecklistSection.EXTRA)]
        self.repo.get.return_value = _decklist(cards=cards, client_saved_at=123)
        self.repo.create.return_value = _decklist(id=8)

        self.sut.duplicate_my_decklist(USER, decklist_id=7)

        written = self.repo.create.call_args.args[0]
        self.assertEqual(written.name, "Dragões (cópia)")
        self.assertEqual((written.game, written.cards), (CardGame.YUGIOH, cards))
        self.assertIsNone(written.id)
        # A new list: the stamp of the browser that edited the source is not its own.
        self.assertIsNone(written.client_saved_at)
        self.assertEqual((written.created_at, written.updated_at), (NOW, NOW))

    def test_duplicate_cuts_a_long_name_so_the_suffix_fits(self):
        """A 60-character name is cut so the copy still has at most 60"""
        self.repo.get.return_value = _decklist(name="x" * 59 + "y")
        self.repo.create.return_value = _decklist(id=8)

        self.sut.duplicate_my_decklist(USER, decklist_id=7)

        name = self.repo.create.call_args.args[0].name
        self.assertEqual(name, "x" * 52 + " (cópia)")
        self.assertEqual(len(name), 60)

    def test_duplicate_answers_the_copy_localized(self):
        """The copy is answered with our picture addresses, like a read"""
        self.repo.get.return_value = _decklist()
        copy = _decklist(id=8)
        self.repo.create.return_value = copy
        self.card_images.localize.side_effect = None
        self.card_images.localize.return_value = "localized"

        self.assertEqual(self.sut.duplicate_my_decklist(USER, decklist_id=7), "localized")
        self.card_images.localize.assert_called_once_with(CardGame.YUGIOH, copy)

    def test_duplicating_again_numbers_the_copy(self):
        """With "(cópia)" taken the copy is "(cópia 2)", then "(cópia 3)",
        reading the names of the lists of that game"""
        self.repo.get.return_value = _decklist()
        self.repo.create.side_effect = lambda decklist: decklist
        self.repo.list_by_player.return_value = [
            _decklist(name="Dragões"),
            _decklist(name="Dragões (cópia)"),
            _decklist(name="Dragões (cópia 2)"),
        ]

        copy = self.sut.duplicate_my_decklist(USER, decklist_id=7)

        self.assertEqual(copy.name, "Dragões (cópia 3)")
        self.repo.list_by_player.assert_called_once_with(40, game=CardGame.YUGIOH)

    def test_duplicate_refusals(self):
        """The copy obeys the ceiling and the unique name too"""
        self.repo.get.return_value = _decklist()

        self.repo.count_by_player.return_value = 50
        with self.assertRaises(ConflictException) as ctx:
            self.sut.duplicate_my_decklist(USER, decklist_id=7)
        self.assertEqual(ctx.exception.reason, "decklist_limit_reached")

        self.repo.count_by_player.return_value = 3
        self.repo.create.side_effect = DuplicateRecordException("taken")
        with self.assertRaises(ConflictException) as ctx:
            self.sut.duplicate_my_decklist(USER, decklist_id=7)
        self.assertEqual(ctx.exception.reason, "decklist_name_taken")

    # --- save ---------------------------------------------------------------

    def test_save_writes_cards_name_and_stamp_under_the_lock(self):
        """The row is read locked, written with the new cards, name and stamp,
        the lock released, and the pictures queued for after the response"""
        self.repo.get.return_value = _decklist(client_saved_at=100)
        self.repo.update.return_value = _decklist(cards=[_card("9")])
        tasks = MagicMock()
        cards = [_card("9", qty=3)]

        self.sut.save_my_decklist(
            USER, decklist_id=7, cards=cards, name="Novo", saved_at=200, tasks=tasks
        )

        self.repo.get.assert_called_once_with(7, PLAYER.id, lock=True)
        written = self.repo.update.call_args.args[0]
        self.assertEqual(
            (written.id, written.cards, written.name, written.client_saved_at, written.updated_at),
            (7, cards, "Novo", 200, NOW),
        )
        self.card_images.restore.assert_called_once_with(CardGame.YUGIOH, cards)
        tasks.add_task.assert_called_once_with(
            self.card_images.download_missing, CardGame.YUGIOH, ["9"]
        )
        self.repo.release.assert_called_once()

    def test_save_never_changes_the_game(self):
        """The game written is the stored one, whatever the save carries"""
        self.repo.get.return_value = _decklist(game=CardGame.POKEMON)
        self.repo.update.return_value = _decklist(game=CardGame.POKEMON)

        self.sut.save_my_decklist(USER, decklist_id=7, cards=[_card("1")], name="A")

        self.assertEqual(self.repo.update.call_args.args[0].game, CardGame.POKEMON)

    def test_save_of_the_name_alone_keeps_the_cards(self):
        """A rename writes the stored cards back and queues no download"""
        stored = _decklist(cards=[_card("1"), _card("2")])
        self.repo.get.return_value = stored
        self.repo.update.return_value = stored
        tasks = MagicMock()

        self.sut.save_my_decklist(USER, decklist_id=7, name="Outro", tasks=tasks)

        written = self.repo.update.call_args.args[0]
        self.assertEqual((written.name, written.cards), ("Outro", stored.cards))
        tasks.add_task.assert_not_called()
        self.card_images.restore.assert_not_called()

    def test_save_of_the_cards_alone_keeps_the_name(self):
        """Cards with no name keep the stored name"""
        self.repo.get.return_value = _decklist()
        self.repo.update.return_value = _decklist()

        self.sut.save_my_decklist(USER, decklist_id=7, cards=[])

        written = self.repo.update.call_args.args[0]
        self.assertEqual((written.name, written.cards), ("Dragões", []))

    def test_save_with_nothing_to_change_writes_nothing(self):
        """No cards and no name: the stored list is answered as it is"""
        stored = _decklist()
        self.repo.get.return_value = stored

        self.assertEqual(self.sut.save_my_decklist(USER, decklist_id=7, saved_at=5), stored)
        self.repo.update.assert_not_called()
        self.repo.release.assert_called_once()

    def test_save_drops_an_older_draft(self):
        """A savedAt not newer than the stored one writes nothing, cards or name"""
        stored = _decklist(client_saved_at=NOW_MS - 10)
        self.repo.get.return_value = stored

        for saved_at in (NOW_MS - 10, NOW_MS - 11):
            with self.subTest(saved_at=saved_at):
                result = self.sut.save_my_decklist(
                    USER, decklist_id=7, cards=[], name="Velho", saved_at=saved_at
                )
                self.assertEqual(result, stored)

        self.repo.update.assert_not_called()

    def test_save_takes_a_newer_draft_and_one_without_stamp(self):
        """A newer savedAt, or none at all, is written"""
        self.repo.get.return_value = _decklist(client_saved_at=NOW_MS - 10)
        self.repo.update.return_value = _decklist()

        self.sut.save_my_decklist(USER, decklist_id=7, cards=[], saved_at=NOW_MS - 9)
        self.sut.save_my_decklist(USER, decklist_id=7, name="Sem carimbo")

        self.assertEqual(self.repo.update.call_count, 2)
        self.assertIsNone(self.repo.update.call_args.args[0].client_saved_at)

    def test_a_rename_between_two_saves_keeps_the_older_one_refused(self):
        """Cards at savedAt 2000, then only a name, then cards at 1999: the
        rename writes no stamp (the stored 2000 stays), and the 1999 save is
        dropped with the cards of 2000 kept"""
        first = [_card("1", qty=3)]
        self.repo.get.return_value = _decklist(cards=[], client_saved_at=None)
        self.repo.update.side_effect = lambda decklist: decklist

        self.sut.save_my_decklist(USER, decklist_id=7, cards=first, saved_at=2000)
        self.assertEqual(self.repo.update.call_args.args[0].client_saved_at, 2000)

        # What the database holds after the first save.
        self.repo.get.return_value = _decklist(cards=first, client_saved_at=2000)
        self.sut.save_my_decklist(USER, decklist_id=7, name="Renomeada")
        self.assertIsNone(self.repo.update.call_args.args[0].client_saved_at)

        # The update keeps the stored stamp when it gets none.
        self.repo.get.return_value = _decklist(
            cards=first, name="Renomeada", client_saved_at=2000
        )
        result = self.sut.save_my_decklist(
            USER, decklist_id=7, cards=[_card("2")], saved_at=1999
        )

        self.assertEqual(self.repo.update.call_count, 2)
        self.assertEqual((result.cards, result.name), (first, "Renomeada"))

    def test_save_refuses_a_section_the_game_has_not(self):
        """Pokémon has only a Main: a side card is a 422 and nothing is written;
        Yu-Gi-Oh! takes its Extra"""
        side = [_card("1"), _card("2", DecklistSection.SIDE)]
        self.repo.get.return_value = _decklist(game=CardGame.POKEMON)

        with self.assertRaises(UnprocessableException) as ctx:
            self.sut.save_my_decklist(USER, decklist_id=7, cards=side)

        self.assertIn("side", ctx.exception.error_message)
        self.repo.update.assert_not_called()
        self.repo.release.assert_called_once()

        self.repo.get.return_value = _decklist(game=CardGame.YUGIOH)
        self.repo.update.return_value = _decklist()
        self.sut.save_my_decklist(
            USER, decklist_id=7, cards=[_card("x", DecklistSection.EXTRA)] + side
        )
        self.repo.update.assert_called_once()

    def test_save_does_not_require_the_main_minimum(self):
        """A saved list may be under the minimum of the Main"""
        self.repo.get.return_value = _decklist(game=CardGame.MAGIC)
        self.repo.update.return_value = _decklist(game=CardGame.MAGIC)

        self.sut.save_my_decklist(USER, decklist_id=7, cards=[_card("1")])

        self.repo.update.assert_called_once()

    def test_save_refuses_a_name_taken(self):
        """Renaming onto another list of the game is 409, and the lock is released"""
        self.repo.get.return_value = _decklist()
        self.repo.update.side_effect = DuplicateRecordException("taken")

        with self.assertRaises(ConflictException) as ctx:
            self.sut.save_my_decklist(USER, decklist_id=7, name="Outra")

        self.assertEqual(ctx.exception.reason, "decklist_name_taken")
        self.repo.release.assert_called_once()

    # --- delete -------------------------------------------------------------

    def test_delete_removes_the_list_of_the_player(self):
        """The delete names the player next to the id"""
        self.repo.delete.return_value = True

        self.assertIsNone(self.sut.delete_my_decklist(USER, decklist_id=7))
        self.repo.delete.assert_called_once_with(7, PLAYER.id)


class TestCopyName(TestCase):
    """The name of a copy"""

    def test_the_first_free_one(self):
        """(cópia) first, then (cópia 2), (cópia 3), skipping the taken"""
        self.assertEqual(copy_name("Burn", set()), "Burn (cópia)")
        self.assertEqual(copy_name("Burn", {"Burn (cópia)"}), "Burn (cópia 2)")
        self.assertEqual(
            copy_name("Burn", {"Burn (cópia)", "Burn (cópia 2)", "Burn (cópia 4)"}),
            "Burn (cópia 3)",
        )

    def test_a_long_name_is_cut_to_fit_every_suffix(self):
        """60 characters at most, whatever the number"""
        name = "x" * 60
        taken = {"x" * 52 + " (cópia)"}

        self.assertEqual(copy_name(name, taken), "x" * 50 + " (cópia 2)")
        self.assertEqual(len(copy_name(name, taken)), 60)


    def test_the_cut_drops_the_space_it_ends_on(self):
        """Cut on a space, the copy has one space before the suffix, not two"""
        name = "a" * 51 + " " + "b" * 8

        self.assertEqual(copy_name(name, set()), "a" * 51 + " (cópia)")
        self.assertEqual(copy_name(name, {"a" * 51 + " (cópia)"}), "a" * 50 + " (cópia 2)")
