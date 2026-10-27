"""
@module: test_decklist_import
"""

import json
from unittest import TestCase

from application.domain.enums.card_game import CardGame
from application.domain.enums.decklist_section import DecklistSection
from application.domain.models.card import Card
from application.domain.models.decklist_import import (
    BAD_FORMAT_REASON,
    BAD_QUANTITY_REASON,
    ImportFormatError,
    parse_import,
    section_named,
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
                    (ctx.exception.reason, ctx.exception.line), (BAD_QUANTITY_REASON, line)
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
                    (ctx.exception.reason, ctx.exception.line), (BAD_QUANTITY_REASON, 2)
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

                self.assertEqual(ctx.exception.reason, BAD_FORMAT_REASON)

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
