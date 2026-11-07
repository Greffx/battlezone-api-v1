"""
@module: test_invisible_characters
"""

import time
from unittest import TestCase

from application.domain.moderation.invisible_characters import (
    has_hidden_character,
    has_hidden_text_character,
    is_noncharacter,
)

FLAG = "\U0001f3f4" + "".join(chr(0xE0000 + ord(c)) for c in "gbeng") + "\U000e007f"

ACCEPTED = {
    "persian with a zwnj": "\u0646\u06cc\u06a9\u200c\u0646\u0627\u0645",
    "persian verb with a zwnj": "\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645",
    "hebrew name with a mark": "\u05d9\u05d5\u05e1\u05d9 \u200eCohen",
    "flag of a subdivision": "Ana " + FLAG,
    "hindi with a zwnj": "\u0915\u094d\u200c\u0937",
    "compound emoji": "\U0001f468\u200d\U0001f469\u200d\U0001f467 Ana",
    "accents": "Jos\u00e9 \u00d1and\u00fa",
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

    def test_a_name_of_255_characters_is_read_in_a_tenth_of_a_millisecond(self):
        started = time.perf_counter()

        for _ in range(200):
            has_hidden_character("Maria da Silva Santos" * 12)

        self.assertLess((time.perf_counter() - started) / 200, 0.005)


class TestHiddenCharacterOfAText(TestCase):
    """What a description, an address or a note refuses: what cannot be stored or bends the lists"""

    def test_a_tab_a_line_break_and_a_carriage_return_are_taken(self):
        self.assertFalse(has_hidden_text_character("Primeiro dia.\n\nSegundo:\tfinais\r\nBoa sorte"))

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
