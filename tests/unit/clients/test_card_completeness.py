"""
@module: test_card_completeness

Whether each card client says that what it answered is every card of the term
(BP-61): the deck builder answers a longer term from the database only when the
shorter one it holds was searched in full.
"""

from unittest import TestCase
from unittest.mock import patch

from application.domain.enums.card_game import CardGame
from infrastructure.clients.card_results import CardList, to_cards
from infrastructure.clients.lorcast_client import LorcastClient
from infrastructure.clients.optcg_client import OptcgClient
from infrastructure.clients.riftcodex_client import RiftcodexClient
from infrastructure.clients.scryfall_client import ScryfallClient
from infrastructure.clients.tcgdex_client import TRANSLATED_LIMIT, TcgdexClient
from infrastructure.clients.ygoprodeck_client import PAGE_SIZE, YgoprodeckClient

from tests.unit.clients import test_card_clients as samples

_response = samples._response  # pylint: disable=protected-access


def _complete(cards) -> bool:
    """What the service reads off an answer: a plain list is never complete."""
    return getattr(cards, "complete", False)


class TestToCardsWithNoPicture(TestCase):
    """to_cards: the card with an empty address is the catalog's, not the search's"""

    ITEMS = [
        {"id": "1", "image": ""},
        {"id": "2", "image": "https://assets.tcgdex.net/x/low.webp"},
        {"id": "3", "image": "http://x"},
        {"id": "4", "image": "javascript:alert(1)"},
    ]

    @staticmethod
    def _translate(item):
        return {
            "api_id": item["id"],
            "name": "N",
            "image_url": item["image"],
            "type": "T",
            "set_name": "S",
        }

    def test_by_default_a_card_with_no_picture_is_skipped(self):
        """The search of every game: only a safe https address passes"""
        cards = to_cards(CardGame.POKEMON, self.ITEMS, self._translate)

        self.assertEqual([card.api_id for card in cards], ["2"])

    def test_the_catalog_keeps_it_but_never_an_address_that_is_not_https(self):
        """Empty is a card with no picture; http and javascript are still refused"""
        cards = to_cards(CardGame.POKEMON, self.ITEMS, self._translate, allow_no_image=True)

        self.assertEqual([card.api_id for card in cards], ["1", "2"])


class TestCardList(TestCase):
    """CardList"""

    def test_it_is_a_list_that_says_whether_it_is_complete(self):
        """Equal to the list of the same cards, so nothing that compares them breaks"""
        cards = CardList([1, 2], complete=True)

        self.assertEqual(cards, [1, 2])
        self.assertTrue(cards.complete)
        self.assertFalse(CardList([1]).complete)
        self.assertFalse(CardList().complete)


class TestScryfallCompleteness(TestCase):
    """Scryfall pages 175 cards at a time and says whether another page follows"""

    @patch("infrastructure.clients.scryfall_client.requests.get")
    def test_a_search_with_another_page_is_not_complete(self, mock_get):
        """has_more: the first page is not every card"""
        mock_get.return_value = _response(
            200, {"data": [samples.TestScryfallClient.SHOCK], "has_more": True}
        )

        self.assertFalse(_complete(ScryfallClient().search("dragon")))

    @patch("infrastructure.clients.scryfall_client.requests.get")
    def test_a_search_on_its_last_page_is_complete(self, mock_get):
        """has_more false, or missing: every card"""
        for body in ({"data": [samples.TestScryfallClient.SHOCK], "has_more": False},
                     {"data": [samples.TestScryfallClient.SHOCK]}):
            with self.subTest(body=body):
                mock_get.return_value = _response(200, body)

                self.assertTrue(_complete(ScryfallClient().search("shock")))

    @patch("infrastructure.clients.scryfall_client.requests.get")
    def test_no_card_at_all_is_complete(self, mock_get):
        """A 404 is the whole answer, in either language"""
        mock_get.return_value = _response(404)

        self.assertTrue(_complete(ScryfallClient().search("zzqq")))
        self.assertTrue(_complete(ScryfallClient().search("zzqq", lang="pt")))


class TestYgoprodeckCompleteness(TestCase):
    """YGOPRODeck cuts a search at 60 cards"""

    @staticmethod
    def _items(count: int) -> list:
        """`count` valid cards."""
        return [
            {**samples.TestYgoprodeckClient.DARK_MAGICIAN, "id": index}
            for index in range(1, count + 1)
        ]

    @patch("infrastructure.clients.ygoprodeck_client.requests.get")
    def test_a_full_page_may_have_more_cards(self, mock_get):
        """60 of 60 asked: it may have been cut"""
        mock_get.side_effect = [
            _response(200, {"data": self._items(PAGE_SIZE)}),
            _response(400),
        ]

        self.assertFalse(_complete(YgoprodeckClient().search("dark")))

    @patch("infrastructure.clients.ygoprodeck_client.requests.get")
    def test_fewer_than_a_page_is_every_card(self, mock_get):
        """59 of 60 asked: nothing was cut, in English (which then asks for the
        Portuguese names) and in Portuguese"""
        mock_get.side_effect = [
            _response(200, {"data": self._items(PAGE_SIZE - 1)}),
            _response(400),
            _response(200, {"data": self._items(PAGE_SIZE - 1)}),
        ]

        self.assertTrue(_complete(YgoprodeckClient().search("dark")))
        self.assertTrue(_complete(YgoprodeckClient().search("dark", lang="pt")))

    @patch("infrastructure.clients.ygoprodeck_client.requests.get")
    def test_completeness_counts_what_the_api_sent_and_not_what_was_kept(self, mock_get):
        """60 items of which one is skipped for its image are still a full page"""
        items = self._items(PAGE_SIZE)
        items[0] = {**items[0], "card_images": []}
        mock_get.side_effect = [_response(200, {"data": items}), _response(400)]

        self.assertFalse(_complete(YgoprodeckClient().search("dark")))

    @patch("infrastructure.clients.ygoprodeck_client.requests.get")
    def test_no_card_at_all_is_complete(self, mock_get):
        """A 400 is the whole answer"""
        mock_get.return_value = _response(400)

        self.assertTrue(_complete(YgoprodeckClient().search("zzqq")))

    @patch("infrastructure.clients.ygoprodeck_client.requests.get")
    def test_the_portuguese_names_keep_the_flag(self, mock_get):
        """The English search that comes back in Portuguese is as complete as it was"""
        mock_get.side_effect = [
            _response(200, {"data": self._items(2)}),
            _response(200, {"data": [{**self._items(1)[0], "name": "Mago Negro"}]}),
        ]

        cards = YgoprodeckClient().search("dark")

        self.assertEqual([card.lang for card in cards], ["pt", "en"])
        self.assertTrue(_complete(cards))


class TestTcgdexCompleteness(TestCase):
    """TCGdex answers every match in English and 60 in Portuguese"""

    @patch("infrastructure.clients.tcgdex_client._SESSION.post")
    def test_english_is_complete(self, mock_post):
        """The GraphQL has no page: every card that matches"""
        mock_post.return_value = _response(
            200, {"data": {"cards": [samples.TestTcgdexClient.PIKACHU]}}
        )

        self.assertTrue(_complete(TcgdexClient().search("pikachu")))

    @patch("infrastructure.clients.tcgdex_client._SESSION.post")
    @patch("infrastructure.clients.tcgdex_client._SESSION.get")
    def test_portuguese_is_complete_up_to_60(self, mock_get, mock_post):
        """60 cards or fewer after the Pocket ones are out: nothing was cut; 61:
        the 60 kept are not every card"""
        def brief(index):
            return {"id": f"x-{index}", "name": f"Pikachu {index}",
                    "image": "https://assets.tcgdex.net/pt/x"}

        mock_post.return_value = _response(200, {"data": {}})

        for count, expected in ((TRANSLATED_LIMIT, True), (TRANSLATED_LIMIT + 1, False)):
            with self.subTest(count=count):
                mock_get.return_value = _response(200, [brief(i) for i in range(count)])

                cards = TcgdexClient().search("pikachu", lang="pt")

                self.assertEqual(_complete(cards), expected)

    @patch("infrastructure.clients.tcgdex_client._SESSION.post")
    @patch("infrastructure.clients.tcgdex_client._SESSION.get")
    def test_pocket_cards_do_not_count_toward_the_60(self, mock_get, mock_post):
        """60 cards and 5 of Pocket: the Pocket ones are no card of this game, so
        nothing of the 60 was cut"""
        briefs = [
            {"id": f"x-{index}", "name": f"Pikachu {index}",
             "image": "https://assets.tcgdex.net/pt/x"}
            for index in range(TRANSLATED_LIMIT)
        ] + [
            {"id": f"A1-{index}", "name": f"Pikachu {index}",
             "image": "https://assets.tcgdex.net/pt/tcgp/A1"}
            for index in range(5)
        ]
        mock_get.return_value = _response(200, briefs)
        mock_post.return_value = _response(200, {"data": {}})

        cards = TcgdexClient().search("pikachu", lang="pt")

        self.assertEqual(len(cards), TRANSLATED_LIMIT)
        self.assertTrue(_complete(cards))

    @patch("infrastructure.clients.tcgdex_client._SESSION.get")
    def test_portuguese_with_no_card_is_complete(self, mock_get):
        """Nothing found is the whole answer"""
        mock_get.return_value = _response(200, [])

        self.assertTrue(_complete(TcgdexClient().search("zzqq", lang="pt")))


class TestOtherCompleteness(TestCase):
    """Lorcast and optcgapi answer everything at once; Riftcodex never does"""

    @patch("infrastructure.clients.lorcast_client.requests.get")
    def test_lorcast_is_complete(self, mock_get):
        """One answer holds every card"""
        mock_get.return_value = _response(200, {"results": [samples.TestLorcastClient.ELSA]})

        self.assertTrue(_complete(LorcastClient().search("elsa")))

    @patch("infrastructure.clients.optcg_client.requests.get")
    def test_optcg_is_complete_with_a_list_that_has_no_card_too(self, mock_get):
        """The three lists answer in full, and a 404 is an empty list"""
        mock_get.side_effect = [
            _response(200, [samples.TestOptcgClient.LUFFY]),
            _response(404),
            _response(404),
        ]

        self.assertTrue(_complete(OptcgClient().search("luffy")))

    @patch("infrastructure.clients.riftcodex_client.requests.get")
    def test_riftcodex_is_never_complete(self, mock_get):
        """Approximate and cut at 10: no search of it is the whole answer"""
        mock_get.return_value = _response(200, {"items": [samples.TestRiftcodexClient.JINX]})

        self.assertFalse(_complete(RiftcodexClient().search("jinx")))
