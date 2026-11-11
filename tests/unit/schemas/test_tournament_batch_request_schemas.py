"""
@module: test_tournament_batch_request_schemas
"""

from datetime import datetime, timedelta, timezone
from unittest import TestCase

from pydantic import ValidationError

from api.schemas.tournament_request_schemas import TournamentBatchRequest, TournamentRequest


def _day(offset: int = 0, **overrides) -> dict:
    """Build one day of the batch, `offset` days after the first of November."""
    first = datetime(2026, 11, 1, 14, 0) + timedelta(days=offset)
    data = {
        "startsAt": first,
        "endsAt": first + timedelta(hours=6),
        "registrationClosesAt": first - timedelta(minutes=30),
    }
    data.update(overrides)

    return data


def _terms(**overrides) -> dict:
    """Build the terms of a tournament, with no dates at all."""
    data = {
        "companyId": 1,
        "name": "Pre-release",
        "game": "magic",
        "category": "pre_release",
        "structure": "swiss",
        "cardFormat": "magic_standard",
        "maxPlayers": 16,
    }
    data.update(overrides)

    return data


def _batch(days=None, **overrides) -> dict:
    """Build the smallest valid batch, of two days unless told otherwise."""
    return _terms(days=[_day(0), _day(1)] if days is None else days, **overrides)


class TestTournamentBatchRequest(TestCase):
    """The shape of the body: how many days, how long a name, which dates"""

    def test_from_two_to_fifteen_days_are_accepted(self):
        """Both ends of the range"""
        for count in (2, 15):
            with self.subTest(days=count):
                request = TournamentBatchRequest(**_batch([_day(n) for n in range(count)]))

                self.assertEqual(len(request.days), count)

    def test_zero_one_and_sixteen_days_are_refused(self):
        """One day has the route it always had; sixteen is past the limit"""
        for count in (0, 1, 16):
            with self.subTest(days=count), self.assertRaises(ValidationError) as refused:
                TournamentBatchRequest(**_batch([_day(n) for n in range(count)]))

            self.assertEqual(refused.exception.errors()[0]["loc"], ("days",))

    def test_the_name_leaves_eight_characters_for_the_date(self):
        """247 is the longest name, 248 is not"""
        self.assertEqual(len(TournamentBatchRequest(**_batch(name="N" * 247)).name), 247)

        with self.assertRaises(ValidationError):
            TournamentBatchRequest(**_batch(name="N" * 248))

    def test_the_name_keeps_its_minimum(self):
        """Three characters, as in a single creation"""
        self.assertEqual(TournamentBatchRequest(**_batch(name="abc")).name, "abc")

        with self.assertRaises(ValidationError):
            TournamentBatchRequest(**_batch(name="ab"))

    def test_a_single_creation_still_takes_255_characters(self):
        """The limit of the batch does not leak into the old route"""
        request = TournamentRequest(**_terms(name="N" * 255), **_day())

        self.assertEqual(len(request.name), 255)

    def test_the_dates_of_a_day_go_through_the_timezone_rule(self):
        """22:00 UTC is 19:00 here, and the zone is dropped"""
        utc_day = _day(0, startsAt=datetime(2026, 11, 1, 22, 0, tzinfo=timezone.utc))

        request = TournamentBatchRequest(**_batch([utc_day, _day(1)]))

        self.assertEqual(request.days[0].starts_at, datetime(2026, 11, 1, 19, 0))
        self.assertIsNone(request.days[0].starts_at.tzinfo)

    def test_every_date_of_a_day_is_converted(self):
        """Start, end and registration deadline all land on the platform timezone"""
        zone = timezone(timedelta(hours=-3))
        day = {
            "startsAt": datetime(2026, 11, 1, 19, 0, tzinfo=zone),
            "endsAt": datetime(2026, 11, 1, 23, 0, tzinfo=zone),
            "registrationClosesAt": datetime(2026, 11, 1, 18, 0, tzinfo=zone),
        }

        request = TournamentBatchRequest(**_batch([day, _day(1)]))

        self.assertEqual(request.days[0].ends_at, datetime(2026, 11, 1, 23, 0))
        self.assertEqual(request.days[0].registration_closes_at, datetime(2026, 11, 1, 18, 0))

    def test_a_day_needs_its_three_dates(self):
        """Missing one is a 422 of the schema"""
        broken = _day(1)
        del broken["registrationClosesAt"]

        with self.assertRaises(ValidationError):
            TournamentBatchRequest(**_batch([_day(0), broken]))

    def test_the_dates_are_in_the_days_and_not_in_the_body(self):
        """The body has no startsAt of its own"""
        self.assertNotIn("starts_at", TournamentBatchRequest.model_fields)
        self.assertNotIn("ends_at", TournamentBatchRequest.model_fields)
        self.assertNotIn("registration_closes_at", TournamentBatchRequest.model_fields)

    def test_the_terms_are_the_ones_of_a_single_creation(self):
        """Defaults and limits are shared, not copied"""
        request = TournamentBatchRequest(**_batch())

        self.assertEqual(request.entry_fee, 0)
        self.assertEqual(request.cashback, 0)
        self.assertFalse(request.requires_decklist)

        with self.assertRaises(ValidationError):
            TournamentBatchRequest(**_batch(maxPlayers=1))

    def test_the_422_lists_the_fields_in_the_order_of_the_contract(self):
        """The terms first, as a single creation lists them, then the days"""
        with self.assertRaises(ValidationError) as refusal:
            TournamentBatchRequest(companyId=0, name="x" * 248, maxPlayers=0, days=[])

        self.assertEqual(
            [error["loc"][0] for error in refusal.exception.errors()],
            ["companyId", "name", "game", "category", "structure", "cardFormat",
             "maxPlayers", "days"],
        )

    def test_a_single_creation_keeps_its_dates_after_the_terms(self):
        """The order of main: the terms, then startsAt, endsAt and registrationClosesAt"""
        with self.assertRaises(ValidationError) as refusal:
            TournamentRequest(companyId=0)

        self.assertEqual(
            [error["loc"][0] for error in refusal.exception.errors()],
            ["companyId", "name", "game", "category", "structure", "cardFormat",
             "maxPlayers", "startsAt", "endsAt", "registrationClosesAt"],
        )
        self.assertEqual(
            list(TournamentRequest.model_fields)[-3:],
            ["starts_at", "ends_at", "registration_closes_at"],
        )
