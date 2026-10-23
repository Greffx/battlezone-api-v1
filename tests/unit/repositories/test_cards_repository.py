"""
@module: test_cards_repository
"""

from datetime import datetime

from application.domain.enums.card_game import CardGame
from application.domain.models.card import Card
from infrastructure.db.queries.card_queries import (
    GET_CARD,
    GET_CARD_SEARCH,
    LIST_CARDS_BY_NAME,
    UPSERT_CARD,
    UPSERT_CARD_SEARCH,
)
from infrastructure.repositories.cards_repository import CardsRepository
from utils.exceptions.common_exceptions import RepositoryException

from tests.unit.unit_support import RepositoryTestCase

SEARCHED_AT = datetime(2026, 10, 23, 12, 0)

ROW = {
    "id": 7,
    "game": "magic",
    "api_id": "s1",
    "name": "Shock",
    "image_url": "https://cards.scryfall.io/normal/s1.jpg",
    "type": "Instant",
    "set_name": "Alpha",
    "fetched_at": SEARCHED_AT,
}


def _card(api_id: str) -> Card:
    """A Magic card."""
    return Card(
        game=CardGame.MAGIC,
        api_id=api_id,
        name="Shock",
        image_url=f"https://cards.scryfall.io/normal/{api_id}.jpg",
        type="Instant",
        set_name="Alpha",
    )


class TestCardsRepository(RepositoryTestCase):
    """Test CardsRepository class"""

    repository = CardsRepository

    def test_get(self):
        """A stored card by game and id; None when it was never fetched"""
        self._cursor_mock.fetchone.side_effect = [ROW, None]

        self.assertEqual(self.sut.get(CardGame.MAGIC, "s1"), Card.model_validate(ROW))
        self.assertIsNone(self.sut.get(CardGame.MAGIC, "s2"))
        self.assertEqual(
            self._executed(GET_CARD),
            [{"game": "magic", "api_id": "s1"}, {"game": "magic", "api_id": "s2"}],
        )

    def test_get_when_the_query_fails(self):
        """A database error becomes a RepositoryException"""
        self._cursor_mock.execute.side_effect = Exception("boom")

        with self.assertRaises(RepositoryException):
            self.sut.get(CardGame.MAGIC, "s1")

    def test_get_searched_at(self):
        """The moment of the last search of the term in that game"""
        self._cursor_mock.fetchone.return_value = {"searched_at": SEARCHED_AT}

        self.assertEqual(self.sut.get_searched_at(CardGame.MAGIC, "shock"), SEARCHED_AT)
        self.assertEqual(self._executed(GET_CARD_SEARCH), [{"game": "magic", "term": "shock"}])

    def test_get_searched_at_of_a_new_term(self):
        """A term never searched answers None"""
        self._cursor_mock.fetchone.return_value = None

        self.assertIsNone(self.sut.get_searched_at(CardGame.MAGIC, "shock"))

    def test_get_searched_at_when_the_query_fails(self):
        """A database error becomes a RepositoryException"""
        self._cursor_mock.execute.side_effect = Exception("boom")

        with self.assertRaises(RepositoryException):
            self.sut.get_searched_at(CardGame.MAGIC, "shock")

    def test_list_by_name(self):
        """Cards of the game by name, with the LIKE wildcards of the term escaped"""
        self._cursor_mock.fetchall.return_value = [ROW]

        cards = self.sut.list_by_name(CardGame.MAGIC, r"100%_\x", limit=60)

        self.assertEqual(cards, [Card.model_validate(ROW)])
        self.assertEqual(
            self._executed(LIST_CARDS_BY_NAME),
            [{"game": "magic", "term": r"100\%\_\\x", "limit": 60}],
        )

    def test_list_by_name_when_the_query_fails(self):
        """A database error becomes a RepositoryException"""
        self._cursor_mock.execute.side_effect = Exception("boom")

        with self.assertRaises(RepositoryException):
            self.sut.list_by_name(CardGame.MAGIC, "shock", limit=60)

    def test_save_search(self):
        """Each card is upserted, then the term, in one commit"""
        self.sut.save_search(
            CardGame.MAGIC, "shock", [_card("s1"), _card("s2")], searched_at=SEARCHED_AT
        )

        self.assertEqual(self._queries(), [UPSERT_CARD, UPSERT_CARD, UPSERT_CARD_SEARCH])
        self.assertEqual(
            self._executed(UPSERT_CARD)[0],
            {
                "game": "magic",
                "api_id": "s1",
                "name": "Shock",
                "image_url": "https://cards.scryfall.io/normal/s1.jpg",
                "type": "Instant",
                "set_name": "Alpha",
                "fetched_at": SEARCHED_AT,
            },
        )
        self.assertEqual(
            self._executed(UPSERT_CARD_SEARCH),
            [{"game": "magic", "term": "shock", "searched_at": SEARCHED_AT}],
        )
        self._conn_mock.commit.assert_called_once()
        self._conn_mock.rollback.assert_not_called()

    def test_upsert_does_not_duplicate(self):
        """The writes update on the unique keys instead of inserting a second row"""
        self.assertIn("ON CONFLICT (game, api_id) DO UPDATE", UPSERT_CARD)
        self.assertIn("ON CONFLICT (game, term) DO UPDATE", UPSERT_CARD_SEARCH)

    def test_save_search_when_a_write_fails(self):
        """A failed write rolls back, so the term is never remembered without its cards"""
        self._cursor_mock.execute.side_effect = [None, Exception("boom")]

        with self.assertRaises(RepositoryException):
            self.sut.save_search(
                CardGame.MAGIC, "shock", [_card("s1"), _card("s2")], searched_at=SEARCHED_AT
            )

        self._conn_mock.rollback.assert_called_once()
        self._conn_mock.commit.assert_not_called()
