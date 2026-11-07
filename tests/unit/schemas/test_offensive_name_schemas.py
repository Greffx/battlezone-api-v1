"""
@module: test_offensive_name_schemas

Every schema that writes a public name refuses an offensive one with the error type
`offensive_name` (the screens read the type, never the sentence) and takes an ordinary one.
"""

from datetime import datetime
from unittest import TestCase

from pydantic import ValidationError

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

# Field in the body (the camelCase of the JSON), and a function that builds the body with it.
CASES = {
    "signup username": (
        "username",
        lambda name: UserRequest.model_validate(
            {"username": name, "password": "12345678", "phone": "51999999999", "email": "a@b.com"}
        ),
    ),
    "social signup username": (
        "username",
        lambda name: SocialSignupRequest.model_validate(
            {"ticket": "t", "username": name, "phone": "51999999999", "accountType": "player"}
        ),
    ),
    "player name": ("name", lambda name: CustomizationUpdateRequest.model_validate({"name": name})),
    "organizer name": ("name", lambda name: OrganizerRequest.model_validate({"name": name})),
    "organizer update name": (
        "name",
        lambda name: OrganizerUpdateRequest.model_validate({"name": name}),
    ),
    "company name": (
        "name",
        lambda name: CompanyRequest.model_validate(
            {"name": name, "cnpj": "12345678000199", "address": ADDRESS}
        ),
    ),
    "company update name": (
        "name",
        lambda name: CompanyUpdateRequest.model_validate({"name": name}),
    ),
    "tournament name": (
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
    "tournament update name": (
        "name",
        lambda name: TournamentUpdateRequest.model_validate({"name": name}),
    ),
    "saved decklist name": (
        "name",
        lambda name: SavedDecklistCreateRequest.model_validate({"name": name, "game": "magic"}),
    ),
    "saved decklist update name": (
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
                self.assertEqual(error["msg"], "The name has an offensive word.")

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
        # What a form refuses first on its own account: it is a 422 all the same, but not the
        # type of this filter. Every other pair must end in `offensive_name`.
        own_refusal = {
            "player name": {
                "zero width space",
                "soft hyphen",
                "right to left override",
                "word joiner",
                "byte order mark",
                "backspace",
                "delete",
                "line separator",
                "paragraph separator",
            },
            "saved decklist name": {"backspace"},
            "saved decklist update name": {"backspace"},
        }

        for label, (field, build) in CASES.items():
            for variation, name in hidden.items():
                with self.subTest(label, variation=variation):
                    with self.assertRaises(ValidationError) as caught:
                        build(name)

                    error = caught.exception.errors()[0]
                    self.assertEqual(error["loc"], (field,))

                    if variation not in own_refusal.get(label, set()):
                        self.assertEqual(error["type"], "offensive_name")

    def test_a_name_with_the_joiner_of_an_emoji_is_taken(self):
        family = "\U0001F469\u200d\U0001F469\u200d\U0001F467 Cards \U0001F525\u2764\ufe0f"

        for label in ("company name", "saved decklist name", "tournament name"):
            with self.subTest(label):
                CASES[label][1](family)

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
