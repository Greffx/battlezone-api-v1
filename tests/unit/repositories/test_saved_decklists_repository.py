"""
@module: test_saved_decklists_repository
"""

from datetime import datetime

from psycopg2 import errors

from application.domain.enums.card_game import CardGame
from application.domain.enums.decklist_section import DecklistSection
from application.domain.models.decklist import DecklistCard
from application.domain.models.saved_decklist import SavedDecklist
from infrastructure.db.queries.saved_decklist_queries import (
    COUNT_SAVED_DECKLISTS_BY_PLAYER,
    CREATE_SAVED_DECKLIST,
    DELETE_SAVED_DECKLIST,
    GET_SAVED_DECKLIST,
    LIST_SAVED_DECKLISTS_BY_PLAYER,
    LOCK_SAVED_DECKLIST,
    UPDATE_SAVED_DECKLIST,
)
from infrastructure.repositories.saved_decklists_repository import SavedDecklistsRepository
from utils.exceptions.common_exceptions import DuplicateRecordException, RepositoryException

from tests.unit.unit_support import RepositoryTestCase

NOW = datetime(2099, 10, 1, 12)
CARD_ITEM = {
    "apiId": "89631139",
    "name": "Blue-Eyes White Dragon",
    "imageUrl": "https://images.ygoprodeck.com/images/cards/89631139.jpg",
    "section": "extra",
    "qty": 2,
}
# A row as Postgres answers it: the JSONB already parsed, camelCase inside.
ROW = {
    "id": 7,
    "player_id": 40,
    "game": "yugioh",
    "name": "Dragões",
    "cards": [CARD_ITEM],
    "client_saved_at": 123,
    "created_at": NOW,
    "updated_at": NOW,
}
CARD = DecklistCard(
    api_id="89631139",
    name="Blue-Eyes White Dragon",
    image_url="https://images.ygoprodeck.com/images/cards/89631139.jpg",
    section=DecklistSection.EXTRA,
    qty=2,
)


def _decklist(**overrides) -> SavedDecklist:
    """The decklist a write hands the repository."""
    data = {
        "id": 7,
        "player_id": 40,
        "game": CardGame.YUGIOH,
        "name": "Dragões",
        "cards": [CARD],
        "created_at": NOW,
        "updated_at": NOW,
    }
    data.update(overrides)
    return SavedDecklist(**data)


def _without_cards(params: dict) -> dict:
    """The parameters of a write, minus the JSONB adapter."""
    return {key: value for key, value in params.items() if key != "cards"}


class TestSavedDecklistsRepository(RepositoryTestCase):
    """Test class for SavedDecklistsRepository"""

    repository = SavedDecklistsRepository

    def test_list_by_player_builds_the_lists(self):
        """Rows become decklists; the game filter goes as its value or null"""
        self._cursor_mock.fetchall.return_value = [ROW]

        [result] = self.sut.list_by_player(40)
        self.sut.list_by_player(40, game=CardGame.MAGIC)

        self.assertEqual(
            (result.game, result.cards, result.client_saved_at), (CardGame.YUGIOH, [CARD], 123)
        )
        self.assertEqual(
            self._executed(LIST_SAVED_DECKLISTS_BY_PLAYER),
            [{"player_id": 40, "game": None}, {"player_id": 40, "game": "magic"}],
        )
        self.assertIn("ORDER BY updated_at DESC", LIST_SAVED_DECKLISTS_BY_PLAYER)
        self._conn_mock.commit.assert_not_called()

    def test_list_by_player_error(self):
        """A failed read is a RepositoryException"""
        self._cursor_mock.execute.side_effect = Exception("boom")

        with self.assertRaises(RepositoryException):
            self.sut.list_by_player(40)

    def test_get_asks_with_the_player_and_locks_on_demand(self):
        """The id goes with the player; lock=True reads FOR UPDATE and commits nothing"""
        self._cursor_mock.fetchone.return_value = ROW

        self.assertEqual(self.sut.get(7, 40).name, "Dragões")
        self.sut.get(7, 40, lock=True)

        self.assertEqual(self._queries(), [GET_SAVED_DECKLIST, LOCK_SAVED_DECKLIST])
        self.assertEqual(self._executed(LOCK_SAVED_DECKLIST), [{"id": 7, "player_id": 40}])
        self.assertIn("FOR UPDATE", LOCK_SAVED_DECKLIST)
        self._conn_mock.commit.assert_not_called()

    def test_get_not_found(self):
        """No row of this player is None"""
        self._cursor_mock.fetchone.return_value = None

        self.assertIsNone(self.sut.get(7, 41))

    def test_get_error_rolls_back(self):
        """A failed read ends the transaction a lock may have opened"""
        self._cursor_mock.execute.side_effect = Exception("boom")

        with self.assertRaises(RepositoryException):
            self.sut.get(7, 40, lock=True)

        self._conn_mock.rollback.assert_called_once()

    def test_release_rolls_back(self):
        """release ends the open transaction without writing"""
        self.sut.release()

        self._conn_mock.rollback.assert_called_once()

    def test_count_by_player(self):
        """The total of the player"""
        self._cursor_mock.fetchone.return_value = {"total": 12}

        self.assertEqual(self.sut.count_by_player(40), 12)
        self.assertEqual(self._executed(COUNT_SAVED_DECKLISTS_BY_PLAYER), [{"player_id": 40}])

    def test_count_by_player_error(self):
        """A failed count is a RepositoryException"""
        self._cursor_mock.execute.side_effect = Exception("boom")

        with self.assertRaises(RepositoryException):
            self.sut.count_by_player(40)

    def test_create_inserts_rereads_and_commits(self):
        """The insert carries the camelCase cards, the row is read back, one commit"""
        self._cursor_mock.fetchone.side_effect = [{"id": 7}, ROW]

        result = self.sut.create(_decklist(id=None, client_saved_at=None))

        [params] = self._executed(CREATE_SAVED_DECKLIST)
        self.assertEqual(params["cards"].adapted, [{**CARD_ITEM, "oracleName": None}])
        self.assertEqual(
            _without_cards(params),
            {
                "player_id": 40,
                "game": "yugioh",
                "name": "Dragões",
                "client_saved_at": None,
                "created_at": NOW,
                "updated_at": NOW,
            },
        )
        self.assertEqual(self._executed(GET_SAVED_DECKLIST), [{"id": 7, "player_id": 40}])
        self.assertEqual(result.id, 7)
        self._conn_mock.commit.assert_called_once()

    def test_writes_turn_the_unique_name_into_a_duplicate(self):
        """Breaking the unique name rolls back and raises DuplicateRecordException"""
        for write in (self.sut.create, self.sut.update):
            with self.subTest(write=write.__name__):
                self._conn_mock.reset_mock()
                self._cursor_mock.execute.side_effect = errors.UniqueViolation("dup")

                with self.assertRaises(DuplicateRecordException):
                    write(_decklist())

                self._conn_mock.rollback.assert_called_once()
                self._conn_mock.commit.assert_not_called()

    def test_writes_error_rolls_back(self):
        """Any other failure of a write is a RepositoryException, rolled back"""
        writes = {
            "create": self.sut.create,
            "update": self.sut.update,
            "delete": lambda decklist: self.sut.delete(decklist.id, 40),
        }

        for name, write in writes.items():
            with self.subTest(write=name):
                self._conn_mock.reset_mock()
                self._cursor_mock.execute.side_effect = Exception("boom")

                with self.assertRaises(RepositoryException) as ctx:
                    write(_decklist())

                self.assertNotIsInstance(ctx.exception, DuplicateRecordException)
                self._conn_mock.rollback.assert_called_once()

    def test_update_writes_with_the_player_and_never_the_game(self):
        """The update names the player, carries no game, and commits once"""
        self._cursor_mock.fetchone.return_value = ROW

        self.sut.update(_decklist(name="Novo", client_saved_at=200))

        [params] = self._executed(UPDATE_SAVED_DECKLIST)
        self.assertEqual(
            _without_cards(params),
            {"id": 7, "player_id": 40, "name": "Novo", "client_saved_at": 200, "updated_at": NOW},
        )
        self.assertNotIn("game", UPDATE_SAVED_DECKLIST.split("WHERE", maxsplit=1)[0])
        self.assertEqual(self._executed(GET_SAVED_DECKLIST), [{"id": 7, "player_id": 40}])
        self._conn_mock.commit.assert_called_once()

    def test_delete_says_whether_a_row_of_the_player_went(self):
        """True when a row was deleted, False when none of this player was there"""
        for rowcount, expected in ((1, True), (0, False)):
            with self.subTest(rowcount=rowcount):
                self._cursor_mock.rowcount = rowcount

                self.assertEqual(self.sut.delete(7, 40), expected)

        self.assertEqual(
            self._executed(DELETE_SAVED_DECKLIST), [{"id": 7, "player_id": 40}] * 2
        )
        self.assertEqual(self._conn_mock.commit.call_count, 2)

    def test_every_query_by_id_names_the_player(self):
        """A list of somebody else is never read, written or deleted"""
        for query in (
            GET_SAVED_DECKLIST,
            LOCK_SAVED_DECKLIST,
            UPDATE_SAVED_DECKLIST,
            DELETE_SAVED_DECKLIST,
        ):
            with self.subTest(query=query.split()[0]):
                self.assertIn("AND player_id = %(player_id)s", query)

        self.assertIn("WHERE player_id = %(player_id)s", LIST_SAVED_DECKLISTS_BY_PLAYER)
        self.assertIn("WHERE player_id = %(player_id)s", COUNT_SAVED_DECKLISTS_BY_PLAYER)

    def test_update_without_a_stamp_keeps_the_stored_one(self):
        """A rename carries no savedAt: the update keeps the stamp already
        stored, so an older save of cards after it is still refused"""
        self._cursor_mock.fetchone.return_value = ROW

        self.sut.update(_decklist(name="Só o nome", client_saved_at=None))

        [params] = self._executed(UPDATE_SAVED_DECKLIST)
        self.assertIsNone(params["client_saved_at"])
        self.assertIn(
            "client_saved_at = COALESCE(%(client_saved_at)s, client_saved_at)",
            UPDATE_SAVED_DECKLIST,
        )

    def test_the_list_filters_by_game_in_the_query(self):
        """The game reaches the WHERE of the list, and null lists every game"""
        self.assertIn(
            "AND (%(game)s::VARCHAR IS NULL OR game = %(game)s)", LIST_SAVED_DECKLISTS_BY_PLAYER
        )
