"""
@module: test_cards_import

CardsService.import_list: a pasted list turned into the cards of a deck.
The search itself is tested in test_cards_service; here it is replaced, and
what is checked is which card of its answer each line takes.
"""

import json
from unittest import TestCase
from unittest.mock import MagicMock, patch

from application.domain.enums.card_game import CardGame
from application.domain.enums.decklist_section import DecklistSection
from application.domain.models.card import Card
from application.domain.models.decklist_import import Printing
from application.services.cards_service import CardsService
from utils.exceptions.common_exceptions import BadGatewayException, UnprocessableException

MAIN = DecklistSection.MAIN
EXTRA = DecklistSection.EXTRA
SIDE = DecklistSection.SIDE


def _card(
    api_id: str, name: str, name_en: str = None, game=CardGame.YUGIOH, card_type: str = "Monster"
) -> Card:
    """A card as the search answers it."""
    return Card(
        game=game,
        api_id=api_id,
        name=name,
        name_en=name_en,
        image_url=f"https://images.ygoprodeck.com/{api_id}.jpg",
        type=card_type,
        set_name="LOB",
    )


DARK_MAGICIAN = _card("46986414", "Mago Negro", "Dark Magician")
DARK_MAGICIAN_GIRL = _card("38033121", "Garota Maga Negra", "Dark Magician Girl")
KURIBOH = _card("40640057", "Kuriboh")
BLUE_EYES = _card("89631139", "Dragão Branco de Olhos Azuis", "Blue-Eyes White Dragon")


class TestCardsImport(TestCase):
    """Test class for CardsService.import_list"""

    def setUp(self):
        self.printings = MagicMock()
        self.printings.find.return_value = None
        self.sut = CardsService(repo=MagicMock(), clients={}, printings=self.printings)
        patcher = patch.object(CardsService, "search")
        self.search = patcher.start()
        self.addCleanup(patcher.stop)
        self.search.return_value = [DARK_MAGICIAN_GIRL, DARK_MAGICIAN, KURIBOH, BLUE_EYES]

    def _import(self, text: str, game: CardGame = CardGame.YUGIOH) -> tuple[list, list]:
        """The cards as (apiId, section, qty) and the lines not found as (line, name)."""
        result = self.sut.import_list(game, text)

        return (
            [(card.api_id, card.section, card.qty) for card in result.cards],
            [(line.line, line.name) for line in result.not_found],
        )

    def test_a_name_takes_the_card_of_that_exact_name(self):
        """Equal name in Portuguese or in English, any case or accent; the card
        is answered with the name, picture and section of the deck"""
        result = self.sut.import_list(
            CardGame.YUGIOH, "3 dark magician\n1 DRAGAO BRANCO DE OLHOS AZUIS"
        )

        self.assertEqual(
            [card.model_dump() for card in result.cards],
            [
                {
                    "api_id": "46986414",
                    "name": "Mago Negro",
                    "image_url": "https://images.ygoprodeck.com/46986414.jpg",
                    "section": MAIN,
                    "qty": 3,
                    "oracle_name": None,
                },
                {
                    "api_id": "89631139",
                    "name": "Dragão Branco de Olhos Azuis",
                    "image_url": "https://images.ygoprodeck.com/89631139.jpg",
                    "section": MAIN,
                    "qty": 1,
                    "oracle_name": None,
                },
            ],
        )
        self.assertEqual(result.not_found, [])

    def test_no_equal_name_is_not_found_and_nothing_is_guessed(self):
        """A name only contained in others, or not there at all, goes to
        notFound with its line; the look-alike is not taken"""
        self.search.side_effect = lambda game, term: (
            [DARK_MAGICIAN_GIRL, DARK_MAGICIAN] if "dark" in term.lower() else []
        )

        cards, not_found = self._import("# deck\n2 Dark Magi\n1 Kuriboh\n3 Dark Magician")

        self.assertEqual(cards, [("46986414", MAIN, 3)])
        self.assertEqual(not_found, [(2, "Dark Magi"), (3, "Kuriboh")])

    def test_the_first_equal_card_in_the_order_of_the_search_wins(self):
        """Two printings of the same name: the one the search put first"""
        reprint = _card("99999999", "Kuriboh")
        self.search.return_value = [DARK_MAGICIAN, reprint, KURIBOH]

        cards, _ = self._import("Kuriboh")

        self.assertEqual(cards, [("99999999", MAIN, 1)])

    def test_each_distinct_name_is_searched_once_in_order(self):
        """Repeated names, in any case, cost one search; long names are cut to
        the 60 characters the cache term holds"""
        long_name = "A" * 70
        self.search.return_value = []

        self._import(f"Kuriboh\nkuriboh\nSide\nKURIBOH\n{long_name}\nMago Negro")

        self.assertEqual(
            [call.args for call in self.search.call_args_list],
            [
                (CardGame.YUGIOH, "Kuriboh"),
                (CardGame.YUGIOH, "A" * 70),
                (CardGame.YUGIOH, "Mago Negro"),
            ],
        )

    def test_the_same_card_in_one_section_adds_up(self):
        """Same card twice in a section is one card; in another section it is
        another card; a Portuguese and an English name of one card add up too"""
        cards, _ = self._import(
            "2 Kuriboh\n1 Mago Negro\nSide\n1 Kuriboh\nMain\n1 kuriboh\n1 Dark Magician"
        )

        self.assertEqual(
            cards,
            [("40640057", MAIN, 3), ("46986414", MAIN, 2), ("40640057", SIDE, 1)],
        )

    def test_copies_added_past_99_name_the_line(self):
        """Adding up to 99 is fine, past it is a 422 that names the line (Magic,
        whose Main has no ceiling)"""
        cards, _ = self._import("98 Kuriboh\n1 Kuriboh", CardGame.MAGIC)
        self.assertEqual(cards, [("40640057", MAIN, 99)])

        with self.assertRaises(UnprocessableException) as ctx:
            self.sut.import_list(CardGame.MAGIC, "98 Kuriboh\n# x\n2 Kuriboh")

        self.assertEqual(ctx.exception.reason, "import_bad_quantity")
        self.assertEqual(ctx.exception.details, {"line": 3})

    def test_a_count_out_of_range_is_a_422_with_the_line(self):
        """0 or 100 copies on a line: 422 naming it, before any search"""
        for text, line in (("1 Kuriboh\n0 Mago Negro", 2), ("100 Kuriboh", 1)):
            with self.subTest(text=text):
                with self.assertRaises(UnprocessableException) as ctx:
                    self.sut.import_list(CardGame.YUGIOH, text)

                self.assertEqual(ctx.exception.status_code, 422)
                self.assertEqual(ctx.exception.reason, "import_bad_quantity")
                self.assertEqual(ctx.exception.details, {"line": line})

        self.search.assert_not_called()

    def test_a_section_the_game_has_not_is_a_422_that_names_it(self):
        """Pokémon has only a Main: Side and Extra lines are refused before any
        search; Yu-Gi-Oh! takes all three"""
        with self.assertRaises(UnprocessableException) as ctx:
            self.sut.import_list(CardGame.POKEMON, "4 Pikachu\nSide\n1 Mew\nExtra\n1 Eevee")

        self.assertEqual(ctx.exception.reason, "section_not_in_game")
        self.assertEqual(ctx.exception.details, {"line": 3, "sections": ["extra", "side"]})
        self.search.assert_not_called()

        cards, _ = self._import("Kuriboh\nExtra\nKuriboh\nSide\nKuriboh")
        self.assertEqual([section for _, section, _ in cards], [MAIN, EXTRA, SIDE])

    def test_a_bad_json_is_a_422(self):
        """A JSON that is not a list of cards is refused as a bad format"""
        with self.assertRaises(UnprocessableException) as ctx:
            self.sut.import_list(CardGame.YUGIOH, '{"cemiterio": ["Kuriboh"]}')

        self.assertEqual(ctx.exception.reason, "import_bad_format")
        self.assertIsNone(ctx.exception.details)

    def test_json_imports_like_the_lines(self):
        """The JSON shapes go through the same lookup"""
        cards, not_found = self._import(
            '{"main": ["Kuriboh", "Kuriboh", {"name": "Nada", "qty": 2}], '
            '"extra": [{"name": "Mago Negro", "qty": 3}]}'
        )

        self.assertEqual(cards, [("40640057", MAIN, 2), ("46986414", EXTRA, 3)])
        self.assertEqual(not_found, [(3, "Nada")])

    def test_more_than_200_distinct_entries_is_a_422(self):
        """200 distinct names are looked up; 201 are refused before any search"""
        self.search.return_value = []
        names = [f"Card {n}" for n in range(200)]

        _, not_found = self._import("\n".join(names + ["card 0"]))
        self.assertEqual(len(not_found), 201)
        self.assertEqual(self.search.call_count, 200)

        self.search.reset_mock()
        with self.assertRaises(UnprocessableException) as ctx:
            self.sut.import_list(CardGame.YUGIOH, "\n".join(names + ["Card 200"]))

        self.assertEqual(ctx.exception.reason, "import_too_many_cards")
        self.assertEqual(ctx.exception.details, {"limit": 200})
        self.search.assert_not_called()

    def test_a_text_past_20_kb_is_a_422_before_reading_it(self):
        """20 KB of UTF-8 is read; one byte more (an accent is two) is refused"""
        self.search.return_value = []
        self.assertEqual(self._import("#" * 20 * 1024), ([], []))

        with self.assertRaises(UnprocessableException) as ctx:
            self.sut.import_list(CardGame.YUGIOH, "#" * (20 * 1024 - 1) + "é")

        self.assertEqual(ctx.exception.reason, "import_text_too_long")
        self.assertEqual(ctx.exception.details, {"limit": 20 * 1024})
        self.search.assert_not_called()

    def test_a_bad_json_item_names_its_position(self):
        """An item with no name is a bad format with the position as the line"""
        with self.assertRaises(UnprocessableException) as ctx:
            self.sut.import_list(CardGame.YUGIOH, '["Kuriboh", {"qty": 2}]')

        self.assertEqual(ctx.exception.reason, "import_bad_format")
        self.assertEqual(ctx.exception.details, {"line": 2})

    def test_a_control_character_or_a_deep_json_is_a_422(self):
        """Never a 500: import_bad_format, with the line where there is one"""
        with self.assertRaises(UnprocessableException) as ctx:
            self.sut.import_list(CardGame.YUGIOH, "4 Kuriboh\n1 Kuri\x00boh")

        self.assertEqual(ctx.exception.reason, "import_bad_format")
        self.assertEqual(ctx.exception.details, {"line": 2})

        # Where json.loads overflows the stack there is no line, where it does not
        # the item has one: the machine decides, so only the reason is checked.
        with self.assertRaises(UnprocessableException) as ctx:
            self.sut.import_list(CardGame.YUGIOH, "[" * 5000 + "]" * 5000)

        self.assertEqual(ctx.exception.reason, "import_bad_format")

        with patch(
            "application.domain.models.decklist_import.json.loads", side_effect=RecursionError
        ):
            with self.assertRaises(UnprocessableException) as ctx:
                self.sut.import_list(CardGame.YUGIOH, '["Kuriboh"]')

        self.assertEqual(ctx.exception.reason, "import_bad_format")
        self.assertIsNone(ctx.exception.details)

        self.search.assert_not_called()

    def test_a_name_shorter_than_three_letters_is_not_searched(self):
        """"Io" and "x" go to notFound with no search; "Mew" is searched"""
        self.search.return_value = []

        _, not_found = self._import("Io\n2 x\nMew")

        self.assertEqual(not_found, [(1, "Io"), (2, "x"), (3, "Mew")])
        self.assertEqual([call.args[1] for call in self.search.call_args_list], ["Mew"])

    def test_a_lone_surrogate_or_a_huge_count_is_a_422(self):
        """Never a 500: the size check counts a lone surrogate, the parser refuses it"""
        for text, reason in (
            ("4 Kuriboh\n1 Kuri\ud800boh", "import_bad_format"),
            ("9" * 5000 + " Kuriboh", "import_bad_quantity"),
        ):
            with self.subTest(reason=reason):
                with self.assertRaises(UnprocessableException) as ctx:
                    self.sut.import_list(CardGame.YUGIOH, text)

                self.assertEqual(ctx.exception.reason, reason)

    def test_the_api_down_is_not_a_card_not_found(self):
        """The 502 of the search reaches the caller; no line is called not found"""
        self.search.side_effect = BadGatewayException("down", reason="card_api_unavailable")

        with self.assertRaises(BadGatewayException):
            self.sut.import_list(CardGame.YUGIOH, "Kuriboh")

    def test_nothing_to_import(self):
        """Only comments: nothing searched, nothing found, nothing missing"""
        self.assertEqual(self._import("# vazio\n\n"), ([], []))
        self.search.assert_not_called()


PIKACHU = _card("sv1-63", "Pikachu", game=CardGame.POKEMON)
PIKACHU_EX = _card("sv1-64", "Pikachu ex", game=CardGame.POKEMON)
BOLT = _card("m10-146", "Lightning Bolt", game=CardGame.MAGIC)


class TestCardsImportOfExports(TestCase):
    """Names written with the printing at the end, as the exports write them"""

    def setUp(self):
        self.printings = MagicMock()
        self.printings.find.return_value = None
        self.sut = CardsService(repo=MagicMock(), clients={}, printings=self.printings)
        patcher = patch.object(CardsService, "search")
        self.search = patcher.start()
        self.addCleanup(patcher.stop)
        # Searching the whole exported name finds nothing, as the APIs answer it.
        self.search.side_effect = lambda game, term: (
            [] if any(char.isdigit() for char in term) else [PIKACHU_EX, PIKACHU, BOLT]
        )

    def _searched(self) -> list[str]:
        """The terms searched, in order."""
        return [call.args[1] for call in self.search.call_args_list]

    def test_the_name_without_its_printing_is_looked_up_first(self):
        """PTCGL and MTGA lines search the name before the printing, and the
        whole name is never searched when that finds the card"""
        result = self.sut.import_list(CardGame.MAGIC, "4 Lightning Bolt (M10) 146")
        self.assertEqual([(c.api_id, c.qty) for c in result.cards], [("m10-146", 4)])
        self.assertEqual(self._searched(), ["Lightning Bolt"])

        self.search.reset_mock()
        text = "\n".join(["Pokémon: 5", "4 Pikachu SVI 63", "1 Pikachu ex PR-SV 12"])
        result = self.sut.import_list(CardGame.POKEMON, text)

        self.assertEqual(
            [(c.api_id, c.name, c.qty) for c in result.cards],
            [("sv1-63", "Pikachu", 4), ("sv1-64", "Pikachu ex", 1)],
        )
        self.assertEqual(result.not_found, [])
        self.assertEqual(self._searched(), ["Pikachu", "Pikachu ex"])

    def test_the_whole_name_is_tried_when_the_bare_one_finds_no_card(self):
        """A card really named with what looks like a printing is found by the
        whole name, searched after the bare one found no card of its name"""
        printed = _card("x-1", "Pikachu SVI 63", game=CardGame.POKEMON)
        self.search.side_effect = lambda game, term: (
            [printed] if term == "Pikachu SVI 63" else [PIKACHU_EX]
        )

        result = self.sut.import_list(CardGame.POKEMON, "Pikachu SVI 63")

        self.assertEqual([c.api_id for c in result.cards], ["x-1"])
        self.assertEqual(self._searched(), ["Pikachu", "Pikachu SVI 63"])

    def test_the_bare_name_must_be_equal_too(self):
        """Without the printing the name still has to be a card: "Pika" finds
        nothing, nor does the whole name, and the line goes to notFound as it
        was written"""
        result = self.sut.import_list(CardGame.POKEMON, "2 Pika SVI 63")

        self.assertEqual(result.cards, [])
        self.assertEqual(
            [(line.line, line.name) for line in result.not_found], [(1, "Pika SVI 63")]
        )
        self.assertEqual(self._searched(), ["Pika", "Pika SVI 63"])

    def test_a_name_with_no_printing_is_searched_once(self):
        """A name that ends in no printing is searched as written, once"""
        self.search.side_effect = lambda game, term: []

        result = self.sut.import_list(CardGame.POKEMON, "Pikachu svi 63")

        self.assertEqual(len(result.not_found), 1)
        self.assertEqual(self._searched(), ["Pikachu svi 63"])

    def test_the_bare_name_shares_the_search_of_the_same_name(self):
        """"Pikachu SVI 63" and "Pikachu" in one list search "Pikachu" once,
        and add up as the same card"""
        result = self.sut.import_list(CardGame.POKEMON, "\n".join(["Pikachu SVI 63", "2 pikachu"]))

        self.assertEqual([(c.api_id, c.qty) for c in result.cards], [("sv1-63", 3)])
        self.assertEqual(self._searched(), ["Pikachu"])

    def test_the_printing_of_the_line_comes_first(self):
        """A line with its printing takes the exact printing when there is
        one, and no name is searched; the same printing twice is looked up once"""
        exact = _card("sv06-128", "Dreepy", game=CardGame.POKEMON)
        self.printings.find.return_value = exact

        result = self.sut.import_list(
            CardGame.POKEMON, "\n".join(["4 Dreepy TWM 128", "1 dreepy TWM 128", "Pikachu"])
        )

        self.assertEqual(
            [(c.api_id, c.qty) for c in result.cards], [("sv06-128", 5), ("sv1-63", 1)]
        )
        self.printings.find.assert_called_once_with(
            CardGame.POKEMON, Printing(name="Dreepy", code="TWM", number="128")
        )
        self.assertEqual(self._searched(), ["Pikachu"])

    def test_no_printing_found_goes_by_the_name(self):
        """No exact printing: the bare name, as before"""
        result = self.sut.import_list(CardGame.POKEMON, "4 Pikachu SVI 63")

        self.assertEqual([c.api_id for c in result.cards], ["sv1-63"])
        self.printings.find.assert_called_once()
        self.assertEqual(self._searched(), ["Pikachu"])


# The list of a real player (Pokémon TCG Live export): 60 cards.
USER_POKEMON_LIST = """Pokémon: 19
4 Dreepy TWM 128
4 Drakloak TWM 129
3 Dragapult ex TWM 130
2 Munkidori TWM 95
2 Budew ASC 16
1 Dunsparce TEF 128
1 Dudunsparce TEF 129
1 Meowth ex POR 62
1 Fezandipiti ex ASC 142

Trainer: 32
4 Lillie's Determination MEG 119
3 Boss's Orders MEG 114
2 Crispin SCR 133
1 Rosa's Encouragement POR 84
1 Judge POR 76
4 Buddy-Buddy Poffin TEF 144
4 Poké Pad POR 81
4 Crushing Hammer POR 71
3 Ultra Ball MEG 131
3 Night Stretcher ASC 196
1 Unfair Stamp TWM 165
2 Risky Ruins MEG 127

Energy: 9
3 Fire Energy MEE 10
3 Psychic Energy MEE 13
3 Darkness Energy MEE 15
"""


class TestCardsImportLimits(TestCase):
    """CardsService.import_list: a list past the most a section takes is refused whole"""

    def setUp(self):
        self.printings = MagicMock()
        self.printings.find.return_value = None
        self.sut = CardsService(repo=MagicMock(), clients={}, printings=self.printings)
        patcher = patch.object(CardsService, "search")
        self.search = patcher.start()
        self.addCleanup(patcher.stop)
        # Every name is a card of its own, so a list is as big as it is written.
        self.search.side_effect = lambda game, term: [_card(term, term, game=game)]

    def _refused(self, game: CardGame, text: str) -> dict:
        """The details of the 422 the list is refused with, `over` apart: the
        section, limit and count of the first section over."""
        details = self._refused_with_over(game, text)

        return {key: value for key, value in details.items() if key != "over"}

    def _refused_with_over(self, game: CardGame, text: str) -> dict:
        """The whole details of the 422 the list is refused with."""
        with self.assertRaises(UnprocessableException) as ctx:
            self.sut.import_list(game, text)

        self.assertEqual(ctx.exception.status_code, 422)
        self.assertEqual(ctx.exception.reason, "import_over_limit")

        return ctx.exception.details

    def test_each_section_takes_its_limit_and_not_one_more(self):
        """The limit exactly passes; one copy above is refused with the
        section, the limit and the count"""
        for game, section, limit in (
            (CardGame.POKEMON, "main", 60),
            (CardGame.YUGIOH, "main", 60),
            (CardGame.YUGIOH, "extra", 15),
            (CardGame.YUGIOH, "side", 15),
            (CardGame.ONE_PIECE, "main", 50),
            (CardGame.MAGIC, "side", 15),
            (CardGame.RIFTBOUND, "side", 8),
            (CardGame.DIGIMON, "main", 50),
            (CardGame.DIGIMON, "extra", 5),
        ):
            with self.subTest(game=game.value, section=section):
                at_limit = f"{section}\n{limit} Kuriboh"
                self.assertEqual(self.sut.import_list(game, at_limit).cards[0].qty, limit)

                details = self._refused(game, f"{section}\n{limit + 1} Kuriboh")

                self.assertEqual(details, {"section": section, "limit": limit, "count": limit + 1})

    def test_a_section_with_no_ceiling_takes_any_number(self):
        """Magic, Lorcana and Riftbound have no top for the Main"""
        text = "99 Kuriboh\n99 Mago Negro\n99 Garota Maga Negra"

        for game in (CardGame.MAGIC, CardGame.LORCANA, CardGame.RIFTBOUND):
            with self.subTest(game=game.value):
                result = self.sut.import_list(game, text)

                self.assertEqual(sum(card.qty for card in result.cards), 297)

    def test_the_count_adds_the_copies_of_all_the_cards_of_the_section(self):
        """30 and 31 copies of two cards are 61 in the Main; 30 and 30 are not"""
        self.assertEqual(
            self._refused(CardGame.POKEMON, "30 Pikachu\n31 Mew"),
            {"section": "main", "limit": 60, "count": 61},
        )
        self.assertEqual(len(self.sut.import_list(CardGame.POKEMON, "30 Pikachu\n30 Mew").cards), 2)

    def test_a_section_over_does_not_use_the_room_of_another(self):
        """16 in the Extra is refused although the Main is empty; the first
        section over, in the order of the game, is the one named"""
        self.assertEqual(
            self._refused(CardGame.YUGIOH, "Extra\n16 Mago Negro")["section"], "extra"
        )
        self.assertEqual(
            self._refused(CardGame.YUGIOH, "61 Kuriboh\nExtra\n16 Mago Negro\nSide\n16 Dragao")[
                "section"
            ],
            "main",
        )

    def test_a_card_not_found_does_not_count(self):
        """60 found and 5 not found is still 60 in the Main; the 5 are in notFound"""
        self.search.side_effect = lambda game, term: (
            [_card("1", "Kuriboh")] if term == "Kuriboh" else []
        )

        result = self.sut.import_list(CardGame.POKEMON, "60 Kuriboh\n5 Nada")

        self.assertEqual([(card.api_id, card.qty) for card in result.cards], [("1", 60)])
        self.assertEqual([(line.line, line.qty) for line in result.not_found], [(2, 5)])

    def test_a_json_list_has_the_same_limits(self):
        """Names repeated, objects with qty and an object by section all count"""
        self.assertEqual(
            self._refused(CardGame.POKEMON, json.dumps(["Pikachu"] * 61)),
            {"section": "main", "limit": 60, "count": 61},
        )
        self.assertEqual(
            self._refused(
                CardGame.YUGIOH,
                json.dumps({"main": ["Kuriboh"], "extra": [{"name": "Mago Negro", "qty": 16}]}),
            ),
            {"section": "extra", "limit": 15, "count": 16},
        )
        result = self.sut.import_list(
            CardGame.YUGIOH, json.dumps({"extra": [{"name": "Mago Negro", "qty": 15}]})
        )
        self.assertEqual(result.cards[0].qty, 15)

    def test_the_list_of_a_real_player_passes_and_one_line_more_does_not(self):
        """The 60 cards of the user's Pokémon list are taken whole; the same
        with one more card is refused with 61"""
        result = self.sut.import_list(CardGame.POKEMON, USER_POKEMON_LIST)

        self.assertEqual(sum(card.qty for card in result.cards), 60)
        self.assertEqual(result.not_found, [])
        self.assertEqual(
            self._refused(CardGame.POKEMON, USER_POKEMON_LIST + "1 Mew\n"),
            {"section": "main", "limit": 60, "count": 61},
        )

    def test_a_list_over_the_limit_is_refused_although_some_lines_were_not_found(self):
        """The cards not found do not hide the ones over: 61 found and 5 not
        found is still refused with 61"""
        self.search.side_effect = lambda game, term: (
            [_card("1", "Kuriboh")] if term == "Kuriboh" else []
        )

        self.assertEqual(
            self._refused(CardGame.POKEMON, "61 Kuriboh\n5 Nada"),
            {"section": "main", "limit": 60, "count": 61},
        )

    def test_the_message_names_the_count_the_section_and_the_limit(self):
        """The English sentence of the 422, whole: count, section, game and
        limit each in their place (different numbers, so a swap shows)"""
        with self.assertRaises(UnprocessableException) as ctx:
            self.sut.import_list(CardGame.YUGIOH, "Extra\n17 Mago Negro")

        self.assertEqual(
            str(ctx.exception), "The list has 17 cards in extra; a yugioh deck takes at most 15."
        )

    def test_every_section_over_is_named_in_over_and_the_first_one_stays_apart(self):
        """Main 61 and Extra 16 are both in `over`, in the order of the game;
        the first keeps section, limit and count at the top; the sentence says both"""
        with self.assertRaises(UnprocessableException) as ctx:
            self.sut.import_list(CardGame.YUGIOH, "61 Kuriboh\nExtra\n16 Mago Negro")

        self.assertEqual(
            ctx.exception.details,
            {
                "section": "main",
                "limit": 60,
                "count": 61,
                "over": [
                    {"section": "main", "limit": 60, "count": 61},
                    {"section": "extra", "limit": 15, "count": 16},
                ],
            },
        )
        self.assertEqual(
            str(ctx.exception),
            "The list has 61 cards in main; a yugioh deck takes at most 60. "
            "It also has 16 cards in extra (at most 15).",
        )

    def test_three_sections_over_are_all_listed(self):
        """Main, Extra and Side over: three entries"""
        details = self._refused_with_over(
            CardGame.YUGIOH, "61 Kuriboh\nExtra\n16 Mago Negro\nSide\n16 Dragao"
        )

        self.assertEqual([entry["section"] for entry in details["over"]], ["main", "extra", "side"])

    def test_one_section_over_is_a_list_of_one(self):
        """A single section over still carries `over`, with that one"""
        details = self._refused_with_over(CardGame.POKEMON, "61 Kuriboh")

        self.assertEqual(details["over"], [{"section": "main", "limit": 60, "count": 61}])


class TestCardsImportLeader(TestCase):
    """CardsService.import_list on One Piece: the Leader is set apart from the Main"""

    def setUp(self):
        self.printings = MagicMock()
        self.printings.find.return_value = None
        self.sut = CardsService(repo=MagicMock(), clients={}, printings=self.printings)
        patcher = patch.object(CardsService, "search")
        self.search = patcher.start()
        self.addCleanup(patcher.stop)
        self.search.side_effect = lambda game, term: [
            _card(
                term,
                term,
                game=game,
                card_type="Leader" if term.startswith("Leader") else "Character",
            )
        ]

    def test_the_leader_does_not_count_in_the_fifty_of_the_main(self):
        """Leader and 50 pass; Leader and 51 do not, and say 51"""
        ok = self.sut.import_list(CardGame.ONE_PIECE, "1 Leader A\n50 Nami")

        self.assertEqual(sum(card.qty for card in ok.cards), 51)

        with self.assertRaises(UnprocessableException) as ctx:
            self.sut.import_list(CardGame.ONE_PIECE, "1 Leader A\n51 Nami")

        self.assertEqual(
            ctx.exception.details,
            {
                "section": "main",
                "limit": 50,
                "count": 51,
                "over": [{"section": "main", "limit": 50, "count": 51}],
            },
        )

    def test_fifty_two_without_a_leader_is_refused(self):
        """52 copies and no Leader: refused with 52, as the Main is 50"""
        with self.assertRaises(UnprocessableException) as ctx:
            self.sut.import_list(CardGame.ONE_PIECE, "52 Nami")

        self.assertEqual(ctx.exception.details["count"], 52)

    def test_two_leaders_are_refused_as_the_leader_section(self):
        """Two Leaders, of two cards or two copies of one: section leader, limit 1"""
        for text in ("1 Leader A\n1 Leader B", "2 Leader A"):
            with self.subTest(text=text), self.assertRaises(UnprocessableException) as ctx:
                self.sut.import_list(CardGame.ONE_PIECE, text)

            self.assertEqual(ctx.exception.reason, "import_over_limit")
            self.assertEqual(
                ctx.exception.details,
                {
                    "section": "leader",
                    "limit": 1,
                    "count": 2,
                    "over": [{"section": "leader", "limit": 1, "count": 2}],
                },
            )

    def test_a_main_over_and_two_leaders_are_both_listed(self):
        """Main 51 and 2 Leaders: two entries, the Main first"""
        with self.assertRaises(UnprocessableException) as ctx:
            self.sut.import_list(CardGame.ONE_PIECE, "2 Leader A\n51 Nami")

        self.assertEqual(
            [entry["section"] for entry in ctx.exception.details["over"]], ["main", "leader"]
        )

    def test_a_leader_type_of_another_game_is_a_card_like_any_other(self):
        """Only One Piece sets the Leader apart"""
        result = self.sut.import_list(CardGame.POKEMON, "2 Leader A")

        self.assertEqual(result.cards[0].qty, 2)


class TestCardsImportOnePieceCodes(TestCase):
    """CardsService.import_list on One Piece: a line with a code takes that printing"""

    def setUp(self):
        self.printings = MagicMock()
        self.printings.find.side_effect = lambda game, printing: {
            "OP01-001": _card("OP01-001", "Roronoa Zoro", game=game, card_type="Leader"),
            "OP01-016": _card("OP01-016", "Nami", game=game, card_type="Character"),
        }.get(printing.code)
        self.sut = CardsService(repo=MagicMock(), clients={}, printings=self.printings)
        patcher = patch.object(CardsService, "search")
        self.search = patcher.start()
        self.addCleanup(patcher.stop)
        self.search.return_value = []

    def test_an_optcgsim_list_with_a_leader_enters_whole(self):
        """1xOP01-001 (the Leader) and 4xOP01-016: two cards, copies kept, the code
        not searched by name"""
        result = self.sut.import_list(CardGame.ONE_PIECE, "1xOP01-001\n4xOP01-016")

        self.assertEqual(
            [(card.api_id, card.name, card.qty) for card in result.cards],
            [("OP01-001", "Roronoa Zoro", 1), ("OP01-016", "Nami", 4)],
        )
        self.assertEqual(result.not_found, [])
        self.search.assert_not_called()

    def test_the_leader_and_fifty_pass_and_fifty_two_does_not(self):
        """The case of the user: Leader and 50 enter; Leader and 51 is over the Main"""
        ok = self.sut.import_list(CardGame.ONE_PIECE, "1xOP01-001\n50xOP01-016")

        self.assertEqual(sum(card.qty for card in ok.cards), 51)

        with self.assertRaises(UnprocessableException) as ctx:
            self.sut.import_list(CardGame.ONE_PIECE, "1xOP01-001\n51xOP01-016")

        self.assertEqual(ctx.exception.details["count"], 51)
        self.assertEqual(ctx.exception.details["limit"], 50)

    def test_a_name_and_a_code_takes_the_code(self):
        """A name and a code, 4 Nami OP01-016, is looked up as the printing OP01-016"""
        result = self.sut.import_list(CardGame.ONE_PIECE, "4 Nami OP01-016")

        self.assertEqual([(c.api_id, c.qty) for c in result.cards], [("OP01-016", 4)])
        self.printings.find.assert_called_once_with(
            CardGame.ONE_PIECE, Printing(name="Nami", code="OP01-016", number="")
        )

    def test_a_code_found_by_nobody_goes_to_not_found(self):
        """No printing and no name to search: the line is not found"""
        result = self.sut.import_list(CardGame.ONE_PIECE, "2xOP99-999")

        self.assertEqual(
            [(line.line, line.name, line.qty) for line in result.not_found], [(1, "OP99-999", 2)]
        )
        self.search.assert_not_called()

    def test_a_line_that_is_only_a_code_is_never_searched_by_name(self):
        """B6: a made-up code costs one printing lookup, not three lists by name"""
        self.sut.import_list(
            CardGame.ONE_PIECE, "\n".join(f"1xOP{n:02d}-{n:03d}" for n in range(50, 60))
        )

        self.search.assert_not_called()
        self.assertEqual(self.printings.find.call_count, 10)

    def test_a_name_with_a_missing_code_searches_the_name_alone(self):
        """Nami OP99-999 asks for Nami; the whole line is not a card name"""
        self.sut.import_list(CardGame.ONE_PIECE, "2 Nami OP99-999")

        self.assertEqual([call.args[1] for call in self.search.call_args_list], ["Nami"])

    def test_other_games_still_search_the_whole_name(self):
        """The whole name is the last try for a line without a One Piece code"""
        self.sut.import_list(CardGame.POKEMON, "2 OP99-999")

        self.assertEqual([call.args[1] for call in self.search.call_args_list], ["OP99-999"])

    def test_a_code_found_by_nobody_falls_back_to_its_name(self):
        """Nami OP99-999: the printing fails, the name Nami is searched"""
        self.search.side_effect = lambda game, term: (
            [_card("OP01-016", "Nami", game=game)] if term == "Nami" else []
        )

        result = self.sut.import_list(CardGame.ONE_PIECE, "2 Nami OP99-999")

        self.assertEqual([(c.api_id, c.qty) for c in result.cards], [("OP01-016", 2)])

    def test_the_same_code_twice_is_looked_up_once_and_added(self):
        """4xOP01-016 and 1xOP01-016: 5 copies, one lookup"""
        result = self.sut.import_list(CardGame.ONE_PIECE, "4xOP01-016\n1xOP01-016")

        self.assertEqual([(c.api_id, c.qty) for c in result.cards], [("OP01-016", 5)])
        self.printings.find.assert_called_once()

    def test_other_games_do_not_read_a_code(self):
        """A Pokémon list asks the printing of its own kind, never a One Piece code"""
        self.printings.find.side_effect = None
        self.printings.find.return_value = None

        self.sut.import_list(CardGame.POKEMON, "4 OP01-016")

        self.printings.find.assert_not_called()
