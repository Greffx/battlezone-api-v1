"""
@module: test_invisible_characters
"""

import time
import timeit
from unittest import TestCase

from application.domain.moderation.invisible_characters import (
    FLAG_SEQUENCES,
    FLAG_SUBDIVISIONS,
    JOINER_RANGES,
    RIGHT_TO_LEFT_RANGES,
    has_hidden_character,
    has_hidden_text_character,
    is_noncharacter,
)

BLACK_FLAG = "\U0001f3f4"
CANCEL = "\U000e007f"


def flag_of(code: str) -> str:
    """A flag of a subdivision as it is typed: the black flag, the tags of the code, the cancel."""
    return BLACK_FLAG + "".join(chr(0xE0000 + ord(letter)) for letter in code) + CANCEL


def tags(text: str) -> str:
    """The text written in tags: it prints as nothing."""
    return "".join(chr(0xE0000 + ord(letter)) for letter in text)


def letters_of(ranges: tuple) -> list:
    """Every letter of the blocks, in order."""
    return [
        chr(code) for low, high in ranges for code in range(low, high + 1) if chr(code).isalpha()
    ]


def in_ranges(char: str, ranges: tuple) -> bool:
    """Whether a character is in one of the blocks."""
    return any(low <= ord(char) <= high for low, high in ranges)


def letter_outside(ranges: tuple, below: bool, edge: int) -> str:
    """The nearest letter under (or over) a block that is in no block of the list."""
    code = edge
    step = -1 if below else 1

    while True:
        code += step
        char = chr(code)

        if char.isalpha() and not in_ranges(char, ranges):
            return char


FLAG = flag_of("gbeng")

ACCEPTED = {
    "persian with a zwnj": "\u0646\u06cc\u06a9\u200c\u0646\u0627\u0645",
    "persian verb with a zwnj": "\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645",
    "hebrew name with a mark": "\u05d9\u05d5\u05e1\u05d9 \u200eCohen",
    "flag of a subdivision": "Ana " + FLAG,
    "hindi with a zwnj": "\u0915\u094d\u200c\u0937",
    "compound emoji": "\U0001f468\u200d\U0001f469\u200d\U0001f467 Ana",
    "accents": "Jos\u00e9 \u00d1and\u00fa",
    "flag of scotland": "Ana " + flag_of("gbsct"),
    "flag of wales": "Ana " + flag_of("gbwls"),
    "two marks, a left to right and a right to left": "\u05d0\u200e\u05d1\u200f\u05d2",
    "a right to left mark alone": "\u05d9\u200f\u05d5",
    "a zwnj between a latin letter and a persian one": "a\u200c\u0646",
}

REFUSED = {
    "zwnj between latin letters": "Ana\u200cSilva",
    "zwnj at the start": "\u200cAna",
    "zwnj at the end": "Ana\u200c",
    "two zwnj": "\u0645\u06cc\u200c\u200c\u062e",
    "mark at the end": "Ana\u200e",
    "mark at the start": "\u200eAna",
    "two marks in a row": "\u05d9\u05d5\u05e1\u05d9\u200e\u200eCohen",
    "mark in a latin name": "Ana \u200eSilva",
    "three marks": "\u05d0\u200e\u05d1\u200e\u05d2\u200e\u05d3",
    "tab": "Maria\tSilva",
    "line break": "Maria\nSilva",
    "bidi override": "Maria\u202eX",
    "zero width space": "Ana\u200bX",
    "byte order mark": "Ana\ufeffX",
    "noncharacter ffff": "Ana\uffffX",
    "noncharacter fdd0": "Ana\ufdd0X",
    "noncharacter of another plane": "Ana\U0001ffffX",
    "noncharacter fffe of another plane": "Ana\U0010fffeX",
    "tag with no flag": "Ana\U000e0067",
    "the tag of a space in a flag": BLACK_FLAG + "\U000e0020" + CANCEL,
    "the last tag of the table in a flag": BLACK_FLAG + "\U000e007e" + CANCEL,
    "flag with four tags": BLACK_FLAG + tags("gben") + CANCEL,
    "flag with six tags": BLACK_FLAG + tags("gbengg") + CANCEL,
    "flag of a subdivision that is not a flag": flag_of("gbxxx"),
    "flag with the tags in capitals": flag_of("GBENG"),
    "a row of tags that spells a term": "Maria " + tags("hitler"),
    "a flag and one more tag": FLAG + chr(0xE0067),
    "zwnj after a digit": "\u0646" + "1" + "\u200c" + "\u0646",
    "zwnj before a digit": "\u0646" + "\u200c" + "1" + "\u0646",
    "zwnj after a symbol": "\u0646" + "$" + "\u200c" + "\u0646",
    "zwnj at the start of a persian name": "\u200c\u0646\u0646",
    "zwnj between latin letters with an accent": "Jos\u00e9\u200cA",
    "mark at the end of a hebrew name": "\u05d0\u05d1\u200e",
    "mark at the start of a hebrew name": "\u200e\u05d0\u05d1",
    "right to left mark at the end of a hebrew name": "\u05d0\u05d1\u200f",
    "an arabic digit does not make a name right to left": "Ana\u0663\u200eX",
    "an arabic comma does not make a name right to left": "Ana\u060c\u200eX",
    "flag with no end": "Ana\U0001f3f4\U000e0067x",
    "flag with nothing in it": "\U0001f3f4\U000e007f",
    "soft hyphen": "a\u00adb",
    "line separator": "a\u2028b",
    "lone surrogate": "x\ud800y",
}


class TestHiddenCharacterOfAName(TestCase):
    """What a public name refuses and what it takes, language by language"""

    def test_names_of_other_scripts_and_flags_are_taken(self):
        for label, name in ACCEPTED.items():
            with self.subTest(label):
                self.assertFalse(has_hidden_character(name))

    def test_what_hides_or_bends_a_name_is_refused(self):
        for label, name in REFUSED.items():
            with self.subTest(label):
                self.assertTrue(has_hidden_character(name))

    def test_there_are_sixty_six_noncharacters(self):
        self.assertEqual(sum(is_noncharacter(chr(code)) for code in range(0x110000)), 66)

    def test_a_code_point_with_no_meaning_yet_is_not_a_noncharacter(self):
        """A new emoji that this Python does not know must not be refused"""
        self.assertFalse(has_hidden_character("Ana \U0001fae8"))
        self.assertFalse(has_hidden_character("Ana\u0378"))

    def test_a_direction_mark_needs_a_letter_written_from_right_to_left(self):
        self.assertFalse(has_hidden_character("\u05d9\u200e\u05d5"))
        self.assertTrue(has_hidden_character("a\u200eb"))

    def test_a_name_of_255_characters_is_read_in_a_few_milliseconds_at_most(self):
        name = "Maria da Silva Santos" * 12
        best = min(
            timeit.repeat(
                lambda: has_hidden_character(name), timer=time.process_time, number=200, repeat=5
            )
        )

        self.assertLess(best / 200, 0.005)

    def test_the_flags_that_exist_are_the_three_of_the_united_kingdom(self):
        self.assertEqual(FLAG_SUBDIVISIONS, {"gbeng", "gbsct", "gbwls"})
        self.assertEqual(FLAG_SEQUENCES, {flag_of(code) for code in FLAG_SUBDIVISIONS})

    def test_each_edge_of_each_block_of_right_to_left_letters_takes_the_mark(self):
        """A mark is taken in a name that has a letter of the block: the first and the last letter
        of each block, and refused with the nearest letter just outside it"""
        for low, high in RIGHT_TO_LEFT_RANGES:
            letters = letters_of(((low, high),))

            for letter in (letters[0], letters[-1]):
                with self.subTest(block=hex(low), letter=hex(ord(letter))):
                    self.assertFalse(has_hidden_character(f"{letter}\u200e{letter}"))

            for outside in (
                letter_outside(RIGHT_TO_LEFT_RANGES, below=True, edge=low),
                letter_outside(RIGHT_TO_LEFT_RANGES, below=False, edge=high),
            ):
                with self.subTest(block=hex(low), outside=hex(ord(outside))):
                    self.assertTrue(has_hidden_character(f"{outside}\u200e{outside}"))

    def test_the_blocks_of_right_to_left_letters(self):
        self.assertEqual(
            RIGHT_TO_LEFT_RANGES, ((0x0590, 0x08FF), (0xFB1D, 0xFDFF), (0xFE70, 0xFEFF))
        )

    def test_each_edge_of_each_block_that_spells_with_the_zwnj_takes_it(self):
        for low, high in JOINER_RANGES:
            letters = letters_of(((low, high),))

            for letter in (letters[0], letters[-1]):
                with self.subTest(block=hex(low), letter=hex(ord(letter))):
                    self.assertFalse(has_hidden_character(f"a{letter}\u200c{letter}"))
                    self.assertFalse(has_hidden_character(f"a\u200c{letter}"))

            for outside in (
                letter_outside(JOINER_RANGES, below=True, edge=low),
                letter_outside(JOINER_RANGES, below=False, edge=high),
            ):
                with self.subTest(block=hex(low), outside=hex(ord(outside))):
                    self.assertTrue(has_hidden_character(f"a\u200c{outside}"))
                    self.assertTrue(has_hidden_character(f"{outside}\u200c{outside}"))

    def test_the_blocks_that_spell_with_the_zwnj(self):
        self.assertEqual(
            JOINER_RANGES,
            (
                (0x0600, 0x06FF),
                (0x0750, 0x077F),
                (0x08A0, 0x08FF),
                (0xFB50, 0xFDFF),
                (0xFE70, 0xFEFF),
                (0x0900, 0x0DFF),
                (0x1000, 0x109F),
                (0x1780, 0x17FF),
            ),
        )

    def test_the_zwnj_needs_a_letter_or_a_mark_on_each_side_and_looks_at_the_one_next_to_it(self):
        persian = "\u0646"

        # the character next to it decides, not the one before that
        self.assertTrue(has_hidden_character(persian + "1" + "\u200c" + persian))
        self.assertTrue(has_hidden_character(persian + "\u200c" + "1" + persian))
        self.assertFalse(has_hidden_character(persian + "\u064e" + "\u200c" + persian))
        self.assertTrue(has_hidden_character("\u200c" + persian))
        self.assertTrue(has_hidden_character(persian + "\u200c"))


class TestHiddenCharacterOfAText(TestCase):
    """What a description, an address or a note refuses: what cannot be stored or bends the lists"""

    def test_a_tab_a_line_break_and_a_carriage_return_are_taken(self):
        self.assertFalse(
            has_hidden_text_character("Primeiro dia.\n\nSegundo:\tfinais\r\nBoa sorte")
        )

    def test_the_marks_the_joiner_and_the_line_separators_are_taken(self):
        for text in ("a\u200eb", "a\u200fb", "\U0001f468\u200d\U0001f469", "a\u2028b", "a\u2029b"):
            with self.subTest(ascii(text)):
                self.assertFalse(has_hidden_text_character(text))

    def test_a_nul_another_control_a_surrogate_a_noncharacter_and_a_bidi_are_refused(self):
        for text in (
            "x\x00",
            "a\x08b",
            "a\x7fb",
            "a\x85b",
            "a\ud800b",
            "a\uffffb",
            "a\ufdd0b",
            "ab\u202ecd",
            "ab\u202acd",
            "ab\u2066cd",
            "ab\u2069cd",
        ):
            with self.subTest(ascii(text)):
                self.assertTrue(has_hidden_text_character(text))

    def test_the_three_flags_of_a_subdivision_are_taken_in_a_text(self):
        for code in sorted(FLAG_SUBDIVISIONS):
            with self.subTest(code):
                self.assertFalse(has_hidden_text_character("Torneio " + flag_of(code) + " Brasil"))

    def test_a_tag_that_is_not_part_of_one_of_the_three_flags_is_refused_in_a_text(self):
        for label, text in (
            ("a row of tags that spells a term", "Rua " + tags("hitler")),
            ("a flag with the tag of a space", BLACK_FLAG + "\U000e0020" + CANCEL),
            (
                "a flag whose last tag is the one before the cancel",
                BLACK_FLAG + "\U000e007e" + CANCEL,
            ),
            ("the first tag", "a\U000e0001"),
            ("the tag that is the base of the block", "a\U000e0000"),
            ("the cancel alone", "a" + CANCEL),
            ("a flag with four tags", BLACK_FLAG + tags("gben") + CANCEL),
            ("a flag with six tags", BLACK_FLAG + tags("gbengg") + CANCEL),
            ("a flag with no end", BLACK_FLAG + tags("gbeng")),
            ("a flag and a tag after it", flag_of("gbeng") + chr(0xE0067)),
        ):
            with self.subTest(label):
                self.assertTrue(has_hidden_text_character(text))

    def test_the_tags_of_a_flag_do_not_hide_a_tag_next_to_it(self):
        self.assertTrue(has_hidden_text_character(flag_of("gbwls") + tags("x")))
        self.assertFalse(has_hidden_text_character(flag_of("gbwls") + flag_of("gbsct")))
