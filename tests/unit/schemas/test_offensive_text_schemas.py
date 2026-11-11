"""
@module: test_offensive_text_schemas

Every free text that other users read refuses a swear word or a term of hate, with the same error
type as a name and the `loc` of its own field. A tab and a line break stay allowed in them, and a
number that is a code in a name ("1488") is a street number or a price in them.
"""

import threading
import time
import timeit
from datetime import datetime
from unittest import TestCase
from unittest.mock import patch

from pydantic import ValidationError

from api.schemas.company_request_schemas import CompanyRequest, CompanyUpdateRequest
from api.schemas.customization_request_schemas import CustomizationUpdateRequest
from api.schemas.store_credit_request_schemas import StoreCreditEntryRequest
from api.schemas.tournament_request_schemas import (
    MAX_DESCRIPTION_LENGTH,
    TournamentRequest,
    TournamentUpdateRequest,
)
from application.domain.moderation.offensive_names import (
    LOCATE_EXTEND,
    LOCATE_LEAD,
    locate_offense,
)

OFFENSIVE = "Heil Hitler white power 1488"
ADDRESS = {"street": "Rua das Flores", "city": "Porto Alegre", "state": "RS", "zipCode": "90000000"}


def _locate_without_a_clock(text):
    """`locate_offense` with a budget no machine runs over: the place, not the speed, is tested."""
    return locate_offense(text, budget=60)


def _company(**address):
    return CompanyRequest.model_validate(
        {"name": "Loja", "cnpj": "12345678000199", "address": {**ADDRESS, **address}}
    )


def _company_update(**address):
    return CompanyUpdateRequest.model_validate({"address": {**ADDRESS, **address}})


def _tournament(**fields):
    return TournamentRequest.model_validate(
        {
            "companyId": 1,
            "name": "Copa",
            "game": "magic",
            "category": "cup",
            "structure": "swiss",
            "cardFormat": "magic_standard",
            "maxPlayers": 16,
            "startsAt": datetime(2026, 11, 1, 19, 0),
            "endsAt": datetime(2026, 11, 1, 23, 0),
            "registrationClosesAt": datetime(2026, 10, 31, 23, 0),
            **fields,
        }
    )


def _prize(text):
    return {"placement": 1, "kind": "product", "description": text}


# Field, its `loc` in the 422, and a function that builds the body with a text in the field.
FIELDS = {
    "store street": (("address", "street"), lambda text: _company(street=text)),
    "store city": (("address", "city"), lambda text: _company(city=text)),
    "store street, update": (("address", "street"), lambda text: _company_update(street=text)),
    "store city, update": (("address", "city"), lambda text: _company_update(city=text)),
    "tournament description": (("description",), lambda text: _tournament(description=text)),
    "tournament description, update": (
        ("description",),
        lambda text: TournamentUpdateRequest.model_validate({"description": text}),
    ),
    "prize description": (
        ("prizes", 0, "description"),
        lambda text: _tournament(prizes=[_prize(text)]),
    ),
    "prize description, update": (
        ("prizes", 0, "description"),
        lambda text: TournamentUpdateRequest.model_validate({"prizes": [_prize(text)]}),
    ),
    "profile bio": (
        ("bio",),
        lambda text: CustomizationUpdateRequest.model_validate({"bio": text}),
    ),
    "store credit note": (
        ("note",),
        lambda text: StoreCreditEntryRequest.model_validate(
            {"amountCents": 100, "reason": "manual", "note": text}
        ),
    ),
}

# The bio is 160 characters at most; the others take these.
SENTENCES = (
    "Torneio de Pokémon TCG, inscrição R$ 20, premiação em booster",
    "Rua Pedro II, 1488",
    "Preço: R$ 14,88 por jogador",
    "Rodada 88 às 14h, 14 88 jogadores",
    "Loja do Hitchcock, Passo Fundo",
)
PARAGRAPHS = "Primeiro dia: Swiss.\n\nSegundo dia:\tfinais e top 8.\r\nBoa sorte!"


class TestOffensiveTextSchemas(TestCase):
    """One refusal in the same shape for every free text"""

    def test_an_offensive_text_is_refused_with_the_type_and_the_loc_of_its_field(self):
        for label, (loc, build) in FIELDS.items():
            with self.subTest(label):
                with self.assertRaises(ValidationError) as caught:
                    build(OFFENSIVE)

                (error,) = caught.exception.errors()
                self.assertEqual(error["type"], "offensive_name")
                self.assertEqual(error["loc"], loc)
                self.assertEqual(error["msg"], "O texto tem uma palavra ofensiva.")

    def test_a_disguised_term_in_the_middle_of_a_sentence_is_refused(self):
        for label, (loc, build) in FIELDS.items():
            for text in (
                "Venha jogar, o dono é h1tl3r mesmo",
                "Aviso: puta que pariu",
                "Evento do N A Z I S T A",
                "Hit ler",
            ):
                with self.subTest(label, text=text):
                    with self.assertRaises(ValidationError) as caught:
                        build(text)

                    self.assertEqual(caught.exception.errors()[0]["loc"], loc)

    def test_ordinary_sentences_and_numbers_that_are_codes_in_a_name_are_taken(self):
        for label, (_, build) in FIELDS.items():
            for text in SENTENCES:
                with self.subTest(label, text=text):
                    build(text)

    def test_a_tab_and_a_line_break_are_allowed_in_a_text(self):
        for label, (_, build) in FIELDS.items():
            # An address is a line and the bio, which refuses a break on its own account, is one too
            if label.startswith(("store street", "store city", "profile bio")):
                continue

            with self.subTest(label):
                build(PARAGRAPHS)

    def test_a_term_after_a_paragraph_break_is_found(self):
        for label, (loc, build) in FIELDS.items():
            with self.subTest(label):
                with self.assertRaises(ValidationError) as caught:
                    build("Boa noite\n\nPuta\nque pariu")

                self.assertEqual(caught.exception.errors()[0]["loc"], loc)

    def test_the_whole_of_a_long_description_is_read(self):
        """The term is far from the start, in each window and across the edge of two"""
        for position in (0, 100, 250, 254, 255, 256, 440, 700, 980):
            filler = "palavra de teste " * 200
            text = (filler[:position] + " heil hitler " + filler)[:MAX_DESCRIPTION_LENGTH]

            with self.subTest(position=position):
                with self.assertRaises(ValidationError) as caught:
                    _tournament(description=text)

                self.assertEqual(caught.exception.errors()[0]["loc"], ("description",))

    def test_a_clean_long_description_of_the_longest_size_is_taken(self):
        text = (
            "Torneio aberto a todos os jogadores, inscrição R$ 20, na Rua Pedro II, 1488. " * 40
        )[:MAX_DESCRIPTION_LENGTH]

        self.assertEqual(len(text), MAX_DESCRIPTION_LENGTH)
        self.assertEqual(_tournament(description=text).description, text)

    def test_the_description_of_a_tournament_is_at_most_a_thousand_characters(self):
        self.assertEqual(MAX_DESCRIPTION_LENGTH, 1000)

        for build in (
            lambda text: _tournament(description=text),
            lambda text: TournamentUpdateRequest.model_validate({"description": text}),
        ):
            build("a" * 1000)

            with self.assertRaises(ValidationError) as caught:
                build("a" * 1001)

            error = caught.exception.errors()[0]
            self.assertEqual((error["type"], error["loc"]), ("string_too_long", ("description",)))

    def test_the_longest_text_of_each_field_is_answered_at_once(self):
        """A coarse net: the cost is a name's for every 255 characters"""
        worst = "h!1|n g" * 286

        def every_field():
            _tournament(description=worst[:MAX_DESCRIPTION_LENGTH])
            _tournament(prizes=[_prize(worst[:255])])
            _company(street=worst[:255], city=worst[:120])
            CustomizationUpdateRequest.model_validate({"bio": worst[:160]})
            StoreCreditEntryRequest.model_validate(
                {"amountCents": 1, "reason": "manual", "note": worst[:255]}
            )

        best = min(timeit.repeat(every_field, timer=time.process_time, number=1, repeat=5))

        self.assertLess(best, 0.3)

    def test_sixteen_long_descriptions_in_a_row_are_answered_in_a_second(self):
        def sixteen():
            threads = [
                threading.Thread(
                    daemon=True,
                    target=_tournament,
                    kwargs={"description": ("h!1|n g" * 286)[:MAX_DESCRIPTION_LENGTH]},
                )
                for _ in range(16)
            ]

            for thread in threads:
                thread.start()

            for thread in threads:
                thread.join(timeout=20)
                self.assertFalse(thread.is_alive())

        best = min(timeit.repeat(sixteen, timer=time.process_time, number=1, repeat=3))

        self.assertLess(best, 1.0)


class TestPublicTextControls(TestCase):
    """What a text refuses besides the swear word, in each field, with the loc of the field"""

    def test_a_nul_or_a_bidi_override_is_hidden_characters_with_the_loc_of_the_field(self):
        for label, (loc, build) in FIELDS.items():
            for text in ("x\x00", "ab\u202ecd"):
                with self.subTest(label, text=ascii(text)):
                    with self.assertRaises(ValidationError) as caught:
                        build(text + " Torneio")

                    (error,) = caught.exception.errors()
                    self.assertEqual((error["type"], error["loc"]), ("hidden_characters", loc))

    def test_the_swear_word_is_told_before_the_control(self):
        for label, (_, build) in FIELDS.items():
            with self.subTest(label):
                with self.assertRaises(ValidationError) as caught:
                    build("Maria\u2028Puta")

                self.assertEqual(caught.exception.errors()[0]["type"], "offensive_name")

    def test_a_swear_word_hidden_by_a_control_is_the_swear_word_not_the_control(self):
        with self.assertRaises(ValidationError) as caught:
            _tournament(description="Boa tarde\x00 puta")

        self.assertEqual(caught.exception.errors()[0]["type"], "offensive_name")

    def test_the_place_of_the_term_is_in_the_ctx_of_the_text_and_not_in_the_one_of_a_name(self):
        text = ("palavra de teste " * 40)[:500] + " hitler " + ("palavra de teste " * 20)[:300]

        with patch("api.schemas.common_schemas.locate_offense", _locate_without_a_clock):
            with self.assertRaises(ValidationError) as caught:
                _tournament(description=text)

        context = caught.exception.errors()[0]["ctx"]
        self.assertIn("hitler", context["excerpt"])
        self.assertLessEqual(len(context["excerpt"]), LOCATE_LEAD + 50 + LOCATE_EXTEND)
        self.assertIn("end", context)

    def test_the_ctx_is_empty_when_the_place_is_not_found_in_time(self):
        with patch("api.schemas.common_schemas.locate_offense", return_value=None):
            with self.assertRaises(ValidationError) as caught:
                _tournament(description="hitler")

        self.assertNotIn("excerpt", caught.exception.errors()[0].get("ctx", {}))

    def test_the_refusal_of_a_name_has_no_ctx(self):
        with self.assertRaises(ValidationError) as caught:
            CustomizationUpdateRequest.model_validate({"name": "Hitler Oficial"})

        self.assertNotIn("ctx", caught.exception.errors()[0])

    def test_the_list_of_prizes_has_at_most_five_and_is_refused_before_any_text_is_read(self):
        prize = _prize("x" * 255)

        for count in (6, 500, 5000):
            for build in (
                lambda prizes: _tournament(prizes=prizes),
                lambda prizes: TournamentUpdateRequest.model_validate({"prizes": prizes}),
            ):
                # No clock: the text of a prize is never read, the filter is not called
                with patch(
                    "api.schemas.common_schemas.find_offense_in_text",
                    side_effect=AssertionError("read a prize"),
                ):
                    with self.assertRaises(ValidationError) as caught:
                        build([prize] * count)

                (error,) = caught.exception.errors()
                self.assertEqual((error["type"], error["loc"]), ("too_long", ("prizes",)))

    def test_five_prizes_are_taken_when_the_tournament_is_made_and_when_it_is_changed(self):
        _tournament(prizes=[_prize("Booster")] * 5)

        request = TournamentUpdateRequest.model_validate({"prizes": [_prize("Booster")] * 5})

        self.assertEqual(len(request.prizes), 5)

        with self.assertRaises(ValidationError):
            TournamentUpdateRequest.model_validate({"prizes": [_prize("Booster")] * 6})
