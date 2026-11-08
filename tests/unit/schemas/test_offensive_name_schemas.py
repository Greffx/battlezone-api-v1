"""
@module: test_offensive_name_schemas

Every schema that writes a public name refuses an offensive one with the error type
`offensive_name` (the screens read the type, never the sentence) and takes an ordinary one.
"""

from datetime import datetime
from typing import Callable, NamedTuple
from unittest import TestCase
from unittest.mock import patch

from pydantic import ValidationError

from api.schemas import common_schemas
from api.schemas.company_request_schemas import CompanyRequest, CompanyUpdateRequest
from api.schemas.customization_request_schemas import CustomizationUpdateRequest
from api.schemas.organizer_request_schemas import OrganizerRequest, OrganizerUpdateRequest
from api.schemas.saved_decklist_request_schemas import (
    SavedDecklistCreateRequest,
    SavedDecklistUpdateRequest,
)
from api.schemas.social_auth_request_schemas import SocialSignupRequest
from api.schemas.tournament_request_schemas import TournamentRequest, TournamentUpdateRequest
from api.schemas.user_request_schemas import UserRequest

OFFENSIVE = "Hitler Oficial"
COMMON = "Matheus Giovani"
ADDRESS = {"street": "Rua das Flores", "city": "Porto Alegre", "state": "RS", "zipCode": "90000000"}


class Case(NamedTuple):
    """The field in the body (the camelCase of the JSON) and the function that builds the body"""

    field: str
    build: Callable[[str], object]


CASES = {
    "signup username": Case(
        "username",
        lambda name: UserRequest.model_validate(
            {"username": name, "password": "12345678", "phone": "51999999999", "email": "a@b.com"}
        ),
    ),
    "social signup username": Case(
        "username",
        lambda name: SocialSignupRequest.model_validate(
            {"ticket": "t", "username": name, "phone": "51999999999", "accountType": "player"}
        ),
    ),
    "player name": Case(
        "name", lambda name: CustomizationUpdateRequest.model_validate({"name": name})
    ),
    "organizer name": Case("name", lambda name: OrganizerRequest.model_validate({"name": name})),
    "organizer update name": Case(
        "name",
        lambda name: OrganizerUpdateRequest.model_validate({"name": name}),
    ),
    "company name": Case(
        "name",
        lambda name: CompanyRequest.model_validate(
            {"name": name, "cnpj": "12345678000199", "address": ADDRESS}
        ),
    ),
    "company update name": Case(
        "name",
        lambda name: CompanyUpdateRequest.model_validate({"name": name}),
    ),
    "tournament name": Case(
        "name",
        lambda name: TournamentRequest.model_validate(
            {
                "companyId": 1,
                "name": name,
                "game": "magic",
                "category": "cup",
                "structure": "swiss",
                "cardFormat": "magic_standard",
                "maxPlayers": 16,
                "startsAt": datetime(2026, 11, 1, 19, 0),
                "endsAt": datetime(2026, 11, 1, 23, 0),
                "registrationClosesAt": datetime(2026, 10, 31, 23, 0),
            }
        ),
    ),
    "tournament update name": Case(
        "name",
        lambda name: TournamentUpdateRequest.model_validate({"name": name}),
    ),
    "saved decklist name": Case(
        "name",
        lambda name: SavedDecklistCreateRequest.model_validate({"name": name, "game": "magic"}),
    ),
    "saved decklist update name": Case(
        "name",
        lambda name: SavedDecklistUpdateRequest.model_validate({"name": name}),
    ),
}


class TestOffensiveNameSchemas(TestCase):
    """One refusal in the same shape for every name"""

    def test_an_offensive_name_is_refused_with_the_type_pointing_at_the_field(self):
        for label, (field, build) in CASES.items():
            with self.subTest(label):
                with self.assertRaises(ValidationError) as caught:
                    build(OFFENSIVE)

                (error,) = caught.exception.errors()
                self.assertEqual(error["type"], "offensive_name")
                self.assertEqual(error["loc"], (field,))
                self.assertEqual(error["msg"], "O nome tem uma palavra ofensiva.")

    def test_the_numbers_that_are_a_code_count_in_a_name_and_not_in_a_text(self):
        for label, (_, build) in CASES.items():
            with self.subTest(label):
                with self.assertRaises(ValidationError) as caught:
                    build("Time 1488")

                self.assertEqual(caught.exception.errors()[0]["type"], "offensive_name")

    def test_a_disguised_name_is_refused_too(self):
        for label, (_, build) in CASES.items():
            with self.subTest(label):
                with self.assertRaises(ValidationError) as caught:
                    build("h 1 t l 3 r")

                self.assertEqual(caught.exception.errors()[0]["type"], "offensive_name")

    def test_a_term_hidden_by_an_invisible_character_is_refused_in_every_form(self):
        hidden = {
            "zero width space": "Hi\u200btler",
            "soft hyphen": "Hi\u00adtler",
            "right to left override": "Hit\u202eler",
            "word joiner": "Hit\u2060ler",
            "byte order mark": "Hit\ufeffler",
            "variation selector": "Hi\ufe0ftler",
            "combining grapheme joiner": "Hi\u034ftler",
            "hangul filler": "Hi\u3164tler",
            "hangul choseong filler": "Hi\u115ftler",
            "braille blank": "Hi\u2800tler",
            "khmer inherent vowel": "Hi\u17b4tler",
            "backspace": "Hi\x08tler",
            "delete": "Hi\x7ftler",
            "line separator": "Hi\u2028tler",
            "paragraph separator": "Hi\u2029tler",
            "unassigned character": "Hi\u2065tler",
            "dotless i": "H\u0131tler",
        }
        for label, (field, build) in CASES.items():
            for variation, name in hidden.items():
                with self.subTest(label, variation=variation):
                    with self.assertRaises(ValidationError) as caught:
                        build(name)

                    error = caught.exception.errors()[0]
                    self.assertEqual(error["loc"], (field,))
                    # The swear word is looked for before the hidden character, in every form
                    # (the profile and the decklist used to answer with their own refusal first)
                    self.assertEqual(error["type"], "offensive_name")

    def test_a_name_with_the_joiner_of_an_emoji_is_taken(self):
        family = "\U0001f469\u200d\U0001f469\u200d\U0001f467 Cards \U0001f525\u2764\ufe0f"

        for label in ("company name", "saved decklist name", "tournament name"):
            with self.subTest(label):
                CASES[label][1](family)

    def test_a_tab_a_line_break_or_a_control_is_refused_in_every_form_with_the_same_sentence(self):
        for label, (field, build) in CASES.items():
            for name in ("Maria\tSilva", "Maria\nSilva", "Maria\x08Silva", "Maria\u2028Silva"):
                with self.subTest(label, name=ascii(name)):
                    with self.assertRaises(ValidationError) as caught:
                        build(name)

                    (error,) = caught.exception.errors()
                    self.assertEqual(error["type"], "hidden_characters")
                    self.assertEqual(error["loc"], (field,))
                    self.assertEqual(
                        error["msg"],
                        "O texto tem tab, quebra de linha, caractere de controle ou invisível.",
                    )

    def test_a_swear_word_hidden_by_a_separator_answers_with_the_swear_word(self):
        for label, (field, build) in CASES.items():
            for name in ("Maria\u2028Puta", "Maria\u2029Puta", "Maria\x08Puta"):
                with self.subTest(label, name=ascii(name)):
                    with self.assertRaises(ValidationError) as caught:
                        build(name)

                    error = caught.exception.errors()[0]
                    self.assertEqual((error["type"], error["loc"]), ("offensive_name", (field,)))

    def test_a_name_with_no_letter_and_no_number_is_refused_in_every_form(self):
        for label, (field, build) in CASES.items():
            for name in (
                "\ufdfa" * 20,
                "!!!!!",
                ".....",
                "\U0001f525" * 5,
                "\u2605" * 5,
                "\U0001f1e7\U0001f1f7" * 3,
            ):
                with self.subTest(label, name=ascii(name)):
                    with self.assertRaises(ValidationError) as caught:
                        build(name)

                    error = caught.exception.errors()[0]
                    self.assertEqual(error["loc"], (field,))
                    self.assertEqual(error["type"], "no_visible_letter")
                    self.assertEqual(error["ctx"], {"min_visible": 2})
                    self.assertEqual(
                        error["msg"],
                        "O nome precisa de ao menos 2 caracteres e de uma letra ou número.",
                    )

    def test_a_name_with_a_symbol_and_a_number_or_an_emoji_and_a_name_is_taken(self):
        for name in ("\u26bd 1000", "\U0001f600 Ana", "12345"):
            for label, (_, build) in CASES.items():
                with self.subTest(label, name=ascii(name)):
                    build(name)

    def test_a_name_made_only_of_emoji_is_taken_when_the_owner_allows_it(self):
        with patch.object(common_schemas, "EMOJI_ONLY_NAMES_ALLOWED", True):
            for label, (_, build) in CASES.items():
                with self.subTest(label):
                    build("\U0001f525" * 5)

                    with self.assertRaises(ValidationError):
                        build("!!!!!")

    def test_names_with_a_letter_or_a_number_are_taken_whatever_their_alphabet(self):
        for name in (
            "\u0645\u062d\u0645\u062f \ufdfa",
            "\uae40\ubbfc\uc900 5",
            "\u2167 Team",
            "Time 88",
            "Maria Silva",
        ):
            for label, (_, build) in CASES.items():
                with self.subTest(label, name=ascii(name)):
                    build(name)

    def test_an_ordinary_name_is_taken(self):
        for label, (_, build) in CASES.items():
            with self.subTest(label):
                build(COMMON)

    def test_an_absent_name_in_an_update_is_not_a_name_to_check(self):
        OrganizerUpdateRequest()
        CompanyUpdateRequest()
        TournamentUpdateRequest()
        SavedDecklistUpdateRequest()
        CustomizationUpdateRequest()

    def test_the_length_rules_still_come_first(self):
        """A name too short is the length error, not the filter"""
        with self.assertRaises(ValidationError) as caught:
            CompanyUpdateRequest.model_validate({"name": "a"})

        self.assertEqual(caught.exception.errors()[0]["type"], "string_too_short")
