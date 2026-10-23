"""
@module: test_cards_service
"""

from datetime import datetime, timedelta
from unittest import TestCase
from unittest.mock import MagicMock, patch

import requests

from application.domain.enums.card_game import CardGame
from application.domain.models.card import Card
from application.services.cards_service import CardsService, normalize_term
from utils.exceptions.common_exceptions import BadGatewayException

NOW = datetime(2026, 10, 23, 12, 0)


def _card(api_id: str, name: str = "Dark Magician") -> Card:
    """A Yu-Gi-Oh! card with a valid image."""
    return Card(
        game=CardGame.YUGIOH,
        api_id=api_id,
        name=name,
        image_url=f"https://images.ygoprodeck.com/images/cards_small/{api_id}.jpg",
        type="Normal Monster",
        set_name="2016 Mega-Tins",
    )


@patch("application.services.cards_service.datetime_utils.now", return_value=NOW)
class TestCardsService(TestCase):
    """Test CardsService class"""

    def setUp(self):
        self.repo = MagicMock()
        self.client = MagicMock()
        self.sut = CardsService(repo=self.repo, clients={CardGame.YUGIOH: self.client})
        self.stored = [_card("1")]
        self.repo.list_by_name.return_value = self.stored

    def test_search_of_a_term_already_searched(self, _now):
        """A term searched less than 30 days ago answers from the database and
        never calls the API"""
        self.repo.get_searched_at.return_value = NOW - timedelta(days=29, hours=23)

        result = self.sut.search(game=CardGame.YUGIOH, query="Dark")

        self.assertEqual(result, self.stored)
        self.client.search.assert_not_called()
        self.repo.save_search.assert_not_called()
        self.repo.list_by_name.assert_called_once_with(CardGame.YUGIOH, "dark", limit=60)

    def test_search_of_a_new_term(self, _now):
        """A term never searched calls the API, stores the cards and the term, and
        answers what the API brought"""
        self.repo.get_searched_at.return_value = None
        fetched = [_card("46986414"), _card("38033121", "Dark Magician Girl")]
        self.client.search.return_value = fetched

        result = self.sut.search(game=CardGame.YUGIOH, query="dark magician")

        self.assertEqual(result, fetched)
        self.client.search.assert_called_once_with("dark magician")
        self.repo.save_search.assert_called_once_with(
            CardGame.YUGIOH, "dark magician", fetched, searched_at=NOW
        )
        self.repo.list_by_name.assert_not_called()

    def test_search_of_an_expired_term(self, _now):
        """A term searched exactly 30 days ago is searched on the API again"""
        self.repo.get_searched_at.return_value = NOW - timedelta(days=30)
        self.client.search.return_value = [_card("2")]

        result = self.sut.search(game=CardGame.YUGIOH, query="dark")

        self.assertEqual([card.api_id for card in result], ["2"])
        self.client.search.assert_called_once_with("dark")
        self.repo.save_search.assert_called_once()

    def test_search_answers_at_most_60(self, _now):
        """The API can answer more; everything is stored, 60 are answered"""
        self.repo.get_searched_at.return_value = None
        fetched = [_card(str(index)) for index in range(243)]
        self.client.search.return_value = fetched

        result = self.sut.search(game=CardGame.YUGIOH, query="dark")

        self.assertEqual(result, fetched[:60])
        self.assertEqual(len(self.repo.save_search.call_args.args[2]), 243)

    def test_search_of_an_old_term_when_the_api_is_down(self, _now):
        """An expired term answers from the database instead of failing, and
        nothing is written"""
        self.repo.get_searched_at.return_value = NOW - timedelta(days=90)
        self.client.search.side_effect = requests.ConnectionError("down")

        result = self.sut.search(game=CardGame.YUGIOH, query="dark")

        self.assertEqual(result, self.stored)
        self.repo.save_search.assert_not_called()

    def test_search_of_a_new_term_when_the_api_is_down(self, _now):
        """With nothing stored for the term, the outage is a 502 card_api_unavailable
        and nothing is written"""
        self.repo.get_searched_at.return_value = None
        self.client.search.side_effect = requests.HTTPError("500")

        with self.assertRaises(BadGatewayException) as raised:
            self.sut.search(game=CardGame.YUGIOH, query="dark")

        self.assertEqual(raised.exception.status_code, 502)
        self.assertEqual(raised.exception.reason, "card_api_unavailable")
        self.repo.save_search.assert_not_called()
        self.repo.list_by_name.assert_not_called()

    def test_search_when_the_api_answers_a_broken_body(self, _now):
        """A body of the wrong shape is a failed answer too, not a 500"""
        self.repo.get_searched_at.return_value = None

        for error in (KeyError("data"), TypeError("None"), ValueError("not json")):
            with self.subTest(error=type(error).__name__):
                self.client.search.side_effect = error

                with self.assertRaises(BadGatewayException):
                    self.sut.search(game=CardGame.YUGIOH, query="dark")

        self.repo.save_search.assert_not_called()

    def test_search_normalizes_the_term(self, _now):
        """The term is stored and looked up trimmed and in lower case"""
        self.repo.get_searched_at.return_value = None
        self.client.search.return_value = []

        self.sut.search(game=CardGame.YUGIOH, query="  Dark Magician ")

        self.repo.get_searched_at.assert_called_once_with(CardGame.YUGIOH, "dark magician")
        self.client.search.assert_called_once_with("dark magician")
        self.assertEqual(self.repo.save_search.call_args.args[1], "dark magician")

    def test_search_of_a_term_with_no_card(self, _now):
        """An empty answer is remembered too, so the API is not asked again"""
        self.repo.get_searched_at.return_value = None
        self.client.search.return_value = []

        self.assertEqual(self.sut.search(game=CardGame.YUGIOH, query="zzqq"), [])
        self.repo.save_search.assert_called_once_with(
            CardGame.YUGIOH, "zzqq", [], searched_at=NOW
        )


class TestNormalizeTerm(TestCase):
    """Test normalize_term"""

    def test_normalize_term(self):
        """Lower case and no spaces at the ends; the inner spaces stay"""
        self.assertEqual(normalize_term("  Dark  Magician\t"), "dark  magician")
        self.assertEqual(normalize_term("PIKACHU"), "pikachu")


class TestCardsServiceClients(TestCase):
    """The default wiring of one client per game"""

    def test_every_game_has_a_client(self):
        """No game of the enum is left without an API to search"""
        sut = CardsService(repo=MagicMock())

        self.assertEqual(set(sut._clients), set(CardGame))  # pylint: disable=protected-access
