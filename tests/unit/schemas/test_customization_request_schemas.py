"""
@module: test_customization_request_schemas
"""

from unittest import TestCase
from unittest.mock import MagicMock, patch

from pydantic import ValidationError

from api.schemas import customization_request_schemas
from api.schemas.customization_request_schemas import (
    MAX_BIO_RAW_FACTOR,
    CustomizationUpdateRequest,
    refuse_empty_name,
    refuse_hidden,
    refuse_swearing_then_hidden,
)
from application.domain.moderation.offensive_names import locate_offense



def _locate_without_a_clock(text):
    """`locate_offense` with a budget no machine runs over: the place, not the speed, is tested."""
    return locate_offense(text, budget=60)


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
    # The edges of the ranges the first version listed, and what a list of ranges missed.
    "last C1 control": "a" + chr(0x9F) + "b",
    "right-to-left mark": "a" + chr(0x200F) + "b",
    "last bidi isolate": "a" + chr(0x2069) + "b",
    "soft hyphen": "a" + chr(0xAD) + "b",
    "arabic letter mark": "a" + chr(0x61C) + "b",
    "invisible times": "a" + chr(0x2061) + "b",
    "deprecated format": "a" + chr(0x206A) + "b",
    "mongolian vowel separator": "a" + chr(0x180E) + "b",
    "tag letter": "a" + chr(0xE0041) + "b",
    "cancel tag": "a" + chr(0xE007F) + "b",
    "NEL at the edge": "ab" + NEL,
    "line separator at the edge": chr(0x2028) + "ab",
    "paragraph separator at the edge": "ab" + chr(0x2029),
}

# Not a control, not a format: each one is a letter, a mark or a symbol that prints as nothing.
HOLLOW_TEXTS = {
    "hangul filler": chr(0x3164) * 2,
    "halfwidth hangul filler": chr(0xFFA0) * 2,
    "hangul choseong and jungseong fillers": chr(0x115F) + chr(0x1160),
    "khmer inherent vowels": chr(0x17B4) + chr(0x17B5),
    "braille blank": chr(0x2800) * 2,
    "soft hyphens": chr(0xAD) * 2,
    "combining grapheme joiners": chr(0x34F) * 2,
    "variation selectors": chr(0xFE0F) * 2,
    "tags": chr(0xE0020) + chr(0xE0041),
    "combining marks": chr(0x301) * 2,
    "joiners": ZWJ * 2,
    "zero width spaces": ZWSP * 2,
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

        self.assertEqual(
            request.model_fields_set,
            {"background", "border", "frame", "title", "emblems", "bio", "favorite_decklist_id"},
        )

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

    def test_the_bio_refuses_what_a_long_text_refuses(self):
        """A bio is held to the rule of the long texts, not to the one of a name: a control, a bidi
        that embeds or isolates, a tag that is no flag. The marks and the joiners of a name in
        Hebrew or of an emoji are taken, and so is the zero width space, as in a description."""
        for label in (
            "text then a bidi override",
            "C1 control first",
            "bidi isolate",
            "DEL",
            "C0 control",
            "last C1 control",
            "last bidi isolate",
            "tag letter",
            "cancel tag",
            "NEL at the edge",
        ):
            with self.subTest(label):
                with self.assertRaises(ValidationError) as caught:
                    CustomizationUpdateRequest.model_validate(
                        {"bio": "oi " + INVISIBLE_TEXTS[label]}
                    )

                self.assertEqual(caught.exception.errors()[0]["type"], "hidden_characters")

    def test_the_bio_takes_the_marks_the_joiners_and_the_line_separators(self):
        for label in (
            "left-to-right mark",
            "right-to-left mark",
            "zero width non-joiner",
            "zero width space inside",
            "soft hyphen",
        ):
            with self.subTest(label):
                text = "oi " + INVISIBLE_TEXTS[label]

                self.assertEqual(CustomizationUpdateRequest.model_validate({"bio": text}).bio, text)

    def test_the_bio_takes_the_formats_a_name_refuses(self):
        """The rule of the long texts: the word joiner, the byte order mark, the arabic letter
        mark, the invisible operators, the deprecated formats, the mongolian vowel separator and a
        run of zero width spaces are refused in a name and taken, as sent, in a bio."""
        for label in (
            "word joiner",
            "byte order mark",
            "arabic letter mark",
            "invisible times",
            "deprecated format",
            "mongolian vowel separator",
            "two zero width spaces",
        ):
            with self.subTest(label):
                text = "oi " + INVISIBLE_TEXTS[label]

                self.assertEqual(CustomizationUpdateRequest.model_validate({"bio": text}).bio, text)

    def test_the_line_and_the_paragraph_separators_are_a_space_in_a_bio(self):
        for text, expected in (
            ("x" + chr(0x2028) + "y", "x y"),
            ("x" + chr(0x2029) + "y", "x y"),
            ("x" + chr(0x2028) + chr(0x2029) + "\n" + "y", "x y"),
        ):
            with self.subTest(text=ascii(text)):
                self.assertEqual(
                    CustomizationUpdateRequest.model_validate({"bio": text}).bio, expected
                )

    def test_a_nul_and_a_bidi_override_in_the_bio_are_hidden_characters(self):
        for text in ("x\x00y", "ab" + RLO + "cd"):
            with self.subTest(text=ascii(text)):
                with self.assertRaises(ValidationError) as caught:
                    CustomizationUpdateRequest.model_validate({"bio": text})

                self.assertEqual(caught.exception.errors()[0]["type"], "hidden_characters")

    def test_a_bio_with_a_tab_a_line_break_or_a_carriage_return_is_one_line(self):
        """Each run of them is one space, as the screen shows a bio: in a single line"""
        for text, expected in (
            ("Jogo TCG.\nMoro em Cuiab\u00e1.", "Jogo TCG. Moro em Cuiab\u00e1."),
            ("a\tb", "a b"),
            ("a\r\nb", "a b"),
            ("a\n\n\n\tb", "a b"),
            ("\n\nab\n", "ab"),
        ):
            with self.subTest(text=ascii(text)):
                self.assertEqual(
                    CustomizationUpdateRequest.model_validate({"bio": text}).bio, expected
                )

    def test_the_runs_of_line_breaks_count_as_one_space_for_the_limit_of_the_bio(self):
        text = ("x" * 79 + "\n\n\n") * 2

        self.assertEqual(len(text.strip()), 161)
        self.assertEqual(
            CustomizationUpdateRequest.model_validate({"bio": text}).bio,
            "x" * 79 + " " + "x" * 79,
        )

    def test_the_bio_refuses_them_at_the_edge_where_the_trim_would_take_them_off(self):
        for text in (NEL + "ab", "ab" + NEL):
            with self.subTest(text=text):
                with self.assertRaises(ValidationError):
                    CustomizationUpdateRequest.model_validate({"bio": text})

    def test_a_lone_surrogate_in_the_bio_or_in_the_name_is_refused(self):
        """It is not a character: storing it fails with a UnicodeEncodeError, a 500"""
        lone = chr(0xD800)

        for body in ({"bio": "ab" + lone}, {"bio": lone + "ab"}, {"name": "ab" + lone}):
            with self.subTest(body=body):
                with self.assertRaises(ValidationError):
                    CustomizationUpdateRequest.model_validate(body)

    def test_a_name_with_no_visible_character_is_refused(self):
        for label, text in HOLLOW_TEXTS.items():
            with self.subTest(label):
                with self.assertRaises(ValidationError):
                    CustomizationUpdateRequest.model_validate({"name": text})

    def test_a_name_needs_two_visible_characters_not_one_and_a_mark(self):
        for text in ("a" + chr(0xFE0F), "a" + chr(0x301), "a" + chr(0x34F), "a" + ZWJ):
            with self.subTest(text=text):
                with self.assertRaises(ValidationError):
                    CustomizationUpdateRequest.model_validate({"name": text})

    def test_a_bio_with_no_visible_character_is_refused_and_not_stored_as_empty(self):
        for label, text in HOLLOW_TEXTS.items():
            with self.subTest(label):
                with self.assertRaises(ValidationError):
                    CustomizationUpdateRequest.model_validate({"bio": text})

    def test_a_blank_bio_is_still_a_way_to_clear_it(self):
        for text in ("", "   ", None):
            with self.subTest(text=text):
                request = CustomizationUpdateRequest.model_validate({"bio": text})

                self.assertIsNone(request.bio)
                self.assertIn("bio", request.model_fields_set)

    def test_one_visible_character_is_enough_for_a_bio_and_two_for_a_name(self):
        heart = chr(0x2764) + chr(0xFE0F)
        grin = chr(0x1F600)

        self.assertEqual(CustomizationUpdateRequest.model_validate({"bio": "a"}).bio, "a")
        self.assertEqual(
            CustomizationUpdateRequest.model_validate({"bio": "a" + chr(0xFE0F)}).bio,
            "a" + chr(0xFE0F),
        )
        self.assertEqual(CustomizationUpdateRequest.model_validate({"bio": heart}).bio, heart)
        for name in (heart + "a", grin + "a", "Zé da Conceição", "日本", "42", "a!"):
            with self.subTest(name=name):
                self.assertEqual(
                    CustomizationUpdateRequest.model_validate({"name": name}).name, name
                )

    def test_a_name_made_only_of_emoji_has_no_letter_and_is_refused(self):
        """Decision of the owner (EMOJI_ONLY_NAMES_ALLOWED in common_schemas), easy to take back"""
        for text in (chr(0x1F600) * 2, FAMILY, chr(0x2764) + chr(0xFE0F) + "!!"):
            with self.subTest(text=text):
                with self.assertRaises(ValidationError):
                    CustomizationUpdateRequest.model_validate({"name": text})

    def test_the_name_needs_two_visible_characters_even_with_joiners(self):
        for text in (ZWJ * 2, "a" + ZWJ, " a ", "a", ""):
            with self.subTest(text=text):
                with self.assertRaises(ValidationError):
                    CustomizationUpdateRequest.model_validate({"name": text})

    def test_ordinary_names_and_a_compound_emoji_are_accepted(self):
        for text in ("João", "Ana Lú", "ab", "x" * 30, "Ana " + FAMILY):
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
            len(
                CustomizationUpdateRequest.model_validate(
                    {"showcases": self._entries(16)}
                ).showcases
            ),
            16,
        )
        with self.assertRaises(ValidationError):
            CustomizationUpdateRequest.model_validate({"showcases": self._entries(17)})


class TestTheSizeComesBeforeTheFilter(TestCase):
    """A name or a bio past its limit is answered `string_too_long` before any of it is read"""

    def test_a_name_past_the_limit_is_string_too_long_with_the_limit(self):
        with self.assertRaises(ValidationError) as caught:
            CustomizationUpdateRequest.model_validate({"name": "a" * 60})

        (error,) = caught.exception.errors()
        self.assertEqual((error["type"], error["loc"]), ("string_too_long", ("name",)))
        self.assertEqual(error["ctx"], {"max_length": 30})
        self.assertEqual(error["msg"], "O nome passa de 30 caracteres.")

    def test_a_bio_past_the_limit_is_string_too_long_with_the_limit(self):
        with self.assertRaises(ValidationError) as caught:
            CustomizationUpdateRequest.model_validate({"bio": "x" * 500})

        (error,) = caught.exception.errors()
        self.assertEqual((error["type"], error["loc"]), ("string_too_long", ("bio",)))
        self.assertEqual(error["ctx"], {"max_length": 160})
        self.assertEqual(error["msg"], "A bio passa de 160 caracteres.")

    def test_a_bio_with_a_swear_word_and_past_the_limit_is_too_long_and_not_offensive(self):
        text = "puta " + "x" * 156

        self.assertEqual(len(text), 161)

        with self.assertRaises(ValidationError) as caught:
            CustomizationUpdateRequest.model_validate({"bio": text})

        (error,) = caught.exception.errors()
        self.assertEqual((error["type"], error["loc"]), ("string_too_long", ("bio",)))

    def test_a_bio_with_a_swear_word_and_a_hidden_character_is_offensive_first(self):
        with self.assertRaises(ValidationError) as caught:
            CustomizationUpdateRequest.model_validate({"bio": "puta\x00 de verdade"})

        (error,) = caught.exception.errors()
        self.assertEqual((error["type"], error["loc"]), ("offensive_name", ("bio",)))

    def test_a_name_or_a_bio_of_millions_of_characters_is_refused_before_anything_reads_it(self):
        """No clock: the replacement of the line breaks and the filters are never called"""
        for field in ("name", "bio"):
            for text in ("a " * 1_400_000, "a\n" * 1_400_000):
                breaks = MagicMock()

                with patch.object(customization_request_schemas, "BIO_LINE_BREAKS", breaks):
                    with patch.object(
                        customization_request_schemas, "refuse_offensive_text"
                    ) as swearing, patch.object(
                        customization_request_schemas, "refuse_offensive_name"
                    ) as name_swearing, patch.object(
                        customization_request_schemas, "refuse_hidden_text"
                    ) as hidden:
                        with self.assertRaises(ValidationError) as caught:
                            CustomizationUpdateRequest.model_validate({field: text})

                with self.subTest(field=field, size=len(text)):
                    self.assertEqual(caught.exception.errors()[0]["type"], "string_too_long")
                    breaks.sub.assert_not_called()
                    swearing.assert_not_called()
                    name_swearing.assert_not_called()
                    hidden.assert_not_called()

    def test_a_bio_is_refused_at_more_than_eight_times_the_limit_before_the_breaks_are_turned(self):
        self.assertEqual(MAX_BIO_RAW_FACTOR, 8)
        taken = "x" * 160 + "\n" * (8 * 160 - 160)
        refused = taken + "\n"

        self.assertEqual(len(taken), 1280)
        self.assertEqual(CustomizationUpdateRequest.model_validate({"bio": taken}).bio, "x" * 160)

        with self.assertRaises(ValidationError) as caught:
            CustomizationUpdateRequest.model_validate({"bio": refused})

        self.assertEqual(caught.exception.errors()[0]["type"], "string_too_long")

    def test_a_bio_of_the_limit_and_blanks_at_its_ends_is_taken(self):
        for text in ("x" * 160 + "   ", "   " + "x" * 160, " \n" + "x" * 160 + "\n "):
            with self.subTest(text=ascii(text[:4])):
                self.assertEqual(
                    CustomizationUpdateRequest.model_validate({"bio": text}).bio, "x" * 160
                )

    def test_a_name_of_the_limit_and_blanks_at_its_ends_is_taken_and_stored_without_them(self):
        for text in ("a" * 30 + "   ", "   " + "a" * 30, "  " + "a" * 30 + "  "):
            with self.subTest(text=ascii(text[:4])):
                self.assertEqual(
                    CustomizationUpdateRequest.model_validate({"name": text}).name, "a" * 30
                )

    def test_the_name_comes_back_without_the_blanks_and_a_value_that_is_not_text_is_left_alone(
        self,
    ):
        self.assertEqual(refuse_swearing_then_hidden("  Ana  "), "Ana")
        self.assertEqual(refuse_swearing_then_hidden(7), 7)

    def test_the_place_of_the_term_in_a_bio_counts_the_blanks_at_its_start(self):
        """The place is told on the text the filter read, with the blanks it still had"""
        with patch("api.schemas.common_schemas.locate_offense", _locate_without_a_clock):
            with self.assertRaises(ValidationError) as caught:
                CustomizationUpdateRequest.model_validate({"bio": "   Hitler"})

            error = caught.exception.errors()[0]
            self.assertEqual(
                (error["type"], error["ctx"]),
                ("offensive_name", {"excerpt": "   Hitler", "end": 9}),
            )

            with self.assertRaises(ValidationError) as caught:
                CustomizationUpdateRequest.model_validate({"bio": "Oi\n\n   Hitler  "})

            self.assertEqual(caught.exception.errors()[0]["ctx"]["end"], 12)

    def test_the_limits_themselves_are_taken(self):
        CustomizationUpdateRequest.model_validate({"name": "a" * 30, "bio": "x" * 160})

    def test_a_bio_with_a_line_separator_between_a_word_and_a_term_is_the_term(self):
        with self.assertRaises(ValidationError) as caught:
            CustomizationUpdateRequest.model_validate({"bio": "Rua" + chr(0x2028) + "Hitler"})

        self.assertEqual(caught.exception.errors()[0]["type"], "offensive_name")

    def test_a_swear_word_hidden_by_a_line_separator_is_the_swear_word_in_the_name_and_the_bio(
        self,
    ):
        for field in ("name", "bio"):
            with self.subTest(field):
                with self.assertRaises(ValidationError) as caught:
                    CustomizationUpdateRequest.model_validate(
                        {field: "Maria" + chr(0x2028) + "Puta"}
                    )

                self.assertEqual(caught.exception.errors()[0]["type"], "offensive_name")

    def test_a_short_name_is_no_visible_letter_with_the_minimum(self):
        with self.assertRaises(ValidationError) as caught:
            CustomizationUpdateRequest.model_validate({"name": "\u2800\u2800"})

        error = caught.exception.errors()[0]
        self.assertEqual((error["type"], error["ctx"]), ("no_visible_letter", {"min_visible": 2}))

    def test_the_order_in_the_bio_is_the_swear_word_then_the_hidden_character(self):
        with self.assertRaises(ValidationError) as caught:
            CustomizationUpdateRequest.model_validate({"bio": "Rua" + chr(0x2028) + "Hitler"})

        self.assertEqual(caught.exception.errors()[0]["type"], "offensive_name")
