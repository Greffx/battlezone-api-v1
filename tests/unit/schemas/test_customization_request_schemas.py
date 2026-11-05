"""
@module: test_customization_request_schemas
"""

from unittest import TestCase

from pydantic import ValidationError

from api.schemas.customization_request_schemas import (
    CustomizationUpdateRequest,
    refuse_empty_name,
    refuse_hidden,
)

ZWSP = chr(0x200B)
ZWJ = chr(0x200D)
RLO = chr(0x202E)
NEL = chr(0x85)
WOMAN = chr(0x1F469)
GIRL = chr(0x1F467)
# Three emoji joined by two ZWJ: one family on the screen, five code points.
FAMILY = WOMAN + ZWJ + WOMAN + ZWJ + GIRL

INVISIBLE_TEXTS = {
    "two zero width spaces": ZWSP * 2,
    "text then a bidi override": "ab" + RLO,
    "C1 control first": NEL + "ab",
    "zero width space inside": "a" + ZWSP + "b",
    "line separator": "a" + chr(0x2028) + "b",
    "paragraph separator": "a" + chr(0x2029) + "b",
    "bidi isolate": "a" + chr(0x2066) + "b",
    "word joiner": "a" + chr(0x2060) + "b",
    "byte order mark": "a" + chr(0xFEFF) + "b",
    "zero width non-joiner": "a" + chr(0x200C) + "b",
    "left-to-right mark": "a" + chr(0x200E) + "b",
    "DEL": "a" + chr(0x7F) + "b",
    "C0 control": "a" + chr(7) + "b",
    "tab": "a\tb",
}


class TestNullsInThePatch(TestCase):
    """`null` clears what can be cleared and is refused where there is nothing to clear"""

    def test_null_is_refused_in_the_fields_that_cannot_be_empty(self):
        for field in ("name", "dimPercent", "accent", "motion", "showcases"):
            with self.subTest(field):
                with self.assertRaises(ValidationError):
                    CustomizationUpdateRequest.model_validate({field: None})

    def test_null_still_clears_the_slots_the_emblems_the_bio_and_the_favorite(self):
        body = {
            "background": None,
            "border": None,
            "frame": None,
            "title": None,
            "emblems": None,
            "bio": None,
            "favoriteDecklistId": None,
        }

        request = CustomizationUpdateRequest.model_validate(body)

        self.assertEqual(request.model_fields_set, {
            "background", "border", "frame", "title", "emblems", "bio", "favorite_decklist_id"
        })

    def test_a_field_not_sent_is_not_in_the_set(self):
        request = CustomizationUpdateRequest.model_validate({"accent": 0})

        self.assertEqual(request.model_fields_set, {"accent"})
        self.assertEqual(request.accent, 0)


class TestNameAndBio(TestCase):
    """No invisible character, no text-direction character"""

    def test_the_name_refuses_invisible_and_direction_characters(self):
        for label, text in INVISIBLE_TEXTS.items():
            with self.subTest(label):
                with self.assertRaises(ValidationError):
                    CustomizationUpdateRequest.model_validate({"name": text})

    def test_the_bio_refuses_the_same_characters(self):
        for label, text in INVISIBLE_TEXTS.items():
            with self.subTest(label):
                with self.assertRaises(ValidationError):
                    CustomizationUpdateRequest.model_validate({"bio": "oi " + text})

    def test_the_name_needs_two_visible_characters_even_with_joiners(self):
        for text in (ZWJ * 2, "a" + ZWJ, " a ", "a", ""):
            with self.subTest(text=text):
                with self.assertRaises(ValidationError):
                    CustomizationUpdateRequest.model_validate({"name": text})

    def test_ordinary_names_and_a_compound_emoji_are_accepted(self):
        for text in ("João", "Ana Lú", "ab", "x" * 30, FAMILY, "Ana " + FAMILY):
            with self.subTest(text=text):
                request = CustomizationUpdateRequest.model_validate({"name": text})

                self.assertEqual(request.name, text)

    def test_the_bio_accepts_a_compound_emoji_and_is_trimmed(self):
        request = CustomizationUpdateRequest.model_validate({"bio": "  oi " + FAMILY + "  "})

        self.assertEqual(request.bio, "oi " + FAMILY)

    def test_the_limits_of_the_name_and_of_the_bio(self):
        self.assertEqual(
            CustomizationUpdateRequest.model_validate({"bio": "x" * 160}).bio, "x" * 160
        )
        for body in ({"name": "x" * 31}, {"bio": "x" * 161}):
            with self.subTest(body=body):
                with self.assertRaises(ValidationError):
                    CustomizationUpdateRequest.model_validate(body)

    def test_the_validators_answer_the_same_text_when_it_is_fine(self):
        self.assertEqual(refuse_hidden("João"), "João")
        self.assertEqual(refuse_hidden(7), 7)
        self.assertEqual(refuse_empty_name("ab"), "ab")


class TestShowcasesBound(TestCase):
    """The list has a ceiling, so a huge one is not read"""

    @staticmethod
    def _entries(count: int) -> list:
        return [{"key": "stats", "visible": True}] * count

    def test_sixteen_entries_reach_the_service_and_seventeen_do_not(self):
        self.assertEqual(
            len(CustomizationUpdateRequest.model_validate({"showcases": self._entries(16)}).showcases),
            16,
        )
        with self.assertRaises(ValidationError):
            CustomizationUpdateRequest.model_validate({"showcases": self._entries(17)})
