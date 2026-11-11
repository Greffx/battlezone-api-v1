"""
@module: test_decklist_import
"""

import json
from unittest import TestCase
from unittest.mock import patch

from application.domain.enums.card_game import CardGame
from application.domain.enums.decklist_section import DecklistSection
from application.domain.models.card import Card
from application.domain.models.decklist_import import (
    ImportFormatError,
    Printing,
    optcg_printing_of,
    parse_import,
    printing_of,
    section_named,
    without_printing,
)

MAIN = DecklistSection.MAIN
EXTRA = DecklistSection.EXTRA
SIDE = DecklistSection.SIDE


def _read(text: str) -> list[tuple]:
    """The lines of an import as (line, name, qty, section)."""
    return [(item.line, item.name, item.qty, item.section) for item in parse_import(text)]


class TestDecklistImportLines(TestCase):
    """The text format, one card per line"""

    def test_every_way_of_writing_a_count(self):
        """4 Name, 4x Name, 4 x Name, 4X Name and the name alone (one copy)"""
        text = "4 Lightning Bolt\n3x Shock\n2 x Counterspell\n1X Opt\nBrainstorm"

        self.assertEqual(
            _read(text),
            [
                (1, "Lightning Bolt", 4, MAIN),
                (2, "Shock", 3, MAIN),
                (3, "Counterspell", 2, MAIN),
                (4, "Opt", 1, MAIN),
                (5, "Brainstorm", 1, MAIN),
            ],
        )

    def test_a_name_starting_with_x_is_not_a_count(self):
        """4 Xyz Dragon is four of "Xyz Dragon", not four of "yz Dragon" """
        self.assertEqual(_read("4 Xyz Dragon"), [(1, "Xyz Dragon", 4, MAIN)])

    def test_blank_lines_and_comments_are_skipped_but_counted(self):
        """Blank, # and // lines are left out; the numbers stay those of the text"""
        text = "# Burn\n\n// sideboard below is mine\n   \n4 Lightning Bolt\r\n  2 Shock  "

        self.assertEqual(
            _read(text), [(5, "Lightning Bolt", 4, MAIN), (6, "Shock", 2, MAIN)]
        )

    def test_a_digi_egg_header_opens_the_extra_section(self):
        """A Digimon list pasted with "Digi-Egg" or "Digi-Egg Deck" (any case, colon or not) puts
        the eggs in the EXTRA and what comes after the Main header back in the Main"""
        text = "\n".join(
            [
                "50 Agumon",
                "DIGI-EGG DECK:",
                "4 Koromon",
                "Main Deck",
                "1 Greymon",
                "digi-egg",
                "1 Botamon",
            ]
        )

        self.assertEqual(
            [(name, section) for _, name, _, section in _read(text)],
            [
                ("Agumon", MAIN),
                ("Koromon", EXTRA),
                ("Greymon", MAIN),
                ("Botamon", EXTRA),
            ],
        )
        self.assertEqual(section_named("Digi-Egg:"), EXTRA)
        self.assertEqual(section_named("Digi-Egg Deck"), EXTRA)

    def test_headers_move_the_section(self):
        """Every header, with or without a colon, in any case; Main by default"""
        text = "\n".join(
            [
                "1 A",
                "Extra Deck:",
                "1 B",
                "SIDEBOARD",
                "1 C",
                "main deck",
                "1 D",
                "Side:",
                "1 E",
                "Extra",
                "1 F",
                "Side Deck",
                "1 G",
                "Deck:",
                "1 H",
                "Main",
                "1 I",
            ]
        )

        self.assertEqual(
            [(name, section) for _, name, _, section in _read(text)],
            [
                ("A", MAIN),
                ("B", EXTRA),
                ("C", SIDE),
                ("D", MAIN),
                ("E", SIDE),
                ("F", EXTRA),
                ("G", SIDE),
                ("H", MAIN),
                ("I", MAIN),
            ],
        )

    def test_inner_spaces_are_collapsed(self):
        """Two spaces inside a name are one, so it matches the card"""
        self.assertEqual(_read("2  Lightning   Bolt"), [(1, "Lightning Bolt", 2, MAIN)])

    def test_a_count_out_of_range_names_its_line(self):
        """0 and 100 copies are refused with the line they are on; 1 and 99 are fine"""
        self.assertEqual(_read("1 A\n99 B")[1], (2, "B", 99, MAIN))

        for text, line in (("1 A\n0 B", 2), ("# x\n\n100 B", 3)):
            with self.subTest(text=text):
                with self.assertRaises(ImportFormatError) as ctx:
                    parse_import(text)

                self.assertEqual(
                    (ctx.exception.reason, ctx.exception.line), ("import_bad_quantity", line)
                )

    def test_nothing_to_read(self):
        """An empty text, or only comments, is no line at all"""
        self.assertEqual(_read(""), [])
        self.assertEqual(_read("# nada\n// nada"), [])


class TestDecklistImportJson(TestCase):
    """The JSON shapes"""

    def test_a_list_of_names(self):
        """Each name is one copy, a repeated name is one line more"""
        self.assertEqual(
            _read('["Mago Negro", "Mago Negro", "Kuriboh"]'),
            [(1, "Mago Negro", 1, MAIN), (2, "Mago Negro", 1, MAIN), (3, "Kuriboh", 1, MAIN)],
        )

    def test_a_list_of_objects(self):
        """qty defaults to 1 and section to Main; a section is read like a header"""
        text = json.dumps(
            [
                {"name": "Mago Negro", "qty": 3},
                {"name": "Dragão Negro", "qty": 2, "section": "Extra Deck"},
                {"name": "Kuriboh", "section": "side"},
                "Raigeki",
            ]
        )

        self.assertEqual(
            _read(text),
            [
                (1, "Mago Negro", 3, MAIN),
                (2, "Dragão Negro", 2, EXTRA),
                (3, "Kuriboh", 1, SIDE),
                (4, "Raigeki", 1, MAIN),
            ],
        )

    def test_an_object_by_section(self):
        """Each key is a section; positions run across them; an item's own section wins"""
        text = json.dumps(
            {
                "main": ["Mago Negro", {"name": "Kuriboh", "qty": 2}],
                "Extra": [{"name": "Dragão Negro"}],
                "sideboard": [{"name": "Raigeki", "section": "main"}],
            }
        )

        self.assertEqual(
            _read(text),
            [
                (1, "Mago Negro", 1, MAIN),
                (2, "Kuriboh", 2, MAIN),
                (3, "Dragão Negro", 1, EXTRA),
                (4, "Raigeki", 1, MAIN),
            ],
        )

    def test_a_bad_count_names_its_item(self):
        """A count out of range, or not a whole number, is refused with the item"""
        for qty in (0, 100, "3", 2.5, True, None):
            with self.subTest(qty=qty):
                text = json.dumps([{"name": "A"}, {"name": "B", "qty": qty}])

                with self.assertRaises(ImportFormatError) as ctx:
                    parse_import(text)

                self.assertEqual(
                    (ctx.exception.reason, ctx.exception.line), ("import_bad_quantity", 2)
                )

    def test_a_count_of_too_many_digits_names_its_item(self):
        """A qty of 5000 digits, either sign, is a count refused with its
        item, not JSON that cannot be read; 999 and -999 are still read"""
        message = "Item 2 has a count of more than 3 digits; a card takes 1 to 99."

        for qty in ("9" * 5000, "-" + "9" * 5000, "1000"):
            with self.subTest(digits=len(qty)):
                text = '[{"name": "A"}, {"name": "B", "qty": ' + qty + "}]"

                with self.assertRaises(ImportFormatError) as ctx:
                    parse_import(text)

                self.assertEqual(
                    (ctx.exception.reason, ctx.exception.line, str(ctx.exception)),
                    ("import_bad_quantity", 2, message),
                )

        for qty in ("999", "-999"):
            with self.subTest(qty=qty):
                with self.assertRaises(ImportFormatError) as ctx:
                    parse_import('[{"name": "B", "qty": ' + qty + "}]")

                self.assertEqual(
                    str(ctx.exception), f"Line 1 asks for {qty} copies; a card takes 1 to 99."
                )

    def test_shapes_that_are_not_a_list_of_cards(self):
        """Broken JSON, a bare value, an unknown key, a nameless item or an
        unknown section are refused as a bad format"""
        for text in (
            "[\"Mago Negro\",",
            "{not json}",
            '{"main": "Mago Negro"}',
            '{"deck list": ["Mago Negro"]}',
            "[3]",
            '[{"qty": 3}]',
            '[{"name": ""}]',
            '["   "]',
            '[{"name": "A", "section": "graveyard"}]',
            '[{"name": "A", "section": 2}]',
        ):
            with self.subTest(text=text):
                with self.assertRaises(ImportFormatError) as ctx:
                    parse_import(text)

                self.assertEqual(ctx.exception.reason, "import_bad_format")

    def test_json_is_only_tried_when_it_looks_like_json(self):
        """A plain line is never read as JSON, even with brackets later on"""
        self.assertEqual(_read("1 Ancestral [Recall]"), [(1, "Ancestral [Recall]", 1, MAIN)])
        self.assertEqual(_read('  ["Opt"]'), [(1, "Opt", 1, MAIN)])


class TestSectionNamedAndCardNamed(TestCase):
    """The two comparisons of the import"""

    def test_section_named(self):
        """Headers fold case and accents and drop the colon; others name none"""
        self.assertEqual(section_named("  SIDE deck : "), SIDE)
        self.assertEqual(section_named("Éxtra"), EXTRA)
        self.assertIsNone(section_named("Lightning Bolt"))
        self.assertIsNone(section_named("Graveyard"))

    def test_card_is_named(self):
        """Equal name or English name, ignoring case and accents; contained is not equal"""
        card = Card(
            game=CardGame.YUGIOH,
            api_id="46986414",
            name="Mago Negro",
            name_en="Dark Magician",
            image_url="https://images.ygoprodeck.com/46986414.jpg",
            type="Monster",
            set_name="LOB",
        )

        self.assertTrue(card.is_named("mago negro"))
        self.assertTrue(card.is_named("DARK MAGICIAN"))
        self.assertTrue(
            Card(**{**card.model_dump(), "name": "Relâmpago"}).is_named("relampago")
        )
        self.assertFalse(card.is_named("Mago"))
        self.assertFalse(card.is_named("Dark Magician Girl"))
        self.assertFalse(card.model_copy(update={"name_en": None}).is_named(""))


class TestExportedLists(TestCase):
    """Lists as Pokémon TCG Live and MTG Arena export them"""

    def test_category_lines_are_skipped(self):
        """"Name: N" with nothing after is neither a card nor a section"""
        text = "\n".join(
            [
                "Pokémon: 6",
                "4 Pikachu SVI 63",
                "Pokemon: 2",
                "Trainer: 4",
                "4 Nest Ball SVI 181",
                "Energy:8",
                "8 Basic Lightning Energy SVE 4",
                "Creatures: 20",
                "Lands: 24",
                "Total Cards: 60",
            ]
        )

        self.assertEqual(
            _read(text),
            [
                (2, "Pikachu SVI 63", 4, MAIN),
                (5, "Nest Ball SVI 181", 4, MAIN),
                (7, "Basic Lightning Energy SVE 4", 8, MAIN),
            ],
        )

    def test_a_category_does_not_move_the_section(self):
        """After Side, a category line keeps the lines in the Side"""
        self.assertEqual(
            _read("Side\nCreatures: 2\n2 Opt"), [(3, "Opt", 2, SIDE)]
        )

    def test_a_section_with_its_count_is_still_a_header(self):
        """"Sideboard: 15" and "Main Deck: 60" move the section"""
        self.assertEqual(
            _read("Main Deck: 60\n4 Opt\nSideboard: 15\n2 Duress"),
            [(2, "Opt", 4, MAIN), (4, "Duress", 2, SIDE)],
        )

    def test_a_card_name_with_a_colon_is_a_card(self):
        """A colon followed by more than a count is part of a name, even a
        count with something after it"""
        self.assertEqual(
            _read("1 Number 39: Utopia\nNumber 39: Utopia\nTrap: 2 Mirror Force"),
            [
                (1, "Number 39: Utopia", 1, MAIN),
                (2, "Number 39: Utopia", 1, MAIN),
                (3, "Trap: 2 Mirror Force", 1, MAIN),
            ],
        )

    def test_a_name_starting_with_a_number_is_still_a_count(self):
        """"7 Colored Fish" is seven of "Colored Fish", as the format reads it"""
        self.assertEqual(_read("7 Colored Fish"), [(1, "Colored Fish", 7, MAIN)])

    def test_without_printing_of_pokemon_tcg_live(self):
        """Set code in capitals and the number come off the end"""
        for name, bare in (
            ("Pikachu SVI 63", "Pikachu"),
            ("Mew ex PR-SV 12", "Mew ex"),
            ("Basic Lightning Energy SVE 4", "Basic Lightning Energy"),
            ("Iono PAL 185", "Iono"),
            ("Charizard ex OBF 223a", "Charizard ex"),
            ("Pikachu V SWSH TG05", "Pikachu V"),
        ):
            with self.subTest(name=name):
                self.assertEqual(without_printing(name), bare)

    def test_without_printing_of_mtg_arena(self):
        """The set in brackets and the number come off the end"""
        self.assertEqual(without_printing("Lightning Bolt (M10) 146"), "Lightning Bolt")
        self.assertEqual(without_printing("Opt (dom) 60"), "Opt")
        self.assertEqual(without_printing("Fable of the Mirror-Breaker (NEO) 141"), (
            "Fable of the Mirror-Breaker"
        ))

    def test_names_with_no_printing_are_left_alone(self):
        """No capital code and number, or no brackets, is no printing"""
        for name in (
            "Pikachu",
            "Blue-Eyes White Dragon",
            "Pikachu svi 63",
            "Pikachu SVI",
            "SVI 63",
            "Lightning Bolt (M10)",
            "Number 39: Utopia",
        ):
            with self.subTest(name=name):
                self.assertIsNone(without_printing(name))


# A list exported by Pokémon TCG Live, as a player pasted it (27/10/2026).
PTCGL_EXPORT = """Pokémon: 19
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
3 Darkness Energy MEE 15"""


class TestPokemonTcgLiveExport(TestCase):
    """The whole list a player exported from Pokémon TCG Live"""

    def test_reads_the_24_cards_of_60_copies(self):
        """The three categories are skipped, every line goes to the Main with
        its count, and each name loses its printing"""
        lines = parse_import(PTCGL_EXPORT)

        self.assertEqual(len(lines), 24)
        self.assertEqual({line.section for line in lines}, {MAIN})
        self.assertEqual(sum(line.qty for line in lines), 60)
        self.assertEqual(
            [(line.qty, without_printing(line.name)) for line in lines],
            [
                (4, "Dreepy"),
                (4, "Drakloak"),
                (3, "Dragapult ex"),
                (2, "Munkidori"),
                (2, "Budew"),
                (1, "Dunsparce"),
                (1, "Dudunsparce"),
                (1, "Meowth ex"),
                (1, "Fezandipiti ex"),
                (4, "Lillie's Determination"),
                (3, "Boss's Orders"),
                (2, "Crispin"),
                (1, "Rosa's Encouragement"),
                (1, "Judge"),
                (4, "Buddy-Buddy Poffin"),
                (4, "Poké Pad"),
                (4, "Crushing Hammer"),
                (3, "Ultra Ball"),
                (3, "Night Stretcher"),
                (1, "Unfair Stamp"),
                (2, "Risky Ruins"),
                (3, "Fire Energy"),
                (3, "Psychic Energy"),
                (3, "Darkness Energy"),
            ],
        )
        self.assertEqual([line.line for line in lines][:2], [2, 3])

    def test_curly_apostrophes_become_straight(self):
        """A phone types the curly apostrophe; the card APIs write the straight one"""
        right, left = chr(0x2019), chr(0x2018)

        self.assertEqual(
            _read(f"4 Lillie{right}s Determination MEG 119\n3 Boss{left}s Orders"),
            [(1, "Lillie's Determination MEG 119", 4, MAIN), (2, "Boss's Orders", 3, MAIN)],
        )


class TestPrintingOf(TestCase):
    """The printing at the end of an exported name"""

    def test_printing_of_both_exports(self):
        """Name, code in capitals and number; none when there is no printing"""
        self.assertEqual(
            printing_of("Dreepy TWM 128"), Printing(name="Dreepy", code="TWM", number="128")
        )
        self.assertEqual(
            printing_of("Mew ex PR-SV 12"), Printing(name="Mew ex", code="PR-SV", number="12")
        )
        self.assertEqual(
            printing_of("Opt (dom) 60"), Printing(name="Opt", code="DOM", number="60")
        )
        self.assertIsNone(printing_of("Dreepy"))


class TestImportRefusals(TestCase):
    """What the import refuses, and what it reads as a card"""

    def _refused(self, text: str, line=None) -> None:
        """The text is refused as a bad format, on that line."""
        with self.assertRaises(ImportFormatError) as ctx:
            parse_import(text)

        self.assertEqual((ctx.exception.reason, ctx.exception.line), ("import_bad_format", line))

    def test_a_section_that_is_not_a_list(self):
        """{"main": "Dreepy"} is a bad format, not one card per letter"""
        self._refused('{"main": "Dreepy"}')

    def test_a_category_needs_its_number(self):
        """"Pokémon:" with no count is no category: it is read as a card line"""
        self.assertEqual(
            _read("Pokémon:\n4 Pikachu"), [(1, "Pokémon:", 1, MAIN), (2, "Pikachu", 4, MAIN)]
        )

    def test_json_nested_too_deep(self):
        """A parser that runs out of stack is a bad format with no line, not a
        RecursionError (patched: whether json.loads overflows depends on the machine)"""
        with patch(
            "application.domain.models.decklist_import.json.loads", side_effect=RecursionError
        ):
            self._refused('["Dreepy"]')

    def test_json_nested_5000_levels_is_a_bad_format(self):
        """5000 levels of lists is refused as a bad format on any machine: where
        the parser overflows there is no line, where it does not, the line of the item"""
        with self.assertRaises(ImportFormatError) as ctx:
            parse_import("[" * 5000 + "]" * 5000)

        self.assertEqual(ctx.exception.reason, "import_bad_format")

    def test_a_control_character_names_its_line(self):
        """NUL, a vertical tab or an escape in a line are refused with the line,
        a JSON name with an escaped NUL with its item"""
        for text, line in (
            ("4 Dreepy\n4 Drak\x00loak", 2),
            ("# ok\n\x0b\n4 Dreepy", 2),
            ("4 Dreepy\x1b[0m", 1),
        ):
            with self.subTest(line=line, text=text):
                self._refused(text, line)

        self._refused('["Dreepy", "Drak\\u0000loak"]', 2)

    def test_tabs_and_every_line_break_are_fine(self):
        """A tab is spacing; \\n, \\r\\n and \\r break lines"""
        self.assertEqual(
            _read("4\tDreepy\r\n3 x\tDrakloak\r2 Dragapult ex"),
            [(1, "Dreepy", 4, MAIN), (2, "Drakloak", 3, MAIN), (3, "Dragapult ex", 2, MAIN)],
        )


class TestImportOfEmenda7(TestCase):
    """Tabs inside names, lone surrogates and counts of a thousand digits"""

    def test_a_tab_anywhere_is_a_space(self):
        """Between count and name, inside the name, before the printing"""
        self.assertEqual(
            _read("1 Dragapult\tex\n4\tDreepy\tTWM\t128\n3 Dark\tMagician"),
            [
                (1, "Dragapult ex", 1, MAIN),
                (2, "Dreepy TWM 128", 4, MAIN),
                (3, "Dark Magician", 3, MAIN),
            ],
        )
        self.assertEqual(_read('["Dark\\tMagician"]'), [(1, "Dark Magician", 1, MAIN)])

    def test_a_lone_surrogate_is_refused_with_its_line(self):
        """In the text or in a JSON name, a lone surrogate is a bad format"""
        for text, line in (
            ("4 Dreepy\n4 Drak\ud800loak", 2),
            ('["Dreepy", "Drak\\udc00loak"]', 2),
        ):
            with self.subTest(line=line):
                with self.assertRaises(ImportFormatError) as ctx:
                    parse_import(text)

                self.assertEqual(
                    (ctx.exception.reason, ctx.exception.line), ("import_bad_format", line)
                )

    def test_a_count_is_read_by_its_value(self):
        """Zeros in front do not count: 099, 0099 and 5000 zeros then 99 are 99"""
        for digits in ("099", "0099", "0" * 5000 + "99"):
            with self.subTest(digits=len(digits)):
                self.assertEqual(_read(f"{digits} Dreepy"), [(1, "Dreepy", 99, MAIN)])

    def test_a_count_of_too_many_digits_is_out_of_range(self):
        """5000 nines is a count out of 1-99 on its line, not a 500, and the
        refusal says no number the player did not write"""
        over = "asks for more than 99 copies; a card takes 1 to 99."

        for text, line, message in (
            ("9" * 5000 + " Dreepy", 1, f"Line 1 {over}"),
            ("1 A\n" + "9" * 5000 + " Dreepy", 2, f"Line 2 {over}"),
            ("# x\n1000 Dreepy", 2, f"Line 2 {over}"),
            ("0150 Dreepy", 1, "Line 1 asks for 150 copies; a card takes 1 to 99."),
            ("0000 Dreepy", 1, "Line 1 asks for 0 copies; a card takes 1 to 99."),
        ):
            with self.subTest(text=text[:12], line=line):
                with self.assertRaises(ImportFormatError) as ctx:
                    parse_import(text)

                self.assertEqual(
                    (ctx.exception.reason, ctx.exception.line, str(ctx.exception)),
                    ("import_bad_quantity", line, message),
                )


class TestOnePieceCodes(TestCase):
    """The One Piece lists: OPTCGSim writes 1xOP01-001, other tools 4 OP01-025."""

    def test_a_count_glued_to_the_code(self):
        """1xOP01-001 and 4xOP01-016 are a count and a code, with or without a space"""
        self.assertEqual(
            _read("1xOP01-001\n4xOP01-016\n4x OP01-017\n4 x OP01-018\n4X OP01-019"),
            [
                (1, "OP01-001", 1, MAIN),
                (2, "OP01-016", 4, MAIN),
                (3, "OP01-017", 4, MAIN),
                (4, "OP01-018", 4, MAIN),
                (5, "OP01-019", 4, MAIN),
            ],
        )

    def test_a_count_glued_to_the_code_of_every_kind_of_set(self):
        """Starter decks (ST), extra boosters (EB), premium boosters (PRB: three
        letters) and promos (P: no digits) are codes too"""
        self.assertEqual(
            _read("1xST01-001\n3xEB01-001\n2xPRB01-001\n4xP-001"),
            [
                (1, "ST01-001", 1, MAIN),
                (2, "EB01-001", 3, MAIN),
                (3, "PRB01-001", 2, MAIN),
                (4, "P-001", 4, MAIN),
            ],
        )

    def test_the_x_of_the_glued_count_is_either_case_and_not_optional(self):
        """2XOP01-001 is a count; digits glued to the code with no x are a name,
        as 4Alakazam is"""
        self.assertEqual(_read("2XOP01-001"), [(1, "OP01-001", 2, MAIN)])
        self.assertEqual(_read("4OP01-016"), [(1, "4OP01-016", 1, MAIN)])

    def test_a_count_and_a_code_with_a_space_and_the_code_alone(self):
        """4 OP01-025 is a count of the code; the code alone is one copy"""
        self.assertEqual(
            _read("4 OP01-025\nST01-001\nP-001\nEB01-001\nPRB01-001"),
            [
                (1, "OP01-025", 4, MAIN),
                (2, "ST01-001", 1, MAIN),
                (3, "P-001", 1, MAIN),
                (4, "EB01-001", 1, MAIN),
                (5, "PRB01-001", 1, MAIN),
            ],
        )

    def test_a_name_starting_with_x_after_a_number_is_still_a_name(self):
        """The glued form only reads a code: 4 X-Ray stays four of X-Ray."""
        self.assertEqual(_read("4 X-Ray Vision"), [(1, "X-Ray Vision", 4, MAIN)])
        self.assertEqual(_read("4xAlakazam"), [(1, "4xAlakazam", 1, MAIN)])

    def test_the_count_of_the_glued_form_is_checked_like_any_other(self):
        """0xOP01-001 and a count of more than 99 name their line"""
        for text in ("0xOP01-001", "100xOP01-001"):
            with self.subTest(text=text), self.assertRaises(ImportFormatError) as ctx:
                parse_import(text)

            self.assertEqual((ctx.exception.reason, ctx.exception.line), ("import_bad_quantity", 1))

    def test_only_ascii_digits_make_a_code(self):
        """B7: the digits of other scripts (Arabic-Indic here) are no code and no count"""
        arabic = "\u0660\u0661"
        self.assertIsNone(optcg_printing_of(f"OP{arabic}-001"))
        self.assertIsNone(optcg_printing_of(f"OP01-{arabic}1"))
        self.assertEqual(_read(f"1xOP{arabic}-001"), [(1, f"1xOP{arabic}-001", 1, MAIN)])
        self.assertEqual(_read(f"{arabic}xOP01-001"), [(1, f"{arabic}xOP01-001", 1, MAIN)])

    def test_optcg_printing_of(self):
        """The code alone has no name; a name before it is kept; no code is None"""
        self.assertEqual(
            optcg_printing_of("OP01-001"), Printing(name="", code="OP01-001", number="")
        )
        self.assertEqual(
            optcg_printing_of("Nami OP01-016"), Printing(name="Nami", code="OP01-016", number="")
        )
        self.assertEqual(
            optcg_printing_of("Monkey.D.Luffy ST01-001"),
            Printing(name="Monkey.D.Luffy", code="ST01-001", number=""),
        )
        self.assertEqual(optcg_printing_of("P-001"), Printing(name="", code="P-001", number=""))

    def test_optcg_printing_of_a_name_with_no_code(self):
        """Names, Pokémon printings and near-codes are not One Piece codes"""
        for name in ("Nami", "Dreepy TWM 128", "OP01-01", "op01-001", "OP01-0011", "Nami OP01"):
            with self.subTest(name=name):
                self.assertIsNone(optcg_printing_of(name))
