"""
@module: test_cards_service
"""

import threading
from datetime import datetime, timedelta
from unittest import TestCase
from unittest.mock import MagicMock, call, patch

import requests

from application.domain.enums.card_game import CardGame
from application.domain.models.card import Card, fold
from application.services.cards_service import (
    LANGUAGES,
    CardsService,
    normalize_term,
    same_card,
)
from infrastructure.clients.card_results import QueueFull
from utils.exceptions.common_exceptions import BadGatewayException

NOW = datetime(2026, 10, 23, 12, 0)


def _card(api_id: str, name: str = "Elsa - Concerned Sister", lang: str = "en") -> Card:
    """A card with a valid image."""
    return Card(
        game=CardGame.LORCANA,
        api_id=api_id,
        name=name,
        image_url=f"https://cards.lorcast.io/card/digital/small/{api_id}.avif",
        type="Character",
        set_name="Winterspell",
        lang=lang,
    )


def _pt(api_id: str, name: str, name_en: str) -> Card:
    """A card stored in Portuguese, with its English name beside it."""
    return _card(api_id, name, "pt").model_copy(update={"name_en": name_en})


class _MemoryCards:
    """The card cache in memory, matching as the query does: every card of the
    game and language whose name or English name holds the term, in no
    particular order (the service ranks), here newest first on purpose."""

    def __init__(self):
        self.cards = {}
        self.searched = {}
        self.complete = {}

    def get_searched_at(self, game, term, lang):
        """When the term was searched in that language."""
        return self.searched.get((game, term, lang))

    def list_by_name(self, game, term, lang, *, limit=None, one_per_name=False):
        """Every stored match of the language; with `one_per_name`, one card for each name (the
        one with a picture, then the lowest id), as the query keeps it."""
        found = [
            card
            for (stored_game, _, stored_lang), card in self.cards.items()
            if stored_game == game and stored_lang == lang and card.matches(fold(term))
        ]

        if one_per_name:
            kept = {}

            for card in sorted(found, key=lambda card: (card.image_url == "", card.api_id)):
                kept.setdefault((card.name_en or card.name).casefold(), card)

            found = list(kept.values())

        return list(reversed(found))[:limit]

    def list_named(self, game, name, lang):
        """Every stored print of a card of this exact name, in either name."""
        found = [
            card
            for (stored_game, _, stored_lang), card in self.cards.items()
            if stored_game == game and stored_lang == lang and card.is_named(name)
        ]

        # The query orders by the rank of the card, and the ids last.
        return sorted(found, key=lambda card: card.rank(fold(name)))

    def save_search(self, game, term, lang, cards, *, searched_at, complete=False):
        """Upsert the cards by (game, api_id, lang) and remember the term."""
        for card in cards:
            self.cards[(game, card.api_id, card.lang)] = card
        self.searched[(game, term, lang)] = searched_at
        self.complete[(game, term, lang)] = complete

    def has_complete_search_contained(self, game, term, lang, *, since):
        """A complete search inside the term, made after `since`."""
        return any(
            stored_game == game
            and stored_lang == lang
            and stored_term != term
            and stored_term in term
            and self.complete[(stored_game, stored_term, stored_lang)]
            and moment > since
            for (stored_game, stored_term, stored_lang), moment in self.searched.items()
        )

    def get_catalog(self, game):  # pylint: disable=unused-argument
        """No catalog is stored."""
        return {}


@patch("application.services.cards_service.datetime_utils.now", return_value=NOW)
class TestCardsService(TestCase):
    """The cache of one language, on a game searched in English only"""

    def setUp(self):
        self.repo = MagicMock()
        self.client = MagicMock()
        self.sut = CardsService(repo=self.repo, clients={CardGame.LORCANA: self.client})
        self.stored = [_card("1")]
        self.repo.list_by_name.return_value = self.stored
        self.repo.get_catalog.return_value = {}
        self.repo.has_complete_search_contained.return_value = False

    def test_search_of_a_term_already_searched(self, unused_now):
        """A term searched less than 30 days ago answers from the database and
        never calls the API"""
        self.repo.get_searched_at.return_value = NOW - timedelta(days=29, hours=23)

        result = self.sut.search(game=CardGame.LORCANA, query="Elsa")

        self.assertEqual(result, self.stored)
        self.client.search.assert_not_called()
        self.repo.save_search.assert_not_called()
        # Every match of the language: the cut comes only after the join.
        self.repo.list_by_name.assert_called_once_with(
            CardGame.LORCANA, "elsa", "en", limit=None, one_per_name=True
        )

    def test_search_of_a_new_term(self, unused_now):
        """A term never searched calls the API, stores the cards and the term, and
        answers what the API brought"""
        self.repo.get_searched_at.return_value = None
        fetched = [_card("a1"), _card("a2", "Elsa - Snow Queen")]
        self.client.search.return_value = fetched

        result = self.sut.search(game=CardGame.LORCANA, query="elsa")

        self.assertEqual(result, fetched)
        self.client.search.assert_called_once_with("elsa")
        self.repo.save_search.assert_called_once_with(
            CardGame.LORCANA, "elsa", "en", fetched, searched_at=NOW, complete=False
        )
        self.repo.list_by_name.assert_not_called()

    def test_search_of_an_expired_term(self, unused_now):
        """A term searched exactly 30 days ago is searched on the API again"""
        self.repo.get_searched_at.return_value = NOW - timedelta(days=30)
        self.client.search.return_value = [_card("2")]

        result = self.sut.search(game=CardGame.LORCANA, query="elsa")

        self.assertEqual([card.api_id for card in result], ["2"])
        self.client.search.assert_called_once_with("elsa")
        self.repo.save_search.assert_called_once()

    def test_search_answers_at_most_60(self, unused_now):
        """The API can answer more; everything is stored, 60 are answered,
        ranked (here every name is the same, so by id)"""
        self.repo.get_searched_at.return_value = None
        fetched = [_card(f"{index:03}") for index in range(243)]
        self.client.search.return_value = list(reversed(fetched))

        result = self.sut.search(game=CardGame.LORCANA, query="elsa")

        self.assertEqual(result, fetched[:60])
        self.assertEqual(len(self.repo.save_search.call_args.args[3]), 243)

    def test_search_of_an_old_term_when_the_api_is_down(self, unused_now):
        """An expired term answers from the database instead of failing, and
        nothing is written"""
        self.repo.get_searched_at.return_value = NOW - timedelta(days=90)
        self.client.search.side_effect = requests.ConnectionError("down")

        result = self.sut.search(game=CardGame.LORCANA, query="elsa")

        self.assertEqual(result, self.stored)
        self.repo.save_search.assert_not_called()

    def test_search_of_a_new_term_when_the_api_is_down(self, unused_now):
        """With nothing stored for the term, the outage is a 502 card_api_unavailable
        and nothing is written"""
        self.repo.get_searched_at.return_value = None
        self.client.search.side_effect = requests.HTTPError("500")

        with self.assertRaises(BadGatewayException) as raised:
            self.sut.search(game=CardGame.LORCANA, query="elsa")

        self.assertEqual(raised.exception.status_code, 502)
        self.assertEqual(raised.exception.reason, "card_api_unavailable")
        self.repo.save_search.assert_not_called()
        self.repo.list_by_name.assert_not_called()

    def test_search_when_the_api_answers_a_broken_body(self, unused_now):
        """A body of the wrong shape is a failed answer too, not a 500"""
        self.repo.get_searched_at.return_value = None

        for error in (KeyError("data"), TypeError("None"), ValueError("not json")):
            with self.subTest(error=type(error).__name__):
                self.client.search.side_effect = error

                with self.assertRaises(BadGatewayException):
                    self.sut.search(game=CardGame.LORCANA, query="elsa")

        self.repo.save_search.assert_not_called()

    def test_search_normalizes_the_term(self, unused_now):
        """The term is stored and looked up trimmed and in lower case"""
        self.repo.get_searched_at.return_value = None
        self.client.search.return_value = []

        self.sut.search(game=CardGame.LORCANA, query="  Elsa Snow ")

        self.repo.get_searched_at.assert_called_once_with(CardGame.LORCANA, "elsa snow", "en")
        self.client.search.assert_called_once_with("elsa snow")
        self.assertEqual(self.repo.save_search.call_args.args[1], "elsa snow")

    def test_search_of_a_term_with_no_card(self, unused_now):
        """An empty answer is remembered too, so the API is not asked again"""
        self.repo.get_searched_at.return_value = None
        self.client.search.return_value = []

        self.assertEqual(self.sut.search(game=CardGame.LORCANA, query="zzqq"), [])
        self.repo.save_search.assert_called_once_with(
            CardGame.LORCANA, "zzqq", "en", [], searched_at=NOW, complete=False
        )


def _by_lang(portuguese, english):
    """A client search answering each language its own: the two languages are
    asked from two threads, so an answer by the order of the calls would be
    a race. An exception is raised instead of answered."""

    def search(term, lang="en"):  # pylint: disable=unused-argument
        answer = portuguese if lang == "pt" else english

        if isinstance(answer, BaseException):
            raise answer

        return answer

    return search


@patch("application.services.cards_service.datetime_utils.now", return_value=NOW)
class TestDigimonSearchFailures(TestCase):
    """The failures of the Digimon API are 502s that leave nothing in the cache"""

    def setUp(self):
        self.repo = MagicMock()
        self.client = MagicMock()
        self.sut = CardsService(repo=self.repo, clients={CardGame.DIGIMON: self.client})
        self.repo.get_searched_at.return_value = None
        self.repo.get_catalog.return_value = {}
        self.repo.has_complete_search_contained.return_value = False
        self.repo.list_by_name.return_value = []

    def test_an_answer_that_is_not_a_list_stores_nothing_and_the_next_search_asks_again(
        self, unused_now
    ):
        """The upstream said 200 with an error object: 502 card_api_unavailable, no term and no
        card saved, and the same search a moment later goes to the upstream once more"""
        self.client.search.side_effect = [ValueError("not a list"), [_card("BT1-010", "Agumon")]]

        with self.assertRaises(BadGatewayException) as raised:
            self.sut.search(game=CardGame.DIGIMON, query="agumon")

        self.assertEqual(raised.exception.reason, "card_api_unavailable")
        self.repo.save_search.assert_not_called()

        self.sut.search(game=CardGame.DIGIMON, query="agumon")

        self.assertEqual(self.client.search.call_count, 2)
        self.repo.save_search.assert_called_once()

    def test_a_full_queue_is_a_502_too_and_stores_nothing(self, unused_now):
        """QueueFull is one more way the upstream is unavailable: try again"""
        self.client.search.side_effect = QueueFull("busy")

        with self.assertRaises(BadGatewayException) as raised:
            self.sut.search(game=CardGame.DIGIMON, query="agumon")

        self.assertEqual(raised.exception.status_code, 502)
        self.assertEqual(raised.exception.reason, "card_api_unavailable")
        self.repo.save_search.assert_not_called()


@patch("application.services.cards_service.datetime_utils.now", return_value=NOW)
class TestCardsServiceInPortuguese(TestCase):
    """Pokémon, Magic and Yu-Gi-Oh!: Portuguese and English, joined"""

    def setUp(self):
        self.repo = MagicMock()
        self.client = MagicMock()
        self.sut = CardsService(
            repo=self.repo,
            clients={CardGame.YUGIOH: self.client, CardGame.MAGIC: self.client},
        )
        self.repo.get_searched_at.return_value = None
        self.repo.get_catalog.return_value = {}
        self.repo.has_complete_search_contained.return_value = False

    def test_both_languages_are_searched_and_joined(self, unused_now):
        """Portuguese first, then the English cards with no Portuguese twin;
        each language stored under its own lang"""
        portuguese = [_pt("99789342", "Cortina de Mago Negro", "Dark Magic Curtain")]
        english = [_card("99789342", "Dark Magic Curtain"), _card("46986414", "Dark Magician")]
        self.client.search.side_effect = _by_lang(portuguese, english)

        result = self.sut.search(game=CardGame.YUGIOH, query="Magic")

        self.assertEqual(
            [(card.api_id, card.name) for card in result],
            [("99789342", "Cortina de Mago Negro"), ("46986414", "Dark Magician")],
        )
        # Asked at once, from two threads: in no particular order.
        self.assertCountEqual(
            self.client.search.call_args_list,
            [call("magic", lang="pt"), call("magic")],
        )
        self.assertEqual(
            self.repo.save_search.call_args_list,
            [
                call(CardGame.YUGIOH, "magic", "pt", portuguese, searched_at=NOW, complete=False),
                call(CardGame.YUGIOH, "magic", "en", english, searched_at=NOW, complete=False),
            ],
        )

    def test_magic_goes_by_the_english_name(self, unused_now):
        """Scryfall ids are per printing: the same card is the same English name,
        and the card with no Portuguese printing is kept"""
        printed = _pt("pt-1", "Relâmpago Farpado", "Barbed Lightning")
        english = [
            _card("en-1", "Barbed Lightning"),
            _card("en-2", "Lightning Phoenix"),
        ]

        self.client.search.side_effect = _by_lang([printed], english)

        result = self.sut.search(game=CardGame.MAGIC, query="lightning")

        # The one that starts with the term first; the Portuguese twin kept.
        self.assertEqual([card.api_id for card in result], ["en-2", "pt-1"])

    def test_the_same_api_id_is_not_the_same_card_in_magic(self, unused_now):
        """Magic never merges by id: two printings with different names stay"""
        self.assertNotEqual(
            same_card(CardGame.MAGIC, _card("x", "Shock")),
            same_card(CardGame.MAGIC, _card("x", "Lightning Bolt")),
        )
        self.assertEqual(
            same_card(CardGame.MAGIC, _card("a", "Shock")),
            same_card(CardGame.MAGIC, _card("b", "SHOCK")),
        )
        self.assertEqual(
            same_card(CardGame.POKEMON, _card("cel25-5", "Pikachu", "pt")),
            same_card(CardGame.POKEMON, _card("cel25-5", "Pikachu")),
        )
        self.assertNotEqual(
            same_card(CardGame.YUGIOH, _card("1", "Dark Magician")),
            same_card(CardGame.YUGIOH, _card("2", "Dark Magician")),
        )

    def test_the_cut_at_60_comes_after_the_ranking(self, unused_now):
        """55 Portuguese cards that only contain the term and 10 English ones
        that start with it: the English ones are not cut off ("lightning" kept
        "Lightning Phoenix" out of the first 60)"""
        portuguese = [
            _pt(f"p{index:02}", f"Relâmpago {index:02}", f"Barbed Lightning {index:02}")
            for index in range(55)
        ]
        english = [_card(f"e{index:02}", f"Lightning Phoenix {index:02}") for index in range(10)]
        self.client.search.side_effect = _by_lang(portuguese, english)

        result = self.sut.search(game=CardGame.MAGIC, query="lightning")

        self.assertEqual(len(result), 60)
        self.assertEqual(result[:10], english)
        self.assertEqual(result[10:], portuguese[:50])

    def test_only_the_cards_whose_name_holds_the_term(self, unused_now):
        """A card the API matched by its text is stored but not answered: the
        cache could never give it back"""
        bolt = _card("b", "Lightning Bolt")
        isshin = _card("i", "Isshin, Two Heavens as One")
        self.client.search.side_effect = _by_lang([], [isshin, bolt])

        result = self.sut.search(game=CardGame.MAGIC, query="lightning")

        self.assertEqual(result, [bolt])
        self.assertEqual(self.repo.save_search.call_args_list[1].args[3], [isshin, bolt])

    def test_the_term_matches_without_accents_or_capitals(self, unused_now):
        """In either name, the way the cache matches"""
        cards = [
            _pt("1", "Relâmpago Farpado", "Barbed Lightning"),
            _card("2", "RELAMPAGO"),
            _card("3", "Shock"),
        ]
        self.client.search.side_effect = _by_lang(cards, [])

        result = self.sut.search(game=CardGame.MAGIC, query="relampago")

        # Both start with the term; then by English name: "Barbed..." first.
        self.assertEqual([card.api_id for card in result], ["1", "2"])

    def test_the_second_search_answers_the_first_one(self, unused_now):
        """The first search comes from the API, in its own order and with a card
        matched by text; the second one comes from the cache, in another order:
        the same cards, in the same order"""
        store = _MemoryCards()
        sut = CardsService(repo=store, clients={CardGame.MAGIC: self.client})
        portuguese = [
            _pt(f"p{index:02}", f"Relâmpago {index:02}", f"Barbed Lightning {index:02}")
            for index in range(55)
        ]
        english = [
            _card("isshin", "Isshin, Two Heavens as One"),
            *(_card(f"e{index:02}", f"Lightning Phoenix {index:02}") for index in range(10)),
            _card("p00-en", "Barbed Lightning 00"),
        ]
        self.client.search.side_effect = _by_lang(list(reversed(portuguese)), english)

        first = sut.search(game=CardGame.MAGIC, query="Lightning")
        second = sut.search(game=CardGame.MAGIC, query="lightning")

        self.assertEqual(self.client.search.call_count, 2)
        self.assertEqual(len(first), 60)
        self.assertEqual(second, first)

    def test_the_second_search_answers_the_first_one_in_yugioh(self, unused_now):
        """The English search brings Portuguese names (item 44), stored as pt
        under the English term; the cache gives back the same cards, in the
        same order"""
        store = _MemoryCards()
        sut = CardsService(repo=store, clients={CardGame.YUGIOH: self.client})
        translated = [
            _pt("46986414", "Mago Negro", "Dark Magician"),
            _pt("38033121", "Pequena Maga Negra", "Dark Magician Girl"),
        ]
        english = [*translated, _card("5", "Dark Magician Rare")]
        self.client.search.side_effect = _by_lang([], english)

        first = sut.search(game=CardGame.YUGIOH, query="Dark Magician")
        second = sut.search(game=CardGame.YUGIOH, query="dark magician")

        self.assertEqual([card.name for card in first],
                         ["Mago Negro", "Pequena Maga Negra", "Dark Magician Rare"])
        self.assertEqual(second, first)
        self.assertEqual(self.client.search.call_count, 2)

    def test_the_cache_key_carries_the_language(self, unused_now):
        """Fresh terms in both languages answer from the database, joined,
        without calling the API"""
        self.repo.get_searched_at.return_value = NOW - timedelta(days=1)
        portuguese = [_pt("46986414", "Mago Negro", "Dark Magician")]
        english = [_card("38033121", "Dark Magician Girl")]
        self.repo.list_by_name.side_effect = [portuguese, english]

        result = self.sut.search(game=CardGame.YUGIOH, query="dark magician")

        self.assertEqual(result, portuguese + english)
        self.assertEqual(
            self.repo.get_searched_at.call_args_list,
            [
                call(CardGame.YUGIOH, "dark magician", "pt"),
                call(CardGame.YUGIOH, "dark magician", "en"),
            ],
        )
        self.assertEqual(
            self.repo.list_by_name.call_args_list,
            [
                call(CardGame.YUGIOH, "dark magician", "pt", limit=None, one_per_name=False),
                call(CardGame.YUGIOH, "dark magician", "en", limit=None, one_per_name=False),
            ],
        )
        self.client.search.assert_not_called()

    def test_a_portuguese_failure_still_answers_english(self, unused_now):
        """The API failing in Portuguese leaves the English answer"""
        english = [_card("46986414", "Dark Magician")]
        self.client.search.side_effect = _by_lang(requests.HTTPError("500"), english)

        self.assertEqual(self.sut.search(game=CardGame.YUGIOH, query="dark"), english)
        self.repo.save_search.assert_called_once_with(
            CardGame.YUGIOH, "dark", "en", english, searched_at=NOW, complete=False
        )

    def test_an_english_failure_still_answers_portuguese(self, unused_now):
        """And the other way round"""
        portuguese = [_card("99789342", "Cortina de Mago Negro", "pt")]
        self.client.search.side_effect = _by_lang(portuguese, requests.ConnectionError("down"))

        self.assertEqual(self.sut.search(game=CardGame.YUGIOH, query="mago"), portuguese)

    def test_one_failure_and_nothing_in_the_other_is_a_502(self, unused_now):
        """A language down and nothing in the other is an outage, not "no card",
        whichever language failed"""
        for answers in (
            [requests.ConnectionError("down"), []],
            [[], requests.HTTPError("500")],
        ):
            with self.subTest(answers=answers):
                self.client.search.side_effect = _by_lang(*answers)

                with self.assertRaises(BadGatewayException) as raised:
                    self.sut.search(game=CardGame.YUGIOH, query="zzqq")

                self.assertEqual(raised.exception.reason, "card_api_unavailable")

    def test_one_failure_and_only_text_matches_in_the_other_is_a_502(self, unused_now):
        """Portuguese down, and English brings only a card matched by its text:
        the join holds a card, but none survives the name rule, so the answer
        is an outage and not an empty answer"""
        self.client.search.side_effect = _by_lang(
            requests.ConnectionError("down"),
            [_card("isshin", "Isshin, Two Heavens as One")],
        )

        with self.assertRaises(BadGatewayException) as raised:
            self.sut.search(game=CardGame.MAGIC, query="lightning")

        self.assertEqual(raised.exception.reason, "card_api_unavailable")

    def test_nothing_in_either_language_with_both_up_is_empty(self, unused_now):
        """With both languages answering, an empty join is an answer"""
        self.client.search.side_effect = _by_lang([], [])

        self.assertEqual(self.sut.search(game=CardGame.YUGIOH, query="zzqq"), [])

    def test_both_languages_failing_is_a_502(self, unused_now):
        """Only when both fail is the search unavailable"""
        self.client.search.side_effect = _by_lang(
            requests.HTTPError("500"), requests.HTTPError("500")
        )

        with self.assertRaises(BadGatewayException) as raised:
            self.sut.search(game=CardGame.YUGIOH, query="dark magician")

        self.assertEqual(raised.exception.reason, "card_api_unavailable")
        self.assertEqual(self.client.search.call_count, 2)
        self.repo.save_search.assert_not_called()

    def test_nothing_in_either_language(self, unused_now):
        """Both empty: an empty answer, both remembered"""
        self.client.search.return_value = []

        self.assertEqual(self.sut.search(game=CardGame.YUGIOH, query="zzqq"), [])
        self.assertEqual(self.repo.save_search.call_count, 2)

    def _meet_in_the_middle(self, portuguese, english):
        """A client whose two calls each wait for the other one to have
        started: two calls one after the other never meet, and break the
        barrier instead of answering."""
        barrier = threading.Barrier(2, timeout=2)
        answer = _by_lang(portuguese, english)
        threads = []

        def search(term, lang="en"):
            threads.append(threading.current_thread())
            barrier.wait()
            return answer(term, lang=lang)

        self.client.search.side_effect = search

        return threads

    def _on_the_caller_thread(self):
        """Record the thread of every database call."""
        threads = []

        def record(answer):
            def recorded(*_, **__):
                threads.append(threading.current_thread())
                return answer
            return recorded

        self.repo.get_searched_at.side_effect = record(None)
        self.repo.save_search.side_effect = record(None)
        self.repo.list_by_name.side_effect = record([])

        return threads

    def test_both_languages_are_asked_at_once(self, unused_now):
        """The two calls to the API are out before either answers, each from
        a thread of its own, and the database is used only by the caller"""
        portuguese = [_pt("1", "Mago Negro", "Dark Magician")]
        english = [_card("2", "Dark Magician Girl")]
        api_threads = self._meet_in_the_middle(portuguese, english)
        db_threads = self._on_the_caller_thread()

        result = self.sut.search(game=CardGame.YUGIOH, query="dark magician")

        self.assertEqual([card.api_id for card in result], ["1", "2"])
        self.assertEqual(len(api_threads), 2)
        self.assertNotEqual(api_threads[0], api_threads[1])
        self.assertNotIn(threading.current_thread(), api_threads)
        self.assertEqual(set(db_threads), {threading.current_thread()})
        self.assertEqual(self.repo.save_search.call_count, 2)

    def test_a_language_failing_at_once_keeps_the_rule_of_the_502(self, unused_now):
        """Asked at once, one language down still answers the other, and
        answers 502 only when the other found nothing"""
        english = [_card("2", "Dark Magician")]

        self._meet_in_the_middle(requests.ConnectionError("down"), english)
        self.assertEqual(self.sut.search(game=CardGame.YUGIOH, query="dark"), english)
        self.repo.save_search.assert_called_once_with(
            CardGame.YUGIOH, "dark", "en", english, searched_at=NOW, complete=False
        )

        self._meet_in_the_middle([], requests.HTTPError("500"))
        with self.assertRaises(BadGatewayException) as raised:
            self.sut.search(game=CardGame.YUGIOH, query="zzqq")

        self.assertEqual(raised.exception.reason, "card_api_unavailable")

    def test_a_language_down_with_an_old_answer_answers_it(self, unused_now):
        """Asked at once, the language whose API failed answers what it stored
        before; the other is stored as it came"""
        old = [_pt("1", "Mago Negro", "Dark Magician")]
        english = [_card("2", "Dark Magician Girl")]
        self.repo.get_searched_at.side_effect = lambda game, term, lang: (
            NOW - timedelta(days=40) if lang == "pt" else None
        )
        self.repo.list_by_name.return_value = old
        self._meet_in_the_middle(requests.ConnectionError("down"), english)

        result = self.sut.search(game=CardGame.YUGIOH, query="dark magician")

        self.assertEqual([card.api_id for card in result], ["1", "2"])
        self.repo.list_by_name.assert_called_once_with(
            CardGame.YUGIOH, "dark magician", "pt", one_per_name=False
        )
        self.repo.save_search.assert_called_once_with(
            CardGame.YUGIOH, "dark magician", "en", english, searched_at=NOW, complete=False
        )

    def test_a_fresh_language_is_not_asked(self, unused_now):
        """Only the language with no fresh answer goes to the API"""
        self.repo.get_searched_at.side_effect = lambda game, term, lang: (
            NOW if lang == "pt" else None
        )
        self.repo.list_by_name.return_value = [_pt("1", "Mago Negro", "Dark Magician")]
        self.client.search.side_effect = _by_lang(AssertionError("pt asked"), [])

        result = self.sut.search(game=CardGame.YUGIOH, query="dark magician")

        self.assertEqual([card.api_id for card in result], ["1"])
        self.client.search.assert_called_once_with("dark magician")

    def test_languages_per_game(self, unused_now):
        """Portuguese only where the game is printed in it and the API has it"""
        self.assertEqual(
            {game: LANGUAGES.get(game, ("en",)) for game in CardGame},
            {
                CardGame.POKEMON: ("pt", "en"),
                CardGame.MAGIC: ("pt", "en"),
                CardGame.YUGIOH: ("pt", "en"),
                CardGame.LORCANA: ("en",),
                CardGame.ONE_PIECE: ("en",),
                CardGame.RIFTBOUND: ("en",),
                CardGame.DIGIMON: ("en",),
            },
        )


class TestNormalizeTerm(TestCase):
    """Test normalize_term"""

    def test_normalize_term_cuts_after_lowering(self):
        """"İ" lowers to two characters: 60 of them are still 60 at most"""
        self.assertEqual(len(normalize_term("\u0130" * 60)), 60)
        self.assertEqual(normalize_term("  " + "A" * 70 + "  "), "a" * 60)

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
