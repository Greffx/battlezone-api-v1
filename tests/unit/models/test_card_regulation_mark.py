"""
@module: test_card_regulation_mark
"""

from unittest import TestCase

from application.domain.models.card import normalize_regulation_mark


class TestNormalizeRegulationMark(TestCase):
    """The mark of a card is one capital letter, or nothing"""

    def test_a_letter_in_either_case_is_the_capital(self):
        """G, h, J"""
        for value, expected in (("G", "G"), ("h", "H"), ("J", "J"), ("j", "J"), ("a", "A")):
            with self.subTest(value=value):
                self.assertEqual(normalize_regulation_mark(value), expected)

    def test_anything_else_is_none(self):
        """The word None, a sharp s, a star, a digit, more than a letter, a NUL, a newline,
        empty, a space, and what is not even text"""
        for value in (
            "None", "ß", "★", "12", "1", "AB", "ABCDEFG", "\x00", "G\n", "\nG", "", " ", " G",
            "É", "ǅ", None, 7, 1.5, ["G"], b"G",
        ):
            with self.subTest(value=value):
                self.assertIsNone(normalize_regulation_mark(value))
