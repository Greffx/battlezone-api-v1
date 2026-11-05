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
from application.domain.models.card import Card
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
    """DecklistFormatService.verify"""

    def setUp(self):
        self.tcgdex = MagicMock()
        self.scryfall = MagicMock()
        self.ygoprodeck = MagicMock()
        self.digimon = MagicMock()
        self.cards_repo = MagicMock()
        self.cards_repo.get_many.return_value = {}
        self.sut = DecklistFormatService(
            tcgdex=self.tcgdex,
            scryfall=self.scryfall,
            ygoprodeck=self.ygoprodeck,
            digimon=self.digimon,
            cards_repo=self.cards_repo,
        )
        self.tcgdex.get_legal_names.return_value = set()

    @staticmethod
    def _tournament(game: CardGame, card_format: CardFormat):
        """The tournament the list is sent to."""
        return _tournament(game=game, card_format=card_format)

    def _refusal(self, tournament, cards) -> ConflictException:
        """The 409 the list is refused with."""
        with self.assertRaises(ConflictException) as ctx:
            self.sut.verify(tournament, cards)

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

        self.sut.verify(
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

        self.sut.verify(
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
        """Oko in Modern: banned, with the id and the name of the server (the API
        name, as the cache has no row), not the one the list wrote"""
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
                "cards": [{"apiId": "oko", "name": "Oko", "reason": "banned"}],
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

        self.sut.verify(
            self._tournament(CardGame.YUGIOH, CardFormat.YUGIOH_ADVANCED),
            [_card("89631139", "Blue-Eyes", 3)],
        )

    def test_the_distinct_ids_are_asked_once_each(self):
        """A card in two sections is one id in the question"""
        self.ygoprodeck.get_banlist.return_value = {
            "1": YugiohCard(api_id="1", name="A"),
            "2": YugiohCard(api_id="2", name="B"),
        }

        self.sut.verify(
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
                self.sut.verify(self._tournament(game, card_format), [_card("x", "X")])

        for client in (self.tcgdex, self.scryfall, self.ygoprodeck):
            self.assertEqual(client.method_calls, [])

    @staticmethod
    def _digimon_card(api_id: str, name: str, card_type: str) -> Card:
        """What digimoncard.io answers of a card."""
        return Card(
            game=CardGame.DIGIMON,
            api_id=api_id,
            name=name,
            image_url="",
            type=card_type,
            set_name="BT-01",
        )

    def test_digimon_a_digi_egg_in_the_main_and_five_copies_are_refused(self):
        """The API says which card is a Digi-Egg; both refusals come in one 409"""
        self.digimon.get_cards.return_value = [
            self._digimon_card("BT1-001", "Yokomon", "Digi-Egg"),
            self._digimon_card("BT1-010", "Agumon", "Digimon"),
        ]

        refusal = self._refusal(
            self._tournament(CardGame.DIGIMON, CardFormat.DIGIMON_STANDARD),
            [_card("BT1-001", "Yokomon", 4), _card("BT1-010", "Agumon", 5)],
        )

        self.assertEqual(
            [(c["apiId"], c["reason"]) for c in refusal.details["cards"]],
            [("BT1-001", "digi_egg_in_main"), ("BT1-010", "over_copy_limit")],
        )
        self.digimon.get_cards.assert_called_once_with(["BT1-001", "BT1-010"])

    def test_digimon_a_legal_deck_passes_with_the_api_name(self):
        """No refusal, and a card the cache lacks takes the name of the API"""
        self.digimon.get_cards.return_value = [self._digimon_card("BT1-010", "Agumon", "Digimon")]

        known = self.sut.verify(
            self._tournament(CardGame.DIGIMON, CardFormat.DIGIMON_STANDARD),
            [_card("BT1-010", "typed by the client", 4)],
        )

        self.assertEqual([card.name for card in known], ["Agumon"])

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
                    self.sut.verify(tournament, [_card("x", "X")])

                self.assertEqual(ctx.exception.status_code, 502)
                self.assertEqual(ctx.exception.reason, "card_api_unavailable")

    def test_the_reprint_request_failing_is_also_a_502(self):
        """The second Pokémon request is covered by the same answer"""
        self.tcgdex.get_printings.return_value = {
            "sv01-196": _printing("sv01-196", "Ultra Ball", "Trainer", mark="G", standard=False)
        }
        self.tcgdex.get_legal_names.side_effect = requests.ConnectionError("down")

        with self.assertRaises(BadGatewayException):
            self.sut.verify(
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


def _row(game: CardGame, api_id: str, name: str, image: str, lang: str = "pt") -> Card:
    """A row of the card cache."""
    return Card(
        game=game,
        api_id=api_id,
        name=name,
        image_url=image,
        type="Normal",
        set_name="Set",
        lang=lang,
    )


FORGED_IMAGE = "https://evil.example/forged.jpg"


class TestTheListAsTheServerKnowsIt(TestCase):
    """B1: the name and the picture of a sent card are the server's, never the body's"""

    def setUp(self):
        self.tcgdex = MagicMock()
        self.scryfall = MagicMock()
        self.ygoprodeck = MagicMock()
        self.cards_repo = MagicMock()
        self.cards_repo.get_many.return_value = {}
        self.tcgdex.get_legal_names.return_value = set()
        self.sut = DecklistFormatService(
            tcgdex=self.tcgdex,
            scryfall=self.scryfall,
            ygoprodeck=self.ygoprodeck,
            cards_repo=self.cards_repo,
        )

    def _forged(self, api_id: str, name: str = "Pot of Greed", qty: int = 1, section="main"):
        """A card whose name and picture the client made up."""
        return DecklistCard(
            api_id=api_id,
            name=name,
            image_url=FORGED_IMAGE,
            section=DecklistSection(section),
            qty=qty,
        )

    def test_the_cache_row_gives_the_portuguese_name_and_the_picture(self):
        """Yu-Gi-Oh!: the id of Blue-Eyes sent as Pot of Greed is stored as the
        Portuguese name of the cache, with the picture of the cache"""
        self.ygoprodeck.get_banlist.return_value = {
            "89631139": YugiohCard(api_id="89631139", name="Blue-Eyes White Dragon")
        }
        self.cards_repo.get_many.return_value = {
            "89631139": _row(
                CardGame.YUGIOH, "89631139", "Dragão Branco de Olhos Azuis", "https://x.test/a.jpg"
            )
        }

        known = self.sut.verify(
            _tournament(game=CardGame.YUGIOH, card_format=CardFormat.YUGIOH_ADVANCED),
            [self._forged("89631139", qty=40, section="main")],
        )

        self.assertEqual(
            [(c.api_id, c.name, c.image_url, c.qty, c.section.value) for c in known],
            [
                (
                    "89631139",
                    "Dragão Branco de Olhos Azuis",
                    "https://x.test/a.jpg",
                    40,
                    "main",
                )
            ],
        )

    def test_the_name_of_the_row_is_the_one_searched_by_not_the_english_one(self):
        """The row holds the Portuguese name and the English one beside it: the
        list keeps the first, as the deck builder shows it"""
        self.scryfall.get_legalities.return_value = {
            "forest": MagicCard(api_id="forest", name="Forest", legalities={"modern": "legal"})
        }
        self.cards_repo.get_many.return_value = {
            "forest": _row(
                CardGame.MAGIC, "forest", "Floresta", "https://x.test/f.jpg"
            ).model_copy(update={"name_en": "Forest"})
        }

        known = self.sut.verify(
            _tournament(game=CardGame.MAGIC, card_format=CardFormat.MAGIC_MODERN),
            [self._forged("forest")],
        )

        self.assertEqual(known[0].name, "Floresta")

    def test_with_no_cache_row_the_name_is_the_one_of_the_api_and_there_is_no_picture(self):
        """The picture the client wrote is not kept: an empty one, until a search stores the card"""
        self.scryfall.get_legalities.return_value = {
            "forest": MagicCard(api_id="forest", name="Forest", legalities={"modern": "legal"})
        }

        known = self.sut.verify(
            _tournament(game=CardGame.MAGIC, card_format=CardFormat.MAGIC_MODERN),
            [self._forged("forest", name="Oko, Thief of Crowns", qty=60)],
        )

        self.assertEqual([(c.name, c.image_url, c.qty) for c in known], [("Forest", "", 60)])

    def test_pokemon_names_come_from_the_printing_and_the_cache(self):
        """Dreepy sent as Pikachu is Dreepy; with a Portuguese cache row, the row's name"""
        self.tcgdex.get_printings.return_value = {
            "sv06-128": _printing("sv06-128", "Dreepy", mark="H"),
            "sv01-196": _printing("sv01-196", "Ultra Ball", "Trainer", mark="G", standard=True),
        }
        self.cards_repo.get_many.return_value = {
            "sv01-196": _row(CardGame.POKEMON, "sv01-196", "Ultra Bola", "https://x.test/u.webp")
        }

        known = self.sut.verify(
            _tournament(game=CardGame.POKEMON, card_format=CardFormat.POKEMON_STANDARD),
            [self._forged("sv06-128", name="Pikachu", qty=4), self._forged("sv01-196", qty=4)],
        )

        self.assertEqual(
            [(c.name, c.image_url) for c in known],
            [("Dreepy", ""), ("Ultra Bola", "https://x.test/u.webp")],
        )

    def test_the_refusal_names_the_card_as_the_server_does(self):
        """The 409 says Oko (the API), and Floresta (the cache) for the row,
        whatever the list called them"""
        self.scryfall.get_legalities.return_value = {
            "oko": MagicCard(api_id="oko", name="Oko", legalities={"modern": "banned"}),
            "forest": MagicCard(api_id="forest", name="Forest", legalities={"modern": "banned"}),
        }
        self.cards_repo.get_many.return_value = {
            "forest": _row(CardGame.MAGIC, "forest", "Floresta", "https://x.test/f.jpg")
        }

        with self.assertRaises(ConflictException) as refusal:
            self.sut.verify(
                _tournament(game=CardGame.MAGIC, card_format=CardFormat.MAGIC_MODERN),
                [self._forged("oko", name="Plains"), self._forged("forest", name="Island")],
            )

        self.assertEqual(
            [(c["apiId"], c["name"]) for c in refusal.exception.details["cards"]],
            [("oko", "Oko"), ("forest", "Floresta")],
        )

    def test_a_card_the_server_knows_nothing_of_keeps_the_name_it_came_with(self):
        """Refused as unknown, in the words of the one who sent it: nothing else to say"""
        self.scryfall.get_legalities.return_value = {}

        with self.assertRaises(ConflictException) as refusal:
            self.sut.verify(
                _tournament(game=CardGame.MAGIC, card_format=CardFormat.MAGIC_MODERN),
                [self._forged("nope", name="Made Up")],
            )

        self.assertEqual(refusal.exception.details["cards"][0]["name"], "Made Up")

    def test_games_with_no_check_take_the_cache_row_where_there_is_one(self):
        """Lorcana: the card of the cache is stored with the name of the cache; a
        card the cache lacks keeps the name the screen sent, since nothing knows
        better, and has no picture, since the address is not to be believed"""
        self.cards_repo.get_many.return_value = {
            "crd_1": _row(CardGame.LORCANA, "crd_1", "Elsa - Snow Queen", "https://x.test/e.avif")
        }

        known = self.sut.verify(
            _tournament(game=CardGame.LORCANA, card_format=CardFormat.LORCANA_CORE),
            [self._forged("crd_1", name="Mickey"), self._forged("crd_2", name="Mickey Mouse")],
        )

        self.assertEqual(
            [(c.name, c.image_url) for c in known],
            [("Elsa - Snow Queen", "https://x.test/e.avif"), ("Mickey Mouse", "")],
        )
        for client in (self.tcgdex, self.scryfall, self.ygoprodeck):
            self.assertEqual(client.method_calls, [])

    def test_no_game_keeps_the_address_of_a_card_the_server_knows_nothing_of(self):
        """C1: no cache row and no name on an API: the name stays the client's, the
        address of the client never does, and the card is not refused"""
        for game, card_format in (
            (CardGame.LORCANA, CardFormat.LORCANA_CORE),
            (CardGame.ONE_PIECE, CardFormat.ONE_PIECE_STANDARD),
            (CardGame.RIFTBOUND, CardFormat.RIFTBOUND_STANDARD),
        ):
            with self.subTest(game=game.value):
                known = self.sut.verify(
                    _tournament(game=game, card_format=card_format),
                    [self._forged("made-up", name="Carta do cliente", qty=3)],
                )

                self.assertEqual(
                    [(c.name, c.image_url, c.qty) for c in known], [("Carta do cliente", "", 3)]
                )

    def test_a_cache_row_decides_the_name_even_when_it_holds_no_picture(self):
        """The row's name (the one searched by) wins over the API's, picture or not"""
        self.scryfall.get_legalities.return_value = {
            "forest": MagicCard(api_id="forest", name="Forest", legalities={"modern": "legal"})
        }
        self.cards_repo.get_many.return_value = {
            "forest": _row(CardGame.MAGIC, "forest", "Floresta", "")
        }

        known = self.sut.verify(
            _tournament(game=CardGame.MAGIC, card_format=CardFormat.MAGIC_MODERN),
            [self._forged("forest")],
        )

        self.assertEqual((known[0].name, known[0].image_url), ("Floresta", ""))

    def test_an_address_of_ours_is_dropped_too_when_the_server_has_no_picture(self):
        """The local address of a picture is no picture either, where the card is unknown"""
        known = self.sut.verify(
            _tournament(game=CardGame.LORCANA, card_format=CardFormat.LORCANA_CORE),
            [
                DecklistCard(
                    api_id="made-up",
                    name="Carta",
                    image_url="/cards/lorcana/made-up/image",
                    section=DecklistSection.MAIN,
                    qty=1,
                )
            ],
        )

        self.assertEqual(known[0].image_url, "")

    def test_the_cache_is_read_once_for_the_distinct_ids_after_the_apis_answer(self):
        """One read for the whole list, once the API has answered, so no
        transaction of the cache waits on a slow API"""
        order = MagicMock()
        order.attach_mock(self.scryfall.get_legalities, "api")
        order.attach_mock(self.cards_repo.get_many, "cache")
        self.scryfall.get_legalities.return_value = {
            "forest": MagicCard(api_id="forest", name="Forest", legalities={"modern": "legal"})
        }

        self.sut.verify(
            _tournament(game=CardGame.MAGIC, card_format=CardFormat.MAGIC_MODERN),
            [self._forged("forest"), self._forged("forest", section="side")],
        )

        self.assertEqual([call[0] for call in order.mock_calls], ["api", "cache"])
        self.cards_repo.get_many.assert_called_once_with(CardGame.MAGIC, ["forest"])

    def test_the_order_and_the_other_fields_of_the_list_are_kept(self):
        """Same cards in the same order, with their copies and sections"""
        self.ygoprodeck.get_banlist.return_value = {
            "1": YugiohCard(api_id="1", name="A"),
            "2": YugiohCard(api_id="2", name="B"),
        }

        known = self.sut.verify(
            _tournament(game=CardGame.YUGIOH, card_format=CardFormat.YUGIOH_ADVANCED),
            [
                self._forged("2", qty=3),
                self._forged("1", qty=2, section="side"),
                self._forged("2", qty=1, section="extra"),
            ],
        )

        self.assertEqual(
            [(c.api_id, c.name, c.qty, c.section.value) for c in known],
            [("2", "B", 3, "main"), ("1", "A", 2, "side"), ("2", "B", 1, "extra")],
        )
