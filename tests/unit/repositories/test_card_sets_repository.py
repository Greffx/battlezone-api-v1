"""
@module: test_card_sets_repository
"""

from datetime import datetime

from application.domain.enums.card_game import CardGame
from application.domain.models.card_set import CardSet
from infrastructure.db.queries.card_set_queries import (
    CREATE_CARD_SET,
    GET_CARD_SET,
    LIST_CARD_SET_API_IDS,
)
from infrastructure.repositories.card_sets_repository import CardSetsRepository
from utils.exceptions.common_exceptions import RepositoryException

from tests.unit.unit_support import RepositoryTestCase

NOW = datetime(2026, 10, 27, 12)
TWM = CardSet(
    game=CardGame.POKEMON,
    code="TWM",
    api_set_id="sv06",
    name="Twilight Masquerade",
    updated_at=NOW,
)


class TestCardSetsRepository(RepositoryTestCase):
    """Test class for CardSetsRepository"""

    repository = CardSetsRepository

    def test_get(self):
        """A stored code becomes the edition; a new one is None"""
        self._cursor_mock.fetchone.return_value = {**TWM.model_dump(), "game": "pokemon"}

        self.assertEqual(self.sut.get(CardGame.POKEMON, "TWM"), TWM)
        self.assertEqual(self._executed(GET_CARD_SET), [{"game": "pokemon", "code": "TWM"}])
        # TWM of Pokémon is not a set of any other game with the same code.
        self.assertIn("WHERE game = %(game)s\n      AND code = %(code)s", GET_CARD_SET)

        self._cursor_mock.fetchone.return_value = None
        self.assertIsNone(self.sut.get(CardGame.POKEMON, "ZZZ"))

    def test_list_api_set_ids(self):
        """The ids of the stored editions of the game"""
        self._cursor_mock.fetchall.return_value = [{"api_set_id": "sv06"}, {"api_set_id": "mee"}]

        self.assertEqual(self.sut.list_api_set_ids(CardGame.POKEMON), {"sv06", "mee"})
        self.assertEqual(self._executed(LIST_CARD_SET_API_IDS), [{"game": "pokemon"}])

    def test_save_keeps_the_first_edition_of_a_code(self):
        """Every edition in one commit; a code already stored keeps its edition"""
        self.sut.save([TWM, TWM.model_copy(update={"code": "MEE", "api_set_id": "mee"})])

        self.assertEqual(
            [(params["code"], params["api_set_id"]) for params in self._executed(CREATE_CARD_SET)],
            [("TWM", "sv06"), ("MEE", "mee")],
        )
        self.assertIn("ON CONFLICT (game, code) DO NOTHING", CREATE_CARD_SET)
        self._conn_mock.commit.assert_called_once()

    def test_errors(self):
        """A failed read raises; a failed write rolls back and raises"""
        self._cursor_mock.execute.side_effect = Exception("boom")

        for call in (
            lambda: self.sut.get(CardGame.POKEMON, "TWM"),
            lambda: self.sut.list_api_set_ids(CardGame.POKEMON),
            lambda: self.sut.save([TWM]),
        ):
            with self.assertRaises(RepositoryException):
                call()

        self._conn_mock.rollback.assert_called_once()
