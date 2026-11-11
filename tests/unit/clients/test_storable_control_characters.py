"""
@module: test_storable_control_characters

BP-74, Emenda 7, item B1: a card whose `apiId`, name or `oracleName` has a control character is not
stored, because the deck request (`FORBIDDEN_CHARACTERS`) refuses it and the search would give a
screen a card it cannot save. The type, the edition and the English name (outside Magic) are not
sent back, so a tab or a line break stays a text like any other there.
"""

from unittest import TestCase
from unittest.mock import patch

from application.domain.enums.card_game import CardGame
from infrastructure.clients.card_results import is_storable, to_cards
from infrastructure.clients.ygoprodeck_client import YgoprodeckClient

from tests.unit.clients.test_card_catalog_clients import _answer, _flat, _stream, _ygo_card
from tests.unit.clients.test_card_catalog_hardening import _item


def _kept(game: CardGame, **fields):
    """The cards `to_cards` keeps of one item, with how many it skipped."""
    cards = to_cards(game, [_item(**fields)], dict)

    return len(cards), cards.skipped


class TestControlCharactersInTheFieldsTheDeckTakesBack(TestCase):
    """api_id, name and, in Magic, the English name"""

    def test_a_control_character_in_the_id_the_name_or_the_magic_english_name_skips_the_card(self):
        """C0 in any of the three: the tab and the line break, and the last one, 0x1f"""
        for game, field in (
            (CardGame.YUGIOH, "api_id"),
            (CardGame.YUGIOH, "name"),
            (CardGame.MAGIC, "api_id"),
            (CardGame.MAGIC, "name"),
            (CardGame.MAGIC, "name_en"),
        ):
            for bad in ("a\tb", "a\nb", "a\x1fb", "\x01", "tail\n"):
                with self.subTest(game=game, field=field, bad=bad):
                    self.assertEqual(_kept(game, **{field: bad}), (0, 1))

    def test_the_space_just_after_the_last_control_character_is_a_text_like_any_other(self):
        """0x20 is not C0: `\\x1f` is refused and the space is taken"""
        for field in ("api_id", "name", "name_en"):
            with self.subTest(field=field):
                self.assertEqual(_kept(CardGame.MAGIC, **{field: "a b"}), (1, 0))
                self.assertEqual(_kept(CardGame.MAGIC, **{field: " "}), (1, 0))

    def test_the_magic_english_name_is_the_oracle_name_and_the_name_may_be_the_one_that_is_bad(
        self
    ):
        """With an English name beside it the name is still checked by itself"""
        self.assertEqual(_kept(CardGame.MAGIC, name="a\tb", name_en="ab"), (0, 1))
        self.assertEqual(_kept(CardGame.MAGIC, name="ab", name_en="a\tb"), (0, 1))
        self.assertEqual(_kept(CardGame.MAGIC, name="ab", name_en="ab"), (1, 0))

    def test_the_tab_and_the_line_break_stay_in_the_type_and_the_edition_of_every_game(self):
        """They never go to the deck, so the old rule is kept for them"""
        for game in (CardGame.MAGIC, CardGame.YUGIOH, CardGame.POKEMON):
            for field in ("type", "set_name"):
                with self.subTest(game=game, field=field):
                    self.assertEqual(_kept(game, **{field: "a\tb\nc"}), (1, 0))

    def test_the_english_name_of_the_other_games_keeps_a_tab_too(self):
        """Only in Magic is it the name the printings are joined by (`oracle_name`)"""
        for game in (CardGame.YUGIOH, CardGame.POKEMON, CardGame.LORCANA):
            with self.subTest(game=game):
                self.assertEqual(_kept(game, name_en="a\tb\nc"), (1, 0))

    def test_a_nul_and_a_lone_surrogate_are_still_refused_in_every_field(self):
        """The old rule is not replaced, the new one comes beside it"""
        for field in ("api_id", "name", "name_en", "type", "set_name"):
            for bad in ("a\x00b", "a\ud800b"):
                with self.subTest(field=field, bad=bad):
                    self.assertEqual(_kept(CardGame.YUGIOH, **{field: bad}), (0, 1))

    def test_is_storable_is_the_rule_the_cards_go_through(self):
        """The same answer straight from the function"""
        [card] = to_cards(CardGame.MAGIC, [_item(name="ok")], dict)

        self.assertTrue(is_storable(card))
        self.assertFalse(is_storable(card.model_copy(update={"name": "a\tb"})))
        self.assertFalse(is_storable(card.model_copy(update={"api_id": "a\nb"})))
        self.assertFalse(is_storable(card.model_copy(update={"name_en": "a\tb"})))
        self.assertTrue(is_storable(card.model_copy(update={"type": "a\tb", "set_name": "a\nb"})))


@patch("infrastructure.clients.ygoprodeck_client._PACE")
@patch("infrastructure.clients.ygoprodeck_client.requests.get")
class TestTheMagicalMallet(TestCase):
    """The real item: id 85852291, 'Marreta Mágica' with a line break and two braces in the name"""

    MALLET = {"id": 85852291, "name": "Marreta Mágica\n}}", "name_en": "Magical Mallet"}

    def test_the_portuguese_one_is_skipped_and_the_card_beside_it_enters(
        self, mock_get, unused_pace
    ):
        """Skipped, counted, and the lot goes on"""
        mock_get.return_value = _answer(
            pieces=_stream(
                {"data": [_ygo_card(1), _ygo_card(**self.MALLET, index=85852291), _ygo_card(2)]}
            )
        )

        [lot] = list(YgoprodeckClient().iter_catalog("pt"))

        self.assertEqual([card.api_id for card in lot], ["1", "2"])
        self.assertEqual(lot.skipped, 1)

    def test_the_english_one_of_the_same_id_enters(self, mock_get, unused_pace):
        """The English list names it 'Magical Mallet'"""
        mock_get.return_value = _answer(
            pieces=_stream({"data": [_ygo_card(85852291, name="Magical Mallet")]})
        )

        [card] = _flat(YgoprodeckClient().iter_catalog("en"))

        self.assertEqual((card.api_id, card.name), ("85852291", "Magical Mallet"))
