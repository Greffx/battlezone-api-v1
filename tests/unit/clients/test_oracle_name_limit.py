"""
@module: test_oracle_name_limit

BP-74, Emenda 6, item B3: a Magic card whose `oracleName` (the English name in lower case, which can
be longer than the name: one `ß` is two letters) passes what the deck request takes back is not
stored, so the search never gives a screen a card it cannot save in a deck.
"""

from unittest import TestCase
from unittest.mock import patch

from application.domain.enums.card_game import CardGame
from application.domain.models.card import MAX_ORACLE_NAME_LENGTH, Card
from infrastructure.clients import card_results
from infrastructure.clients.card_results import MAX_FIELD_LENGTH, is_storable, to_cards

from tests.unit.clients.test_card_catalog_hardening import _item


def _stored(game: CardGame, **fields) -> list:
    """The cards `to_cards` keeps of one item."""
    return to_cards(game, [_item(**fields)], dict)


class TestMagicOracleNameInStorable(TestCase):
    """is_storable and to_cards on the name the printings are joined by"""

    def test_150_sharp_s_make_a_key_of_300_and_the_card_is_skipped(self):
        """The name fits (150), its lower case does not (300)"""
        cards = _stored(CardGame.MAGIC, name="ß" * 150)

        self.assertEqual((len(cards), cards.skipped), (0, 1))

    def test_200_ascii_letters_enter_and_201_are_skipped(self):
        """The edge is the constant: 200 is taken, 201 is not"""
        self.assertEqual(len(_stored(CardGame.MAGIC, name="a" * MAX_ORACLE_NAME_LENGTH)), 1)
        self.assertEqual(len(_stored(CardGame.MAGIC, name="a" * (MAX_ORACLE_NAME_LENGTH + 1))), 0)

    def test_the_key_is_the_english_name_when_the_card_has_one(self):
        """A Portuguese printing: a short name, an English one of 201 is skipped; of 200 enters"""
        self.assertEqual(len(_stored(CardGame.MAGIC, name="curto", name_en="a" * 200)), 1)
        self.assertEqual(len(_stored(CardGame.MAGIC, name="curto", name_en="a" * 201)), 0)
        self.assertEqual(len(_stored(CardGame.MAGIC, name="a" * 201, name_en="curto")), 1)

    def test_the_other_games_have_no_oracle_name_and_keep_a_long_one(self):
        """Pokémon with 300 letters in the name and in the English name (less than 500) enters"""
        for game in (CardGame.POKEMON, CardGame.YUGIOH, CardGame.LORCANA):
            with self.subTest(game=game):
                cards = _stored(game, name="a" * 300, name_en="b" * 300)

                self.assertEqual((len(cards), cards.skipped), (1, 0))

    def test_a_name_over_500_is_still_skipped_in_magic_and_in_the_rest(self):
        """The old limit is still there"""
        for game in (CardGame.MAGIC, CardGame.POKEMON):
            with self.subTest(game=game):
                self.assertEqual(len(_stored(game, name="a" * (MAX_FIELD_LENGTH + 1))), 0)

    def test_is_storable_and_the_schema_read_the_same_constant(self):
        """With the constant at 10, 10 letters are stored and 11 are not (the schema, in its own
        test, takes the constant the same way)"""
        card = Card(
            game=CardGame.MAGIC, api_id="1", name="a" * 10, image_url="", type="T", set_name="S"
        )

        with patch.object(card_results, "MAX_ORACLE_NAME_LENGTH", 10):
            self.assertTrue(is_storable(card))
            self.assertFalse(is_storable(card.model_copy(update={"name": "a" * 11})))


class TestTheEnglishNameHasItsOwnLimitOutsideMagic(TestCase):
    """Emenda 7, B5: where there is no `oracle_name`, `name_en` is only checked against the 500 of
    `MAX_FIELD_LENGTH`, and it is the one field of the five that nothing else checks for it"""

    def test_an_english_name_of_500_enters_and_one_of_501_is_skipped(self):
        """Pokémon and Yu-Gi-Oh! in Portuguese, with a short name beside it"""
        for game, lang in (
            (CardGame.POKEMON, "pt"),
            (CardGame.YUGIOH, "pt"),
            (CardGame.YUGIOH, "en"),
        ):
            with self.subTest(game=game, lang=lang):
                fits = to_cards(
                    game, [_item(name="curto", name_en="e" * MAX_FIELD_LENGTH)], dict, lang=lang
                )
                too_long = to_cards(
                    game,
                    [_item(name="curto", name_en="e" * (MAX_FIELD_LENGTH + 1))],
                    dict,
                    lang=lang,
                )

                self.assertEqual((len(fits), fits.skipped), (1, 0))
                self.assertEqual((len(too_long), too_long.skipped), (0, 1))

    def test_is_storable_checks_the_english_name_by_itself(self):
        """With no `oracle_name` (any game but Magic) the 501 letters of the English name alone
        make the card unstorable"""
        card = Card(
            game=CardGame.POKEMON, api_id="1", name="curto", image_url="", type="T", set_name="S",
            name_en="e" * MAX_FIELD_LENGTH,
        )

        self.assertIsNone(card.oracle_name)
        self.assertTrue(is_storable(card))
        self.assertFalse(
            is_storable(card.model_copy(update={"name_en": "e" * (MAX_FIELD_LENGTH + 1)}))
        )
