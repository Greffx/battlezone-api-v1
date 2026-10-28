"""
@module: test_tournament_status
"""

from datetime import datetime, timedelta
from unittest import TestCase

from application.domain.enums.card_format import CardFormat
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
        "card_format": CardFormat.MAGIC_STANDARD,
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

    def test_the_clock_passing_the_start_does_not_put_it_in_progress(self):
        """The hour of the first round is not the first round.

        This is the rule the whole change rests on. The clock used to say
        `in_progress` here, which meant a tournament was "being played" while
        the organizer had never started it — possibly because half the field
        had not checked in, which is exactly what the start now refuses. A
        published tournament whose sign-ups are over reads `closed`, and it
        keeps reading `closed` until somebody presses start.
        """
        tournament = _tournament(TournamentStatus.OPEN, starts_at=NOW - timedelta(hours=1))

        self.assertEqual(tournament.effective_status(NOW), TournamentStatus.CLOSED)

    def test_the_clock_passing_the_end_does_not_finish_it(self):
        """A tournament nobody closed still owes its players their points.

        Deriving `finished` from `ends_at` announced a payment that never
        happened: the column still held `open`, no placement had been written
        and no coin credited, yet every screen called it finished. It stays
        `closed`, which says what is true — nobody started it and nobody
        closed it.

        And nothing about it is recordable either, which is the other half of
        the same honesty: the standings are opened by the organizer starting
        the tournament, not by the end of a plan nobody carried out. The rule
        takes no reference time at all any more, because there is no date left
        in it to compare one against.
        """
        tournament = _tournament(TournamentStatus.OPEN, starts_at=NOW - timedelta(days=1))

        self.assertEqual(tournament.effective_status(NOW), TournamentStatus.CLOSED)
        self.assertFalse(tournament.can_be_finished())

    def test_a_started_tournament_reads_in_progress_from_the_column(self):
        """The only way into `in_progress`, and the clock cannot take it back.

        The dates here are all still ahead — the start was written by hand, in
        a test that could not even reach this state before — and the status
        stands anyway, because nothing derives it any more.
        """
        tournament = _tournament(TournamentStatus.IN_PROGRESS)

        self.assertEqual(tournament.effective_status(NOW), TournamentStatus.IN_PROGRESS)
        self.assertFalse(tournament.accepts_registrations(NOW))

    def test_a_finished_tournament_stays_finished(self):
        """`finished` means the standings are in, and only the close writes it"""
        tournament = _tournament(TournamentStatus.FINISHED, starts_at=NOW - timedelta(days=1))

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


class TestDecklistClosed(TestCase):
    """The last ten minutes of a tournament that asks for a decklist"""

    def test_closes_ten_minutes_before_the_start(self):
        """Written out as ten minutes, so a change to the lead fails here"""
        tournament = _tournament(
            TournamentStatus.OPEN,
            requires_decklist=True,
            starts_at=NOW + timedelta(minutes=10),
        )

        self.assertTrue(tournament.decklist_closed(NOW))
        self.assertFalse(tournament.decklist_closed(NOW - timedelta(seconds=1)))

    def test_a_tournament_without_a_decklist_never_closes_for_it(self):
        """No list to send, no deadline to miss"""
        tournament = _tournament(TournamentStatus.OPEN, starts_at=NOW)

        self.assertFalse(tournament.decklist_closed(NOW))


class TestCardFormatLocked(TestCase):
    """B3: the card format locks when the tournament left the draft AND a list was sent"""

    def test_it_takes_both_a_published_tournament_and_a_decklist_sent(self):
        """Every status against sent or not: only the published ones with a list sent lock"""
        for status in TournamentStatus:
            for sent in (False, True):
                with self.subTest(status=status.value, sent=sent):
                    tournament = _tournament(status=status, decklist_sent=sent)

                    self.assertEqual(
                        tournament.card_format_locked(),
                        sent and status != TournamentStatus.DRAFT,
                    )

    def test_a_draft_is_never_locked_even_with_a_list_somehow_sent(self):
        """The row says sent, the status says draft: draft wins"""
        self.assertFalse(
            _tournament(status=TournamentStatus.DRAFT, decklist_sent=True).card_format_locked()
        )

    def test_the_default_is_no_list_sent(self):
        """A tournament built without the flag reads as not sent"""
        self.assertFalse(_tournament(status=TournamentStatus.OPEN).decklist_sent)
        self.assertFalse(_tournament(status=TournamentStatus.OPEN).card_format_locked())
