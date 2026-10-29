"""
@module: test_tournament_request_schemas
"""

from datetime import datetime, timedelta, timezone
from unittest import TestCase

from pydantic import ValidationError

from api.schemas.tournament_request_schemas import (
    DEFAULT_RADIUS_KM,
    MAX_RADIUS_KM,
    TournamentRequest,
    TournamentSearchRequest,
    TournamentUpdateRequest,
)

BRASILIA = timezone(timedelta(hours=-3))


def _payload(**overrides) -> dict:
    """Build the smallest valid body for a tournament."""
    data = {
        "companyId": 1,
        "name": "Copa Ferro",
        "game": "magic",
        "category": "cup",
        "structure": "swiss",
        "cardFormat": "magic_standard",
        "maxPlayers": 16,
        "startsAt": datetime(2026, 11, 1, 19, 0),
        "endsAt": datetime(2026, 11, 1, 23, 0),
        "registrationClosesAt": datetime(2026, 10, 31, 23, 0),
    }
    data.update(overrides)

    return data


class TestTournamentRequestDates(TestCase):
    """The stored columns carry no zone, so the schema has to settle it"""

    def test_a_date_without_a_zone_is_kept_as_typed(self):
        """The web form sends wall clock time and it must survive untouched"""
        request = TournamentRequest(**_payload())

        self.assertEqual(request.starts_at, datetime(2026, 11, 1, 19, 0))

    def test_a_date_with_an_offset_lands_on_the_platform_timezone(self):
        """19:00 in Brasilia stays 19:00, whatever timezone the server runs on"""
        request = TournamentRequest(
            **_payload(startsAt=datetime(2026, 11, 1, 19, 0, tzinfo=BRASILIA))
        )

        self.assertEqual(request.starts_at, datetime(2026, 11, 1, 19, 0))

    def test_a_date_in_utc_is_converted_and_not_just_stripped(self):
        """22:00 UTC is 19:00 here; dropping the zone alone would store 22:00"""
        request = TournamentRequest(
            **_payload(startsAt=datetime(2026, 11, 1, 22, 0, tzinfo=timezone.utc))
        )

        self.assertEqual(request.starts_at, datetime(2026, 11, 1, 19, 0))
        self.assertIsNone(request.starts_at.tzinfo)


class TestTournamentCashback(TestCase):
    """The announced store credit is money, so it follows the entry fee rules"""

    def test_a_body_without_a_cashback_announces_zero(self):
        """Most tournaments give nothing back and should not have to say so"""
        request = TournamentRequest(**_payload())

        self.assertEqual(request.cashback, 0)

    def test_the_cashback_arrives_in_cents(self):
        """Ten reais back is 1000, the same unit entry_fee is stored in"""
        request = TournamentRequest(**_payload(cashback=1000))

        self.assertEqual(request.cashback, 1000)

    def test_a_negative_cashback_is_refused(self):
        """Giving back less than nothing is not an offer"""
        with self.assertRaises(ValidationError):
            TournamentRequest(**_payload(cashback=-1))

    def test_an_update_without_a_cashback_leaves_it_alone(self):
        """None is what tells the service to keep the stored value"""
        request = TournamentUpdateRequest(name="Copa Ferro")

        self.assertIsNone(request.cashback)

    def test_an_update_may_withdraw_the_cashback(self):
        """Zero is a value the organizer can type and not an omission"""
        request = TournamentUpdateRequest(cashback=0)

        self.assertEqual(request.cashback, 0)

    def test_a_negative_cashback_is_refused_on_an_update_too(self):
        """The floor holds on both routes"""
        with self.assertRaises(ValidationError):
            TournamentUpdateRequest(cashback=-1)


class TestTournamentSearchRequest(TestCase):
    """The public listing has to settle the position before it searches"""

    def test_a_search_without_a_position_keeps_the_default_radius(self):
        """The plain listing is the normal case and asks for nothing"""
        search = TournamentSearchRequest()

        self.assertFalse(search.has_position())
        self.assertEqual(search.radius_km, DEFAULT_RADIUS_KM)
        self.assertEqual(search.page, 1)
        self.assertEqual(search.page_size, 20)

    def test_both_coordinates_make_a_position(self):
        """Latitude and longitude together are what the query measures from"""
        search = TournamentSearchRequest(latitude=-30.0165, longitude=-51.1106)

        self.assertTrue(search.has_position())
        self.assertEqual(search.latitude, -30.0165)
        self.assertEqual(search.longitude, -51.1106)

    def test_latitude_without_longitude_is_refused(self):
        """Half a position measures nothing, so it is a bad request"""
        with self.assertRaises(ValidationError) as context:
            TournamentSearchRequest(latitude=-30.0165)

        self.assertIn("must be sent together", str(context.exception))

    def test_longitude_without_latitude_is_refused(self):
        """The same rule holds for the other half"""
        with self.assertRaises(ValidationError):
            TournamentSearchRequest(longitude=-51.1106)

    def test_a_latitude_outside_the_globe_is_refused(self):
        """Latitude runs from -90 to 90 and nothing else exists"""
        for latitude in (-90.1, 90.1):
            with self.subTest(latitude=latitude), self.assertRaises(ValidationError):
                TournamentSearchRequest(latitude=latitude, longitude=0)

    def test_a_longitude_outside_the_globe_is_refused(self):
        """Longitude runs from -180 to 180 and nothing else exists"""
        for longitude in (-180.1, 180.1):
            with self.subTest(longitude=longitude), self.assertRaises(ValidationError):
                TournamentSearchRequest(latitude=0, longitude=longitude)

    def test_the_radius_has_a_ceiling(self):
        """Nobody gets to ask for the whole planet in one page"""
        with self.assertRaises(ValidationError):
            TournamentSearchRequest(
                latitude=-30.0165, longitude=-51.1106, radius_km=MAX_RADIUS_KM + 1
            )

    def test_the_radius_has_to_be_a_distance(self):
        """A radius of zero would answer nothing, which is never what was meant"""
        with self.assertRaises(ValidationError):
            TournamentSearchRequest(latitude=-30.0165, longitude=-51.1106, radius_km=0)

    def test_the_camel_case_names_of_the_query_string_are_accepted(self):
        """The client sends radiusKm and pageSize, as everywhere else in the API"""
        search = TournamentSearchRequest(
            latitude=-30.0165, longitude=-51.1106, radiusKm=10, pageSize=5
        )

        self.assertEqual(search.radius_km, 10)
        self.assertEqual(search.page_size, 5)


class TestTournamentCardFormat(TestCase):
    """The card format is asked for on create and optional on update"""

    def test_create_needs_the_card_format(self):
        """A body without it is a 422 at the border"""
        body = _payload()
        del body["cardFormat"]

        with self.assertRaises(ValidationError):
            TournamentRequest(**body)

    def test_create_takes_a_format_in_either_spelling(self):
        """camelCase from the front, snake_case from a script"""
        self.assertEqual(TournamentRequest(**_payload()).card_format, "magic_standard")
        snake = _payload()
        del snake["cardFormat"]

        self.assertEqual(
            TournamentRequest(**snake, card_format="magic_modern").card_format, "magic_modern"
        )

    def test_a_format_that_does_not_exist_is_refused(self):
        """Not in the enum: refused here, before any game is looked at"""
        with self.assertRaises(ValidationError):
            TournamentRequest(**_payload(cardFormat="magic_vintage"))

    def test_update_may_leave_it_out(self):
        """Omitted is None, which the service reads as keep it"""
        self.assertIsNone(TournamentUpdateRequest().card_format)
        self.assertEqual(
            TournamentUpdateRequest(cardFormat="pokemon_expanded").card_format, "pokemon_expanded"
        )

    def test_update_refuses_a_format_that_does_not_exist(self):
        """Same enum on both routes"""
        with self.assertRaises(ValidationError):
            TournamentUpdateRequest(cardFormat="chess_blitz")
