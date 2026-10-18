"""
@module: test_tournament_status
"""

from datetime import datetime, timedelta
from unittest import TestCase

from application.domain.enums.card_game import CardGame
from application.domain.enums.tournament_category import TournamentCategory
from application.domain.enums.tournament_status import TournamentStatus
from application.domain.enums.tournament_structure import TournamentStructure
from application.domain.models.address import Address
from application.domain.models.company import Company
from application.domain.models.tournament import Tournament

ADDRESS = Address(id=3, street="Av Ipiranga 100", city="Porto Alegre", state="RS",
                  zip_code="90160091")
COMPANY = Company(id=10, organizer_id=7, name="Loja Ferro", cnpj="12345678000199",
                  active=True, address=ADDRESS)

NOW = datetime(2026, 11, 14, 12, 0, 0)


def _tournament(status: TournamentStatus, **overrides) -> Tournament:
    """Build a tournament whose registration closes a day before it starts."""
    starts_at = overrides.pop("starts_at", NOW + timedelta(days=7))

    data = {
        "company": COMPANY,
        "name": "Copa Ferro",
        "game": CardGame.MAGIC,
        "category": TournamentCategory.CUP,
        "structure": TournamentStructure.SWISS,
        "max_players": 24,
        "starts_at": starts_at,
        "ends_at": starts_at + timedelta(hours=6),
        "registration_closes_at": starts_at - timedelta(days=1),
        "status": status,
    }
    data.update(overrides)

    return Tournament(**data)


class TestEffectiveStatus(TestCase):
    """The stored column holds the human decision, the clock does the rest"""

    def test_draft_never_opens_by_itself(self):
        """Only the organizer publishes; time alone does not"""
        tournament = _tournament(TournamentStatus.DRAFT)

        self.assertEqual(tournament.effective_status(NOW), TournamentStatus.DRAFT)

    def test_cancelled_stays_cancelled(self):
        """Cancelling wins over any date"""
        tournament = _tournament(TournamentStatus.CANCELLED)

        self.assertEqual(tournament.effective_status(NOW), TournamentStatus.CANCELLED)

    def test_published_before_the_deadline_is_open(self):
        """Registration still running"""
        tournament = _tournament(TournamentStatus.OPEN)

        self.assertEqual(tournament.effective_status(NOW), TournamentStatus.OPEN)
        self.assertTrue(tournament.accepts_registrations(NOW))

    def test_published_after_the_deadline_is_closed(self):
        """The deadline passed, the tournament has not started"""
        tournament = _tournament(TournamentStatus.OPEN, starts_at=NOW + timedelta(hours=6))

        self.assertEqual(tournament.effective_status(NOW), TournamentStatus.CLOSED)

    def test_after_the_start_it_is_in_progress(self):
        """The clock moves it on with nobody pressing a button"""
        tournament = _tournament(TournamentStatus.OPEN, starts_at=NOW - timedelta(hours=1))

        self.assertEqual(tournament.effective_status(NOW), TournamentStatus.IN_PROGRESS)

    def test_after_the_end_it_is_finished(self):
        """No scheduled job had to run for this"""
        tournament = _tournament(TournamentStatus.OPEN, starts_at=NOW - timedelta(days=1))

        self.assertEqual(tournament.effective_status(NOW), TournamentStatus.FINISHED)

    def test_a_closed_tournament_stops_taking_registrations(self):
        """Players cannot sign up once the deadline passed"""
        tournament = _tournament(TournamentStatus.OPEN, starts_at=NOW + timedelta(hours=6))

        self.assertFalse(tournament.accepts_registrations(NOW))

    def test_a_deactivated_store_stops_taking_registrations(self):
        """The store leaving takes its tournaments with it"""
        tournament = _tournament(
            TournamentStatus.OPEN,
            company=Company(id=10, organizer_id=7, name="Loja Ferro",
                            cnpj="12345678000199", active=False, address=ADDRESS),
        )

        self.assertFalse(tournament.accepts_registrations(NOW))
