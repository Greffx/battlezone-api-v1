"""
@module: test_decklist_request_schemas

The address of the picture of a card sent in a decklist.
"""

import importlib.util
import sys
from unittest import TestCase
from unittest.mock import patch

from annotated_types import MaxLen
from pydantic import ValidationError

from api.schemas import decklist_request_schemas
from api.schemas.decklist_request_schemas import DecklistCardRequest
from application.domain.enums.card_game import CardGame
from application.domain.models.card import MAX_ORACLE_NAME_LENGTH, Card
from infrastructure.clients.card_results import is_storable


def _card(image_url: str, api_id: str = "89631139") -> dict:
    """The body of one card of a decklist."""
    return {
        "apiId": api_id,
        "name": "Blue-Eyes White Dragon",
        "imageUrl": image_url,
        "section": "main",
        "qty": 3,
    }


class TestImageAddress(TestCase):
    """DecklistCardRequest.https_or_our_own"""

    def test_an_empty_address_is_a_card_with_no_picture(self):
        """C2: the server answers "" for a card it has no picture of, and the screen
        sends it back as it came"""
        card = DecklistCardRequest(**_card(""))

        self.assertEqual(card.image_url, "")

    def test_an_empty_address_is_valid_in_every_section(self):
        """C2: the card with no picture is the same card in the Main, the Extra and the Side"""
        for section in ("main", "extra", "side"):
            with self.subTest(section=section):
                card = DecklistCardRequest(**{**_card(""), "section": section})

                self.assertEqual((card.image_url, card.section.value), ("", section))

    def test_an_https_address_and_our_own_are_valid(self):
        """The two that were always valid, in any case of the scheme"""
        for address in (
            "https://images.ygoprodeck.com/images/cards_small/89631139.jpg",
            "HTTPS://images.ygoprodeck.com/a.jpg",
            "/cards/yugioh/89631139/image",
            "/cards/magic/89631139/image",
        ):
            with self.subTest(address=address):
                self.assertEqual(DecklistCardRequest(**_card(address)).image_url, address)

    def test_anything_else_is_refused(self):
        """http, javascript:, a bare https://, another card's local address, a
        space and a relative path stay 422"""
        for address in (
            "http://images.ygoprodeck.com/a.jpg",
            "javascript:alert(1)",
            "https://",
            "HTTPS://",
            "/cards/yugioh/55144522/image",
            " ",
            "ftp://x.test/a.jpg",
            "images/a.jpg",
            "data:image/png;base64,AAAA",
        ):
            with self.subTest(address=address), self.assertRaises(ValidationError):
                DecklistCardRequest(**_card(address))

    def test_the_address_may_not_be_left_out(self):
        """An empty string is a value; a missing field is still a missing field"""
        body = _card("")
        del body["imageUrl"]

        with self.assertRaises(ValidationError):
            DecklistCardRequest(**body)


class TestOracleNameLength(TestCase):
    """DecklistCardRequest.oracle_name: BP-74 Emenda 6, B3 and B4"""

    def test_the_limit_is_200_and_a_name_of_exactly_that_is_accepted(self):
        """200 letters are taken, 201 are refused (not 199: the edge is the constant)"""
        self.assertEqual(MAX_ORACLE_NAME_LENGTH, 200)

        card = DecklistCardRequest(**{**_card(""), "oracleName": "a" * 200})

        self.assertEqual(len(card.oracle_name), 200)

        with self.assertRaises(ValidationError):
            DecklistCardRequest(**{**_card(""), "oracleName": "a" * 201})

    def test_the_limit_is_counted_in_characters_not_in_bytes(self):
        """200 characters of 3 and 4 bytes fit"""
        for letter in ("€", "😀"):
            with self.subTest(letter=letter):
                card = DecklistCardRequest(**{**_card(""), "oracleName": letter * 200})

                self.assertEqual(len(card.oracle_name), 200)

    def test_the_schema_takes_its_limit_from_the_constant_the_catalog_uses(self):
        """The field's own limit is the constant (`is_storable` reads the same one, in
        `test_oracle_name_limit`): both ends on one number, with no module read again"""
        self.assertEqual(
            DecklistCardRequest.model_fields.get("oracle_name").metadata,
            [MaxLen(MAX_ORACLE_NAME_LENGTH)],
        )

    def test_a_copy_of_the_schema_made_with_the_constant_at_7_takes_7_and_refuses_8(self):
        """The schema module is run once more under another name (the one the process uses is not
        touched), with the constant at 7: a number written in the field instead of the constant
        would still take 200"""
        spec = importlib.util.spec_from_file_location(
            "decklist_request_schemas_probe", decklist_request_schemas.__file__
        )
        probe = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = probe
        self.addCleanup(sys.modules.pop, spec.name)

        with patch("application.domain.models.card.MAX_ORACLE_NAME_LENGTH", 7):
            spec.loader.exec_module(probe)

        probe.DecklistCardRequest(**{**_card(""), "oracleName": "a" * 7})

        with self.assertRaises(ValidationError):
            probe.DecklistCardRequest(**{**_card(""), "oracleName": "a" * 8})

        self.assertIsNot(probe.DecklistCardRequest, DecklistCardRequest)
        card = DecklistCardRequest(**{**_card(""), "oracleName": "a" * 200})
        self.assertEqual(len(card.oracle_name), 200)

    def test_is_storable_takes_its_limit_from_the_same_constant(self):
        """With the constant at 7, a card whose key has 7 letters is stored and one of 8 is not"""
        card = Card(
            game=CardGame.MAGIC, api_id="1", name="a" * 7, image_url="", type="T", set_name="S"
        )

        with patch("infrastructure.clients.card_results.MAX_ORACLE_NAME_LENGTH", 7):
            self.assertTrue(is_storable(card))
            self.assertFalse(is_storable(card.model_copy(update={"name": "a" * 8})))
