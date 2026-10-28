"""
@module: test_decklist_format_service

DecklistFormatService: the cards of a list asked of the API of the game, and
the 409 or the 502 that comes of it. The clients are replaced; the rule itself
is tested in test_card_legality.
"""

from unittest import TestCase
from unittest.mock import MagicMock

import requests

from application.domain.enums.card_format import CardFormat
from application.domain.enums.card_game import CardGame
from application.domain.enums.decklist_section import DecklistSection
from application.domain.models.card_legality import MagicCard, PokemonPrinting, YugiohCard
from application.domain.models.decklist import DecklistCard
from application.services.decklist_format_service import DecklistFormatService
from utils.exceptions.common_exceptions import BadGatewayException, ConflictException

from tests.unit.services.test_registrations_service import _tournament


def _card(api_id: str, name: str, qty: int = 1, section: str = "main") -> DecklistCard:
    """A card of the list."""
    return DecklistCard(
        api_id=api_id,
        name=name,
        image_url="https://x.test/a.jpg",
        section=DecklistSection(section),
        qty=qty,
    )


def _printing(api_id, name, category="Pokemon", *, mark=None, standard=True, energy=None):
    """What TCGdex says of a printing, legal in Expanded always."""
    return PokemonPrinting(
        api_id=api_id,
        name=name,
        category=category,
        mark=mark,
        energy_type=energy,
        legal={"standard": standard, "expanded": True},
    )


class TestDecklistFormatService(TestCase):
    """DecklistFormatService.require_in_format"""

    def setUp(self):
        self.tcgdex = MagicMock()
        self.scryfall = MagicMock()
        self.ygoprodeck = MagicMock()
        self.sut = DecklistFormatService(
            tcgdex=self.tcgdex, scryfall=self.scryfall, ygoprodeck=self.ygoprodeck
        )
        self.tcgdex.get_legal_names.return_value = set()

    @staticmethod
    def _tournament(game: CardGame, card_format: CardFormat):
        """The tournament the list is sent to."""
        return _tournament(game=game, card_format=card_format)

    def _refusal(self, tournament, cards) -> ConflictException:
        """The 409 the list is refused with."""
        with self.assertRaises(ConflictException) as ctx:
            self.sut.require_in_format(tournament, cards)

        self.assertEqual(ctx.exception.status_code, 409)
        self.assertEqual(ctx.exception.reason, "decklist_out_of_format")

        return ctx.exception

    def test_pokemon_pikachu_of_mark_g_is_refused_and_the_ultra_ball_of_mark_g_is_not(self):
        """Standard: the Pikachu SVP 101 is out, listed with its mark; the Ultra Ball
        of mark G stays by its legal reprint; the details carry the format"""
        self.tcgdex.get_printings.return_value = {
            "svp-101": _printing("svp-101", "Pikachu", mark="G", standard=False),
            "sv01-196": _printing("sv01-196", "Ultra Ball", "Trainer", mark="G", standard=False),
            "sv06-128": _printing("sv06-128", "Dreepy", mark="H"),
        }
        self.tcgdex.get_legal_names.return_value = {"ultra ball"}

        refusal = self._refusal(
            self._tournament(CardGame.POKEMON, CardFormat.POKEMON_STANDARD),
            [
                _card("svp-101", "Pikachu", 4),
                _card("sv01-196", "Ultra Ball", 4),
                _card("sv06-128", "Dreepy", 4),
            ],
        )

        self.assertEqual(
            refusal.details,
            {
                "format": "pokemon_standard",
                "cards": [
                    {
                        "apiId": "svp-101",
                        "name": "Pikachu",
                        "reason": "regulation_mark",
                        "mark": "G",
                    }
                ],
            },
        )
        self.tcgdex.get_printings.assert_called_once_with(["svp-101", "sv01-196", "sv06-128"])
        self.tcgdex.get_legal_names.assert_called_once_with(["Ultra Ball"], "standard")

    def test_pokemon_the_reprints_are_asked_only_when_a_trainer_needs_one(self):
        """All Pokémon and legal cards: the second request is not made"""
        self.tcgdex.get_printings.return_value = {
            "sv06-128": _printing("sv06-128", "Dreepy", mark="H")
        }

        self.sut.require_in_format(
            self._tournament(CardGame.POKEMON, CardFormat.POKEMON_STANDARD),
            [_card("sv06-128", "Dreepy", 4)],
        )

        self.tcgdex.get_legal_names.assert_not_called()

    def test_pokemon_expanded_asks_for_the_reprints_of_the_expanded_format(self):
        """A trainer not legal in Expanded as printed is looked up by name in Expanded"""
        self.tcgdex.get_printings.return_value = {
            "x-1": PokemonPrinting(
                api_id="x-1",
                name="Old Item",
                category="Trainer",
                legal={"standard": False, "expanded": False},
            )
        }

        refusal = self._refusal(
            self._tournament(CardGame.POKEMON, CardFormat.POKEMON_EXPANDED),
            [_card("x-1", "Old Item")],
        )

        self.tcgdex.get_legal_names.assert_called_once_with(["Old Item"], "expanded")
        self.assertEqual(refusal.details["format"], "pokemon_expanded")

    def test_pokemon_expanded_asks_for_the_expanded_flag(self):
        """The format picks the flag: the same Pikachu passes in Expanded"""
        self.tcgdex.get_printings.return_value = {
            "svp-101": _printing("svp-101", "Pikachu", mark="G", standard=False)
        }

        self.sut.require_in_format(
            self._tournament(CardGame.POKEMON, CardFormat.POKEMON_EXPANDED),
            [_card("svp-101", "Pikachu", 4)],
        )

    def test_pokemon_every_card_out_is_listed_not_only_the_first(self):
        """Two cards out: two entries, in the order of the list"""
        self.tcgdex.get_printings.return_value = {
            "a-1": _printing("a-1", "A", mark="F", standard=False),
            "b-1": _printing("b-1", "B", mark="E", standard=False),
        }

        refusal = self._refusal(
            self._tournament(CardGame.POKEMON, CardFormat.POKEMON_STANDARD),
            [_card("a-1", "A"), _card("b-1", "B")],
        )

        self.assertEqual([card["apiId"] for card in refusal.details["cards"]], ["a-1", "b-1"])
        self.assertEqual(
            str(refusal), "The list has 2 cards outside pokemon_standard."
        )

    def test_magic_a_card_banned_in_the_format_is_refused(self):
        """Oko in Modern: banned, with the id and the name of the list"""
        self.scryfall.get_legalities.return_value = {
            "oko": MagicCard(api_id="oko", name="Oko", legalities={"modern": "banned"}),
            "bolt": MagicCard(api_id="bolt", name="Bolt", legalities={"modern": "legal"}),
        }

        refusal = self._refusal(
            self._tournament(CardGame.MAGIC, CardFormat.MAGIC_MODERN),
            [_card("bolt", "Raio", 4), _card("oko", "Oko, Ladrão de Coroas", 1)],
        )

        self.assertEqual(
            refusal.details,
            {
                "format": "magic_modern",
                "cards": [{"apiId": "oko", "name": "Oko, Ladrão de Coroas", "reason": "banned"}],
            },
        )
        self.scryfall.get_legalities.assert_called_once_with(["bolt", "oko"])

    def test_yugioh_pot_of_greed_and_two_limited_copies_are_refused(self):
        """Forbidden is banned; a Limited card with 2 copies is over_copy_limit, allowed 1"""
        self.ygoprodeck.get_banlist.return_value = {
            "55144522": YugiohCard(api_id="55144522", name="Pot of Greed", ban_tcg="Forbidden"),
            "83764719": YugiohCard(api_id="83764719", name="Monster Reborn", ban_tcg="Limited"),
        }

        refusal = self._refusal(
            self._tournament(CardGame.YUGIOH, CardFormat.YUGIOH_ADVANCED),
            [_card("55144522", "Pot of Greed"), _card("83764719", "Monster Reborn", 2)],
        )

        self.assertEqual(
            refusal.details["cards"],
            [
                {"apiId": "55144522", "name": "Pot of Greed", "reason": "banned"},
                {
                    "apiId": "83764719",
                    "name": "Monster Reborn",
                    "reason": "over_copy_limit",
                    "allowed": 1,
                },
            ],
        )

    def test_a_list_inside_the_format_passes_in_silence(self):
        """Nothing is raised for a clean Yu-Gi-Oh! list"""
        self.ygoprodeck.get_banlist.return_value = {
            "89631139": YugiohCard(api_id="89631139", name="Blue-Eyes")
        }

        self.sut.require_in_format(
            self._tournament(CardGame.YUGIOH, CardFormat.YUGIOH_ADVANCED),
            [_card("89631139", "Blue-Eyes", 3)],
        )

    def test_the_distinct_ids_are_asked_once_each(self):
        """A card in two sections is one id in the question"""
        self.ygoprodeck.get_banlist.return_value = {
            "1": YugiohCard(api_id="1", name="A"),
            "2": YugiohCard(api_id="2", name="B"),
        }

        self.sut.require_in_format(
            self._tournament(CardGame.YUGIOH, CardFormat.YUGIOH_ADVANCED),
            [_card("1", "A"), _card("2", "B"), _card("1", "A", section="side")],
        )

        self.ygoprodeck.get_banlist.assert_called_once_with(["1", "2"])

    def test_lorcana_one_piece_and_riftbound_ask_nothing(self):
        """No API says what is legal: the list passes and no client is called"""
        for game, card_format in (
            (CardGame.LORCANA, CardFormat.LORCANA_CORE),
            (CardGame.ONE_PIECE, CardFormat.ONE_PIECE_STANDARD),
            (CardGame.RIFTBOUND, CardFormat.RIFTBOUND_STANDARD),
        ):
            with self.subTest(game=game.value):
                self.sut.require_in_format(self._tournament(game, card_format), [_card("x", "X")])

        for client in (self.tcgdex, self.scryfall, self.ygoprodeck):
            self.assertEqual(client.method_calls, [])

    def test_the_api_down_is_a_502_card_api_unavailable(self):
        """A failure of any of the three, of any shape, is the same answer"""
        pokemon = (CardGame.POKEMON, CardFormat.POKEMON_STANDARD, self.tcgdex, "get_printings")
        magic = (CardGame.MAGIC, CardFormat.MAGIC_MODERN, self.scryfall, "get_legalities")
        yugioh = (CardGame.YUGIOH, CardFormat.YUGIOH_ADVANCED, self.ygoprodeck, "get_banlist")

        for (game, card_format, client, method), failure in (
            (pokemon, requests.ConnectionError("down")),
            (magic, requests.Timeout("slow")),
            (yugioh, requests.HTTPError("500")),
            (yugioh, KeyError("data")),
            (pokemon, ValueError("not json")),
        ):
            with self.subTest(game=game.value, failure=repr(failure)):
                getattr(client, method).side_effect = failure
                tournament = self._tournament(game, card_format)

                with self.assertRaises(BadGatewayException) as ctx:
                    self.sut.require_in_format(tournament, [_card("x", "X")])

                self.assertEqual(ctx.exception.status_code, 502)
                self.assertEqual(ctx.exception.reason, "card_api_unavailable")

    def test_the_reprint_request_failing_is_also_a_502(self):
        """The second Pokémon request is covered by the same answer"""
        self.tcgdex.get_printings.return_value = {
            "sv01-196": _printing("sv01-196", "Ultra Ball", "Trainer", mark="G", standard=False)
        }
        self.tcgdex.get_legal_names.side_effect = requests.ConnectionError("down")

        with self.assertRaises(BadGatewayException):
            self.sut.require_in_format(
                self._tournament(CardGame.POKEMON, CardFormat.POKEMON_STANDARD),
                [_card("sv01-196", "Ultra Ball")],
            )

    def test_a_made_up_id_is_refused_as_unknown(self):
        """The API has no card of it: it is not a way around the check"""
        self.scryfall.get_legalities.return_value = {}

        refusal = self._refusal(
            self._tournament(CardGame.MAGIC, CardFormat.MAGIC_STANDARD),
            [_card("89631139", "Blue-Eyes White Dragon", 60)],
        )

        self.assertEqual(refusal.details["cards"][0]["reason"], "unknown_card")
