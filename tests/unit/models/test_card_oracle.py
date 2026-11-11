"""
@module: test_card_oracle

BP-74, Emenda 5, item B1: `oracle_name` is the English name of a Magic card, in lower case, which
joins its printings in any language; the other games have none. The search answers it.
"""

from unittest import TestCase

from api.mappers import card_mapper
from application.domain.enums.card_game import CardGame
from application.domain.models.card import Card


def _card(game: CardGame, name: str, name_en: str = None) -> Card:
    """A card as the search answers it."""
    return Card(
        game=game,
        api_id="x",
        name=name,
        name_en=name_en,
        image_url="https://example.com/x.jpg",
        type="T",
        set_name="S",
    )


class TestOracleName(TestCase):
    """Card.oracle_key, Card.oracle_name and the search response"""

    def test_a_magic_card_is_its_english_name_in_lower_case(self):
        """The English name beside a Portuguese one, else the name, case-folded (`ß` is `ss`)"""
        self.assertEqual(_card(CardGame.MAGIC, "Tavern Swindler").oracle_name, "tavern swindler")
        self.assertEqual(
            _card(CardGame.MAGIC, "Vigarista da Taverna", "Tavern Swindler").oracle_name,
            "tavern swindler",
        )
        self.assertEqual(_card(CardGame.MAGIC, "STRASSE ß").oracle_key(), "strasse ss")

    def test_a_card_of_another_game_has_none(self):
        """The `api_id` already joins the languages there, and two printings of a name are two
        lines"""
        for game in CardGame:
            if game != CardGame.MAGIC:
                with self.subTest(game=game):
                    self.assertIsNone(_card(game, "Elsa", "Elsa").oracle_name)

    def test_the_search_answers_it_for_magic_and_null_for_the_others(self):
        """In the response model, camel cased"""
        magic = card_mapper.to_response(_card(CardGame.MAGIC, "Shock"))
        pokemon = card_mapper.to_response(_card(CardGame.POKEMON, "Pikachu"))

        self.assertEqual(magic.model_dump(by_alias=True)["oracleName"], "shock")
        self.assertIsNone(pokemon.model_dump(by_alias=True)["oracleName"])
