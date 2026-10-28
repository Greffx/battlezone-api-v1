"""
@module: test_registrations_service
"""

from datetime import datetime, timedelta
from unittest import TestCase
from unittest.mock import MagicMock

from application.domain.enums.card_format import CardFormat
from application.domain.enums.card_game import CardGame
from application.domain.enums.notification_type import NotificationType
from application.domain.enums.registration_status import RegistrationStatus
from application.domain.enums.tournament_category import TournamentCategory
from application.domain.enums.tournament_status import TournamentStatus
from application.domain.enums.tournament_structure import TournamentStructure
from application.domain.models.address import Address
from application.domain.models.company import Company
from application.domain.models.organizer import Organizer
from application.domain.models.player import Player
from application.domain.models.player_registration import (
    PlayerRegistration,
    TournamentSummary,
)
from application.domain.models.registration import Registration
from application.domain.models.tournament import Tournament
from application.domain.models.user import User
from application.services.registrations_service import RegistrationsService
from utils.datetime_utils import now
from utils.exceptions.common_exceptions import (
    ConflictException,
    ForbiddenException,
    NotFoundException,
)

MAX_PLAYERS = 32
TOURNAMENT_ID = 30

USER = User(id=1, name="Gilson", email="gilson@email.com", phone="555199999999", status=True)
ORGANIZER = Organizer(id=7, user_id=1, name="Loja Ferro", email="loja@example.com")
PLAYER = Player(id=40, user_id=1, name="Gilson", email="gilson@email.com")


def _tournament(**overrides) -> Tournament:
    """Build an open tournament of a store that is still taking players."""
    data = {
        "id": TOURNAMENT_ID,
        "company": Company(
            id=10,
            organizer_id=7,
            name="Loja Ferro",
            cnpj="12345678000199",
            address=Address(
                street="Av Ipiranga 100", city="Porto Alegre", state="RS", zip_code="90160091"
            ),
        ),
        "name": "Cup do Bairro",
        "game": CardGame.YUGIOH,
        "category": TournamentCategory.CUP,
        "structure": TournamentStructure.SWISS_TOP_CUT,
        "card_format": CardFormat.YUGIOH_ADVANCED,
        "rounds": 5,
        "top_cut": 8,
        "max_players": MAX_PLAYERS,
        "entry_fee": 4000,
        "allows_waitlist": False,
        "starts_at": datetime(2099, 10, 5, 14),
        "ends_at": datetime(2099, 10, 5, 20),
        "registration_closes_at": datetime(2099, 10, 3, 23, 59),
        "status": TournamentStatus.OPEN,
    }
    data.update(overrides)
    return Tournament(**data)


def _registration(**overrides) -> Registration:
    """Build a registration of the logged-in player."""
    data = {
        "id": 50,
        "player": PLAYER,
        "tournament_id": TOURNAMENT_ID,
        "status": RegistrationStatus.CONFIRMED,
        "registered_at": now(),
    }
    data.update(overrides)
    return Registration(**data)


def _player_registration(**overrides) -> PlayerRegistration:
    """Build a registration of the logged-in player next to its tournament."""
    return PlayerRegistration(
        registration=_registration(**overrides),
        tournament=TournamentSummary(
            id=TOURNAMENT_ID,
            name="Cup do Bairro",
            game=CardGame.YUGIOH,
            card_format=CardFormat.YUGIOH_ADVANCED,
            category=TournamentCategory.CUP,
            entry_fee=4000,
            starts_at=datetime(2099, 10, 5, 14),
            ends_at=datetime(2099, 10, 5, 20),
            registration_closes_at=datetime(2099, 10, 4, 20),
            status=TournamentStatus.OPEN,
            store_name="Loja Ferro",
            store_city="Porto Alegre",
            store_state="RS",
        ),
    )


def _waiting(player_id: int, **overrides) -> Registration:
    """Build somebody else waiting in the queue of the tournament."""
    data = {
        "id": 100 + player_id,
        "player": Player(
            id=player_id,
            user_id=player_id,
            name=f"Player {player_id}",
            email=f"player{player_id}@email.com",
        ),
        "tournament_id": TOURNAMENT_ID,
        "status": RegistrationStatus.WAITLISTED,
        "registered_at": now(),
    }
    data.update(overrides)
    return Registration(**data)


def _seated(registration_id: int, player_id: int, **overrides) -> Registration:
    """Build somebody holding a seat in the tournament, confirmed by default."""
    data = {
        "id": registration_id,
        "player": Player(
            id=player_id,
            user_id=player_id,
            name=f"Jogador {player_id}",
            email=f"jogador{player_id}@email.com",
        ),
        "tournament_id": TOURNAMENT_ID,
        "status": RegistrationStatus.CONFIRMED,
        "registered_at": now(),
    }
    data.update(overrides)
    return Registration(**data)


class TestRegistrationsService(TestCase):
    """Test RegistrationsService class"""

    def setUp(self):
        self.repo = MagicMock()
        self.tournaments_service = MagicMock()
        self.players_repo = MagicMock()
        self.organizers_service = MagicMock()
        self.notifications_service = MagicMock()
        self.resend_client = MagicMock()
        self.tasks = MagicMock()

        self.tournaments_service.require_tournament.return_value = _tournament()
        self.tournaments_service.get_my_tournament.return_value = _tournament()
        self.organizers_service.get_profile.return_value = None
        self.players_repo.get_or_create_by_user.return_value = PLAYER
        self.players_repo.get_by_user_id.return_value = PLAYER
        self.repo.get_by_player_and_tournament.return_value = None
        self.repo.count_occupied_seats.return_value = 0
        self.repo.count_waitlisted.return_value = 0
        self.repo.list_waitlisted.return_value = []
        self.repo.create.side_effect = lambda registration: registration
        self.repo.update_status.side_effect = self._stored_status
        self.repo.reactivate.side_effect = self._stored_reactivated
        # Under the lock the row reads the same as before it, unless a test
        # says somebody wrote in between.
        self.repo.lock_for_payment.side_effect = (
            lambda **_: self.repo.get_by_player_and_tournament.return_value
        )
        self.resend_client.send_waitlist_seat_email.return_value = "resend-id"

        self.sut = RegistrationsService(
            repo=self.repo,
            tournaments_service=self.tournaments_service,
            players_repo=self.players_repo,
            organizers_service=self.organizers_service,
            notifications_service=self.notifications_service,
            resend_client=self.resend_client,
        )

    @staticmethod
    def _stored_status(registration_id, status, held_until=None) -> Registration:
        """Answer what the repository would answer after a status change."""
        return _registration(id=registration_id, status=status, held_until=held_until)

    @staticmethod
    def _stored_reactivated(
        registration_id, status, registered_at, held_until=None
    ) -> Registration:
        """Answer what the repository would answer after reviving a row."""
        return _registration(
            id=registration_id,
            status=status,
            registered_at=registered_at,
            held_until=held_until,
        )

    def _update(self, status: RegistrationStatus, registration_id: int = 50):
        """Have the organizer move one registration of the tournament.

        Args:
            status (RegistrationStatus): status the organizer is setting
            registration_id (int): registration being moved
        Returns:
            Registration: the row as stored
        """
        return self.sut.update_registration(
            ORGANIZER,
            tournament_id=TOURNAMENT_ID,
            registration_id=registration_id,
            status=status,
            tasks=self.tasks,
        )

    def test_register_with_a_free_seat(self):
        """A paid tournament with room keeps the seat for fifteen minutes to pay"""
        result = self.sut.register(USER, tournament_id=TOURNAMENT_ID)

        self.assertEqual(result.status, RegistrationStatus.AWAITING_PAYMENT)
        self.assertEqual(result.held_until - result.registered_at, timedelta(minutes=15))
        self.assertEqual(result.player.id, PLAYER.id)
        self.assertEqual(result.tournament_id, TOURNAMENT_ID)
        self.players_repo.get_or_create_by_user.assert_called_once_with(user=USER)
        self.repo.create.assert_called_once()
        self.repo.count_waitlisted.assert_not_called()

    def test_register_in_a_paid_tournament_that_demands_a_decklist(self):
        """The decklist is asked after the payment, so the sign-up still pays first"""
        self.tournaments_service.require_tournament.return_value = _tournament(
            requires_decklist=True
        )

        result = self.sut.register(USER, tournament_id=TOURNAMENT_ID)

        self.assertEqual(result.status, RegistrationStatus.AWAITING_PAYMENT)

    def test_register_in_a_free_tournament_skips_the_payment(self):
        """Nothing to pay: the seat is confirmed at once, with no deadline"""
        self.tournaments_service.require_tournament.return_value = _tournament(entry_fee=0)

        result = self.sut.register(USER, tournament_id=TOURNAMENT_ID)

        self.assertEqual(result.status, RegistrationStatus.CONFIRMED)
        self.assertIsNone(result.held_until)

    def test_register_in_a_free_tournament_that_demands_a_decklist(self):
        """Nothing to pay, so the sign-up goes straight to owing the list"""
        self.tournaments_service.require_tournament.return_value = _tournament(
            entry_fee=0, requires_decklist=True
        )

        result = self.sut.register(USER, tournament_id=TOURNAMENT_ID)

        self.assertEqual(result.status, RegistrationStatus.REQUIRES_DECKLIST)
        self.assertIsNone(result.held_until)

    def test_register_in_a_tournament_that_is_not_open(self):
        """A draft, closed or cancelled tournament answers 409"""
        self.tournaments_service.require_tournament.return_value = _tournament(
            status=TournamentStatus.DRAFT
        )

        with self.assertRaises(ConflictException):
            self.sut.register(USER, tournament_id=TOURNAMENT_ID)

        self.players_repo.get_or_create_by_user.assert_not_called()
        self.repo.create.assert_not_called()

    def test_register_when_the_tournament_does_not_exist(self):
        """The tournament lookup answers 404"""
        self.tournaments_service.require_tournament.side_effect = NotFoundException(
            "Tournament not found."
        )

        with self.assertRaises(NotFoundException):
            self.sut.register(USER, tournament_id=TOURNAMENT_ID)

    def test_register_when_full_without_a_waitlist(self):
        """A full tournament that keeps no queue answers 409"""
        self.repo.count_occupied_seats.return_value = MAX_PLAYERS

        with self.assertRaises(ConflictException):
            self.sut.register(USER, tournament_id=TOURNAMENT_ID)

        self.repo.create.assert_not_called()
        self.repo.count_waitlisted.assert_not_called()

    def test_register_when_full_with_a_waitlist(self):
        """A full tournament that keeps a queue answers a waitlisted registration"""
        self.tournaments_service.require_tournament.return_value = _tournament(
            allows_waitlist=True
        )
        self.repo.count_occupied_seats.return_value = MAX_PLAYERS

        result = self.sut.register(USER, tournament_id=TOURNAMENT_ID)

        self.assertEqual(result.status, RegistrationStatus.WAITLISTED)
        self.repo.create.assert_called_once()

    def test_register_when_the_waitlist_is_full(self):
        """The queue stops at half the seats, rounded down"""
        self.tournaments_service.require_tournament.return_value = _tournament(
            allows_waitlist=True
        )
        self.repo.count_occupied_seats.return_value = MAX_PLAYERS
        self.repo.count_waitlisted.return_value = MAX_PLAYERS // 2

        with self.assertRaises(ConflictException):
            self.sut.register(USER, tournament_id=TOURNAMENT_ID)

        self.repo.create.assert_not_called()

    def test_register_with_the_last_place_of_the_waitlist(self):
        """One short of the limit still gets into the queue"""
        self.tournaments_service.require_tournament.return_value = _tournament(
            allows_waitlist=True
        )
        self.repo.count_occupied_seats.return_value = MAX_PLAYERS
        self.repo.count_waitlisted.return_value = MAX_PLAYERS // 2 - 1

        result = self.sut.register(USER, tournament_id=TOURNAMENT_ID)

        self.assertEqual(result.status, RegistrationStatus.WAITLISTED)

    def test_register_reuses_the_cancelled_row(self):
        """Signing up again revives the row the unique constraint already holds"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.CANCELLED
        )

        result = self.sut.register(USER, tournament_id=TOURNAMENT_ID)

        self.assertEqual(result.id, 50)
        self.assertEqual(result.status, RegistrationStatus.AWAITING_PAYMENT)
        self.repo.create.assert_not_called()
        revived = self.repo.reactivate.call_args.kwargs
        self.assertEqual(revived["registration_id"], 50)
        # The revived row gets a deadline of its own, not the NULL of the old one.
        self.assertEqual(
            revived["held_until"] - revived["registered_at"], timedelta(minutes=15)
        )

    def test_register_again_after_the_payment_deadline_passed(self):
        """A payment that ran out of time is revived like a cancelled row"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.AWAITING_PAYMENT,
            held_until=now() - timedelta(seconds=1),
        )

        result = self.sut.register(USER, tournament_id=TOURNAMENT_ID)

        self.assertEqual(result.status, RegistrationStatus.AWAITING_PAYMENT)
        self.repo.create.assert_not_called()
        revived = self.repo.reactivate.call_args.kwargs
        self.assertEqual(revived["registration_id"], 50)
        self.assertEqual(
            revived["held_until"] - revived["registered_at"], timedelta(minutes=15)
        )

    def test_register_again_while_the_payment_is_due(self):
        """A payment still inside its deadline is a live registration"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.AWAITING_PAYMENT,
            held_until=now() + timedelta(minutes=5),
        )

        with self.assertRaises(ConflictException):
            self.sut.register(USER, tournament_id=TOURNAMENT_ID)

        self.repo.reactivate.assert_not_called()
        self.repo.create.assert_not_called()

    def test_register_inside_the_decklist_deadline_is_refused(self):
        """Ten minutes before the start of a tournament with a list, the seat a
        list owed let go cannot be sold to somebody with no time to send one"""
        reference = now()
        self.tournaments_service.require_tournament.return_value = _tournament(
            requires_decklist=True,
            registration_closes_at=reference + timedelta(minutes=5),
            starts_at=reference + timedelta(minutes=9),
        )

        with self.assertRaises(ConflictException) as refusal:
            self.sut.register(USER, tournament_id=TOURNAMENT_ID)

        self.assertIn("decklist deadline", str(refusal.exception.error_message))
        self.repo.create.assert_not_called()
        self.repo.reactivate.assert_not_called()

    def test_register_close_to_the_start_without_a_decklist(self):
        """Without a list to send, the last ten minutes are still open"""
        reference = now()
        self.tournaments_service.require_tournament.return_value = _tournament(
            registration_closes_at=reference + timedelta(minutes=5),
            starts_at=reference + timedelta(minutes=9),
        )

        result = self.sut.register(USER, tournament_id=TOURNAMENT_ID)

        self.assertEqual(result.status, RegistrationStatus.AWAITING_PAYMENT)

    def test_register_twice(self):
        """A live registration answers 409 instead of a second row"""
        self.repo.get_by_player_and_tournament.return_value = _registration()

        with self.assertRaises(ConflictException):
            self.sut.register(USER, tournament_id=TOURNAMENT_ID)

        self.repo.create.assert_not_called()
        self.repo.reactivate.assert_not_called()

    def test_register_refuses_an_organizer(self):
        """An organizer answers 403 and never gets a player profile"""
        self.organizers_service.get_profile.return_value = ORGANIZER

        with self.assertRaises(ForbiddenException):
            self.sut.register(USER, tournament_id=TOURNAMENT_ID)

        self.players_repo.get_or_create_by_user.assert_not_called()
        self.repo.create.assert_not_called()

    def test_get_my_registration(self):
        """The registration of the logged-in player in that tournament comes back"""
        self.repo.get_by_player_and_tournament.return_value = _registration()

        result = self.sut.get_my_registration(USER, tournament_id=TOURNAMENT_ID)

        self.assertEqual(result.id, 50)
        self.players_repo.get_by_user_id.assert_called_once_with(user_id=USER.id)
        self.repo.get_by_player_and_tournament.assert_called_once_with(
            player_id=PLAYER.id, tournament_id=TOURNAMENT_ID
        )

    def test_get_my_registration_without_one(self):
        """A player who never signed up for this tournament answers 404"""
        self.repo.get_by_player_and_tournament.return_value = None

        with self.assertRaises(NotFoundException):
            self.sut.get_my_registration(USER, tournament_id=TOURNAMENT_ID)

    def test_get_my_registration_of_an_account_that_never_played(self):
        """An account with no player profile answers 404 and reads nothing"""
        self.players_repo.get_by_user_id.return_value = None

        with self.assertRaises(NotFoundException):
            self.sut.get_my_registration(USER, tournament_id=TOURNAMENT_ID)

        self.repo.get_by_player_and_tournament.assert_not_called()

    def test_list_my_registrations(self):
        """The list of the logged-in player is read by their player id"""
        self.repo.list_by_player.return_value = [_player_registration()]

        result = self.sut.list_my_registrations(USER)

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].registration.id, 50)
        self.assertEqual(result[0].tournament.name, "Cup do Bairro")
        self.repo.list_by_player.assert_called_once_with(player_id=PLAYER.id)

    def test_list_my_registrations_of_somebody_who_never_played(self):
        """An account with no player profile has an empty list, not a 404"""
        self.players_repo.get_by_user_id.return_value = None

        self.assertEqual(self.sut.list_my_registrations(USER), [])
        self.repo.list_by_player.assert_not_called()

    def test_list_my_registrations_refuses_an_organizer(self):
        """An organizer account answers 403"""
        self.organizers_service.get_profile.return_value = ORGANIZER

        with self.assertRaises(ForbiddenException):
            self.sut.list_my_registrations(USER)

        self.players_repo.get_by_user_id.assert_not_called()
        self.repo.list_by_player.assert_not_called()

    def test_cancel_own_registration_tells_the_whole_waitlist(self):
        """Giving a seat back notifies and emails everybody in the queue"""
        self.repo.get_by_player_and_tournament.return_value = _registration()
        self.repo.list_waitlisted.return_value = [_waiting(41), _waiting(42)]

        self.sut.cancel_own_registration(USER, tournament_id=TOURNAMENT_ID, tasks=self.tasks)

        self.assertEqual(
            self.repo.update_status.call_args.kwargs["status"], RegistrationStatus.CANCELLED
        )
        self.assertEqual(self.repo.mark_waitlist_notified.call_count, 2)
        self.assertEqual(self.notifications_service.notify.call_count, 2)
        self.assertEqual(self.tasks.add_task.call_count, 2)
        self.assertEqual(
            self.notifications_service.notify.call_args.kwargs["notification_type"],
            NotificationType.WAITLIST_SEAT_OPEN,
        )
        # Nobody is promoted: the queue keeps waiting until somebody claims.
        self.repo.claim_seat.assert_not_called()

    def test_cancel_own_registration_inside_the_decklist_deadline_tells_nobody(self):
        """A seat nobody can claim is not announced to the queue"""
        reference = now()
        self.tournaments_service.require_tournament.return_value = _tournament(
            requires_decklist=True,
            registration_closes_at=reference + timedelta(minutes=5),
            starts_at=reference + timedelta(minutes=9),
        )
        self.repo.get_by_player_and_tournament.return_value = _registration()
        self.repo.list_waitlisted.return_value = [_waiting(41), _waiting(42)]

        self.sut.cancel_own_registration(USER, tournament_id=TOURNAMENT_ID, tasks=self.tasks)

        self.assertEqual(
            self.repo.update_status.call_args.kwargs["status"], RegistrationStatus.CANCELLED
        )
        self.repo.mark_waitlist_notified.assert_not_called()
        self.notifications_service.notify.assert_not_called()
        self.tasks.add_task.assert_not_called()

    def test_cancel_own_registration_skips_whoever_was_told_recently(self):
        """The anti-spam window keeps a run of drops from mailing the same player"""
        self.repo.get_by_player_and_tournament.return_value = _registration()
        reference = now()
        self.repo.list_waitlisted.return_value = [
            _waiting(41, waitlist_notified_at=reference - timedelta(minutes=10)),
            _waiting(42, waitlist_notified_at=reference - timedelta(minutes=40)),
            _waiting(43),
        ]

        self.sut.cancel_own_registration(USER, tournament_id=TOURNAMENT_ID, tasks=self.tasks)

        notified = [
            call.kwargs["user_id"] for call in self.notifications_service.notify.call_args_list
        ]
        self.assertEqual(notified, [42, 43])
        self.assertEqual(self.repo.mark_waitlist_notified.call_count, 2)
        self.assertEqual(self.tasks.add_task.call_count, 2)

    def test_cancel_own_registration_from_the_waitlist_tells_nobody(self):
        """Leaving the queue frees no seat, so there is nothing to announce"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.WAITLISTED
        )

        self.sut.cancel_own_registration(USER, tournament_id=TOURNAMENT_ID, tasks=self.tasks)

        self.repo.list_waitlisted.assert_not_called()
        self.notifications_service.notify.assert_not_called()
        self.tasks.add_task.assert_not_called()

    def test_cancel_own_registration_frees_the_seat_of_a_live_hold(self):
        """A hold inside its deadline was holding a seat, so the queue hears about it"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.HELD, held_until=now() + timedelta(minutes=5)
        )
        self.repo.list_waitlisted.return_value = [_waiting(41)]

        self.sut.cancel_own_registration(USER, tournament_id=TOURNAMENT_ID, tasks=self.tasks)

        self.notifications_service.notify.assert_called_once()

    def test_cancel_own_registration_awaiting_payment_frees_the_seat(self):
        """A payment still due was holding a seat, so the queue hears about it"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.AWAITING_PAYMENT,
            held_until=now() + timedelta(minutes=5),
        )
        self.repo.list_waitlisted.return_value = [_waiting(41)]

        self.sut.cancel_own_registration(USER, tournament_id=TOURNAMENT_ID, tasks=self.tasks)

        self.notifications_service.notify.assert_called_once()

    def test_cancel_own_registration_owing_a_decklist_frees_the_seat(self):
        """The list is not due yet, so the seat was taken and is now free"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.REQUIRES_DECKLIST
        )
        self.repo.list_waitlisted.return_value = [_waiting(41)]

        self.sut.cancel_own_registration(USER, tournament_id=TOURNAMENT_ID, tasks=self.tasks)

        self.notifications_service.notify.assert_called_once()

    def test_cancel_own_registration_with_an_expired_hold_tells_nobody(self):
        """An expired hold was holding nothing, so no seat opened"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.HELD, held_until=now() - timedelta(minutes=1)
        )

        self.sut.cancel_own_registration(USER, tournament_id=TOURNAMENT_ID, tasks=self.tasks)

        self.notifications_service.notify.assert_not_called()

    def test_cancel_own_registration_survives_a_failing_notice(self):
        """A notice that blows up is logged, and the next player is still told"""
        self.repo.get_by_player_and_tournament.return_value = _registration()
        self.repo.list_waitlisted.return_value = [_waiting(41), _waiting(42)]
        self.notifications_service.notify.side_effect = [Exception("bell is down"), None]

        self.sut.cancel_own_registration(USER, tournament_id=TOURNAMENT_ID, tasks=self.tasks)

        self.assertEqual(self.notifications_service.notify.call_count, 2)
        self.assertEqual(self.tasks.add_task.call_count, 1)

    def test_cancel_own_registration_already_cancelled(self):
        """Cancelling twice answers 409"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.CANCELLED
        )

        with self.assertRaises(ConflictException):
            self.sut.cancel_own_registration(USER, tournament_id=TOURNAMENT_ID, tasks=self.tasks)

        self.repo.update_status.assert_not_called()

    def test_cancel_own_registration_of_somebody_who_never_signed_up(self):
        """A user without a player profile answers 404"""
        self.players_repo.get_by_user_id.return_value = None

        with self.assertRaises(NotFoundException):
            self.sut.cancel_own_registration(USER, tournament_id=TOURNAMENT_ID, tasks=self.tasks)

        self.repo.get_by_player_and_tournament.assert_not_called()

    def test_seat_email_stores_the_id_of_the_provider(self):
        """The queued task mails the player and writes down the email id"""
        self.repo.get_by_player_and_tournament.return_value = _registration()
        self.repo.list_waitlisted.return_value = [_waiting(41)]

        self.sut.cancel_own_registration(USER, tournament_id=TOURNAMENT_ID, tasks=self.tasks)
        queued = self.tasks.add_task.call_args
        queued.args[0](**queued.kwargs)

        self.resend_client.send_waitlist_seat_email.assert_called_once_with(
            email="player41@email.com",
            player_name="Player 41",
            tournament_name="Cup do Bairro",
            tournament_id=TOURNAMENT_ID,
        )
        self.repo.set_waitlist_email_id.assert_called_once_with(
            registration_id=141, email_id="resend-id"
        )

    def test_seat_email_failure_does_not_blow_up_the_task(self):
        """A mail provider outage is logged and nothing else happens"""
        self.repo.get_by_player_and_tournament.return_value = _registration()
        self.repo.list_waitlisted.return_value = [_waiting(41)]
        self.resend_client.send_waitlist_seat_email.side_effect = Exception("resend is down")

        self.sut.cancel_own_registration(USER, tournament_id=TOURNAMENT_ID, tasks=self.tasks)
        queued = self.tasks.add_task.call_args
        queued.args[0](**queued.kwargs)

        self.repo.set_waitlist_email_id.assert_not_called()

    def test_claim_seat_with_a_free_seat(self):
        """A free seat becomes a hold with a deadline"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.WAITLISTED
        )
        self.repo.claim_seat.return_value = _registration(
            status=RegistrationStatus.HELD, held_until=now() + timedelta(minutes=15)
        )

        result = self.sut.claim_seat(USER, tournament_id=TOURNAMENT_ID)

        self.assertEqual(result.status, RegistrationStatus.HELD)
        claimed = self.repo.claim_seat.call_args.kwargs
        self.assertEqual(claimed["registration_id"], 50)
        self.assertEqual(claimed["max_players"], MAX_PLAYERS)
        # Fifteen minutes to finish, counted from the moment of the claim.
        self.assertEqual(claimed["held_until"] - claimed["now"], timedelta(minutes=15))

    def test_claim_seat_inside_the_decklist_deadline_is_refused(self):
        """The seat a list owed let go in the last ten minutes is not for sale,
        and the player keeps their place in the queue"""
        reference = now()
        self.tournaments_service.require_tournament.return_value = _tournament(
            requires_decklist=True,
            registration_closes_at=reference + timedelta(minutes=5),
            starts_at=reference + timedelta(minutes=9),
        )
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.WAITLISTED
        )

        with self.assertRaises(ConflictException) as refusal:
            self.sut.claim_seat(USER, tournament_id=TOURNAMENT_ID)

        self.assertIn("decklist deadline", str(refusal.exception.error_message))
        self.repo.claim_seat.assert_not_called()
        self.repo.update_status.assert_not_called()

    def test_claim_seat_without_a_free_seat(self):
        """Losing the race answers 409 and the player stays in the queue"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.WAITLISTED
        )
        self.repo.claim_seat.return_value = None

        with self.assertRaises(ConflictException):
            self.sut.claim_seat(USER, tournament_id=TOURNAMENT_ID)

        self.repo.update_status.assert_not_called()

    def test_claim_seat_without_being_on_the_waitlist(self):
        """Only the queue claims seats, so a confirmed player answers 409"""
        self.repo.get_by_player_and_tournament.return_value = _registration()

        with self.assertRaises(ConflictException):
            self.sut.claim_seat(USER, tournament_id=TOURNAMENT_ID)

        self.repo.claim_seat.assert_not_called()

    def test_confirm_inside_the_hold(self):
        """Confirming in time clears the deadline and notifies the player"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.HELD, held_until=now() + timedelta(minutes=5)
        )

        result = self.sut.confirm_own_registration(USER, tournament_id=TOURNAMENT_ID)

        self.assertEqual(result.status, RegistrationStatus.CONFIRMED)
        self.assertIsNone(result.held_until)
        self.assertEqual(
            self.repo.update_status.call_args.kwargs["status"], RegistrationStatus.CONFIRMED
        )
        self.assertEqual(
            self.notifications_service.notify.call_args.kwargs["notification_type"],
            NotificationType.REGISTRATION_CONFIRMED,
        )

    def test_confirm_after_the_hold_expired(self):
        """An expired hold answers 409 and puts the player back in the queue"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.HELD, held_until=now() - timedelta(seconds=1)
        )

        with self.assertRaises(ConflictException):
            self.sut.confirm_own_registration(USER, tournament_id=TOURNAMENT_ID)

        self.assertEqual(
            self.repo.update_status.call_args.kwargs["status"], RegistrationStatus.WAITLISTED
        )
        self.notifications_service.notify.assert_not_called()

    def test_confirm_a_hold_of_a_tournament_that_demands_a_decklist(self):
        """A seat from the queue owes the list after paying, like any other"""
        self.tournaments_service.require_tournament.return_value = _tournament(
            requires_decklist=True
        )
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.HELD, held_until=now() + timedelta(minutes=5)
        )

        result = self.sut.confirm_own_registration(USER, tournament_id=TOURNAMENT_ID)

        self.assertEqual(result.status, RegistrationStatus.REQUIRES_DECKLIST)
        self.notifications_service.notify.assert_not_called()

    def test_pay_inside_the_deadline(self):
        """Paying in time confirms the seat when no decklist is asked"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.AWAITING_PAYMENT,
            held_until=now() + timedelta(minutes=5),
        )

        result = self.sut.confirm_own_registration(USER, tournament_id=TOURNAMENT_ID)

        self.assertEqual(result.status, RegistrationStatus.CONFIRMED)
        self.assertIsNone(result.held_until)
        self.assertEqual(
            self.notifications_service.notify.call_args.kwargs["notification_type"],
            NotificationType.REGISTRATION_CONFIRMED,
        )

    def test_pay_inside_the_deadline_of_a_tournament_that_demands_a_decklist(self):
        """Paying in time is not confirmed yet: the decklist is still owed"""
        self.tournaments_service.require_tournament.return_value = _tournament(
            requires_decklist=True
        )
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.AWAITING_PAYMENT,
            held_until=now() + timedelta(minutes=5),
        )

        result = self.sut.confirm_own_registration(USER, tournament_id=TOURNAMENT_ID)

        self.assertEqual(result.status, RegistrationStatus.REQUIRES_DECKLIST)
        self.assertIsNone(result.held_until)
        self.assertEqual(
            self.repo.update_status.call_args.kwargs["status"],
            RegistrationStatus.REQUIRES_DECKLIST,
        )
        self.notifications_service.notify.assert_not_called()

    def test_pay_after_the_deadline(self):
        """A late payment answers 409 and cancels the registration"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.AWAITING_PAYMENT,
            held_until=now() - timedelta(seconds=1),
        )

        with self.assertRaises(ConflictException) as refusal:
            self.sut.confirm_own_registration(USER, tournament_id=TOURNAMENT_ID)

        self.assertIn("payment deadline", str(refusal.exception.error_message))
        self.repo.update_status.assert_called_once_with(
            registration_id=50, status=RegistrationStatus.CANCELLED
        )
        self.notifications_service.notify.assert_not_called()

    def test_pay_after_the_tournament_started(self):
        """The refund already ran, so a late payment is refused and cancelled"""
        for tournament_status in (TournamentStatus.IN_PROGRESS, TournamentStatus.FINISHED):
            for status in (RegistrationStatus.HELD, RegistrationStatus.AWAITING_PAYMENT):
                with self.subTest(tournament=tournament_status, registration=status):
                    self.repo.update_status.reset_mock()
                    self.tournaments_service.require_tournament.return_value = _tournament(
                        status=tournament_status, requires_decklist=True
                    )
                    self.repo.get_by_player_and_tournament.return_value = _registration(
                        status=status, held_until=now() + timedelta(minutes=5)
                    )

                    with self.assertRaises(ConflictException) as refusal:
                        self.sut.confirm_own_registration(
                            USER, tournament_id=TOURNAMENT_ID
                        )

                    self.assertIn("already started", str(refusal.exception.error_message))
                    self.repo.update_status.assert_called_once_with(
                        registration_id=50, status=RegistrationStatus.CANCELLED
                    )

        self.notifications_service.notify.assert_not_called()

    def test_pay_in_a_cancelled_tournament(self):
        """A tournament that will not happen takes no payment, and the seat goes"""
        self.tournaments_service.require_tournament.return_value = _tournament(
            status=TournamentStatus.CANCELLED
        )

        for status in (RegistrationStatus.HELD, RegistrationStatus.AWAITING_PAYMENT):
            with self.subTest(registration=status):
                self.repo.update_status.reset_mock()
                self.repo.get_by_player_and_tournament.return_value = _registration(
                    status=status, held_until=now() + timedelta(minutes=5)
                )

                with self.assertRaises(ConflictException) as refusal:
                    self.sut.confirm_own_registration(USER, tournament_id=TOURNAMENT_ID)

                self.assertIn("was cancelled", str(refusal.exception.error_message))
                self.repo.update_status.assert_called_once_with(
                    registration_id=50, status=RegistrationStatus.CANCELLED
                )

        self.notifications_service.notify.assert_not_called()

    def test_pay_inside_the_decklist_deadline_is_refused(self):
        """Paying with no time left to send the list cancels the registration"""
        reference = now()
        self.tournaments_service.require_tournament.return_value = _tournament(
            requires_decklist=True,
            registration_closes_at=reference + timedelta(minutes=5),
            starts_at=reference + timedelta(minutes=9),
        )

        for status in (RegistrationStatus.HELD, RegistrationStatus.AWAITING_PAYMENT):
            with self.subTest(registration=status):
                self.repo.update_status.reset_mock()
                self.repo.get_by_player_and_tournament.return_value = _registration(
                    status=status, held_until=reference + timedelta(minutes=5)
                )

                with self.assertRaises(ConflictException) as refusal:
                    self.sut.confirm_own_registration(USER, tournament_id=TOURNAMENT_ID)

                self.assertIn("decklist deadline", str(refusal.exception.error_message))
                self.repo.update_status.assert_called_once_with(
                    registration_id=50, status=RegistrationStatus.CANCELLED
                )

        self.notifications_service.notify.assert_not_called()

    def test_pay_locks_before_reading_the_tournament(self):
        """The status of the tournament is read only once its row is locked,
        so the start cannot run in between the read and the write"""
        order = MagicMock()
        order.attach_mock(self.repo.lock_for_payment, "lock")
        order.attach_mock(self.tournaments_service.require_tournament, "read_tournament")
        order.attach_mock(self.repo.update_status, "write")
        order.attach_mock(self.repo.release, "release")
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.AWAITING_PAYMENT,
            held_until=now() + timedelta(minutes=5),
        )

        self.sut.confirm_own_registration(USER, tournament_id=TOURNAMENT_ID)

        self.assertEqual(
            [call[0] for call in order.mock_calls],
            ["lock", "read_tournament", "write", "release"],
        )
        self.assertEqual(
            self.repo.lock_for_payment.call_args.kwargs,
            {"registration_id": 50, "tournament_id": TOURNAMENT_ID},
        )

    def test_pay_when_the_tournament_started_under_the_lock(self):
        """The start won the race: the tournament read after the lock is under
        way, so the payment is refused, whatever the first read said"""
        self.tournaments_service.require_tournament.return_value = _tournament(
            status=TournamentStatus.IN_PROGRESS, requires_decklist=True
        )
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.AWAITING_PAYMENT,
            held_until=now() + timedelta(minutes=5),
        )

        with self.assertRaises(ConflictException) as refusal:
            self.sut.confirm_own_registration(USER, tournament_id=TOURNAMENT_ID)

        self.assertIn("already started", str(refusal.exception.error_message))
        self.repo.update_status.assert_called_once_with(
            registration_id=50, status=RegistrationStatus.CANCELLED
        )
        self.repo.release.assert_called_once()
        self.notifications_service.notify.assert_not_called()

    def test_pay_after_the_start_cancelled_the_registration(self):
        """The start cancels whoever had not paid; paying then names the start"""
        self.tournaments_service.require_tournament.return_value = _tournament(
            status=TournamentStatus.IN_PROGRESS
        )
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.CANCELLED
        )

        with self.assertRaises(ConflictException) as refusal:
            self.sut.confirm_own_registration(USER, tournament_id=TOURNAMENT_ID)

        self.assertIn("already started", str(refusal.exception.error_message))
        self.repo.update_status.assert_not_called()
        self.repo.release.assert_called_once()

    def test_pay_reads_the_registration_again_under_the_lock(self):
        """Two payments of the same seat: the second one finds it paid"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.AWAITING_PAYMENT,
            held_until=now() + timedelta(minutes=5),
        )
        self.repo.lock_for_payment.side_effect = None
        self.repo.lock_for_payment.return_value = _registration(
            status=RegistrationStatus.CONFIRMED
        )

        with self.assertRaises(ConflictException):
            self.sut.confirm_own_registration(USER, tournament_id=TOURNAMENT_ID)

        self.repo.update_status.assert_not_called()
        self.repo.release.assert_called_once()

    def test_pay_twice(self):
        """A registration already paid is neither held nor awaiting payment"""
        for status in (
            RegistrationStatus.CONFIRMED,
            RegistrationStatus.REQUIRES_DECKLIST,
            RegistrationStatus.CANCELLED,
        ):
            with self.subTest(status=status):
                self.repo.get_by_player_and_tournament.return_value = _registration(
                    status=status, held_until=now() + timedelta(minutes=5)
                )

                with self.assertRaises(ConflictException):
                    self.sut.confirm_own_registration(USER, tournament_id=TOURNAMENT_ID)

        self.repo.update_status.assert_not_called()

    def test_confirm_without_a_hold(self):
        """Only a held seat can be confirmed"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.WAITLISTED
        )

        with self.assertRaises(ConflictException):
            self.sut.confirm_own_registration(USER, tournament_id=TOURNAMENT_ID)

        self.repo.update_status.assert_not_called()

    def test_confirm_survives_a_failing_notice(self):
        """The confirmation stands even when the bell is down"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.HELD, held_until=now() + timedelta(minutes=5)
        )
        self.notifications_service.notify.side_effect = Exception("bell is down")

        result = self.sut.confirm_own_registration(USER, tournament_id=TOURNAMENT_ID)

        self.assertEqual(result.status, RegistrationStatus.CONFIRMED)

    def test_list_tournament_registrations_goes_through_the_ownership_check(self):
        """The organizer only reads the registrations of their own tournament"""
        self.repo.list_by_tournament.return_value = [_registration()]

        result = self.sut.list_tournament_registrations(
            ORGANIZER, tournament_id=TOURNAMENT_ID, status=RegistrationStatus.CONFIRMED
        )

        self.assertEqual(len(result), 1)
        self.tournaments_service.get_my_tournament.assert_called_once_with(
            organizer=ORGANIZER, tournament_id=TOURNAMENT_ID
        )
        self.repo.list_by_tournament.assert_called_once_with(
            tournament_id=TOURNAMENT_ID, status=RegistrationStatus.CONFIRMED
        )

    def test_list_tournament_registrations_of_another_organizer(self):
        """A tournament of somebody else answers 404"""
        self.tournaments_service.get_my_tournament.side_effect = NotFoundException(
            "Tournament not found."
        )

        with self.assertRaises(NotFoundException):
            self.sut.list_tournament_registrations(ORGANIZER, tournament_id=TOURNAMENT_ID)

        self.repo.list_by_tournament.assert_not_called()

    def test_update_registration_checks_a_player_in(self):
        """Check-in moves a confirmed player, and frees no seat"""
        self.repo.get_by_id.return_value = _registration()

        result = self._update(RegistrationStatus.CHECKED_IN)

        self.assertEqual(result.status, RegistrationStatus.CHECKED_IN)
        self.repo.list_waitlisted.assert_not_called()

    def test_update_registration_check_in_of_a_waitlisted_player(self):
        """Only a confirmed player can be waved in"""
        self.repo.get_by_id.return_value = _registration(
            status=RegistrationStatus.WAITLISTED
        )

        with self.assertRaises(ConflictException):
            self._update(RegistrationStatus.CHECKED_IN)

        self.repo.update_status.assert_not_called()

    def test_update_registration_removes_a_player_and_tells_the_waitlist(self):
        """Removing a player frees the seat and announces it in one batch"""
        self.repo.get_by_id.return_value = _registration()
        self.repo.list_waitlisted.return_value = [_waiting(41), _waiting(42)]

        result = self._update(RegistrationStatus.CANCELLED)

        self.assertEqual(result.status, RegistrationStatus.CANCELLED)
        self.assertEqual(self.notifications_service.notify.call_count, 2)
        self.assertEqual(self.tasks.add_task.call_count, 2)

    def test_update_registration_removing_somebody_twice(self):
        """A seat already given back answers 409"""
        self.repo.get_by_id.return_value = _registration(status=RegistrationStatus.CANCELLED)

        with self.assertRaises(ConflictException):
            self._update(RegistrationStatus.CANCELLED)

    def test_update_registration_of_another_tournament(self):
        """A registration of another tournament answers 404"""
        self.repo.get_by_id.return_value = _registration(tournament_id=999)

        with self.assertRaises(NotFoundException):
            self._update(RegistrationStatus.CHECKED_IN)

    def test_update_registration_that_does_not_exist(self):
        """A missing registration answers 404"""
        self.repo.get_by_id.return_value = None

        with self.assertRaises(NotFoundException):
            self._update(RegistrationStatus.CHECKED_IN)

    def test_update_registration_with_a_status_the_organizer_cannot_set(self):
        """The organizer does not hold seats for players"""
        with self.assertRaises(ConflictException):
            self._update(RegistrationStatus.HELD)

        self.repo.get_by_id.assert_not_called()

class TestBatchCheckIn(TestCase):
    """Checking a whole selection of players in, which is what makes the
    start of a tournament usable at all.

    The start demands that every player has checked in. With only the
    one-registration route, a field of 32 is 32 requests from the screen, so
    the organizer would either not use the start or would be clicking for a
    minute before the first round.
    """

    def setUp(self):
        self.repo = MagicMock()
        self.tournaments_service = MagicMock()

        self.tournaments_service.get_my_tournament.return_value = _tournament()
        self.repo.list_by_ids.return_value = [
            _seated(50, 40),
            _seated(51, 41),
            _seated(52, 42),
        ]
        self.repo.check_in_many.side_effect = lambda tournament_id, registration_ids: [
            _seated(registration_id, registration_id - 10,
                    status=RegistrationStatus.CHECKED_IN)
            for registration_id in registration_ids
        ]

        self.sut = RegistrationsService(
            repo=self.repo,
            tournaments_service=self.tournaments_service,
            players_repo=MagicMock(),
            organizers_service=MagicMock(),
            notifications_service=MagicMock(),
            resend_client=MagicMock(),
        )

    def _check_in(self, *registration_ids: int):
        """Check this selection of registrations in."""
        return self.sut.check_in_registrations(
            ORGANIZER,
            tournament_id=TOURNAMENT_ID,
            registration_ids=list(registration_ids),
        )

    def test_a_whole_selection_is_checked_in_at_once(self):
        """Three names ticked, one request, one transaction. The answer
        carries the rows that changed so the screen redraws from it instead
        of asking for the list again."""
        batch = self._check_in(50, 51, 52)

        self.repo.check_in_many.assert_called_once_with(
            tournament_id=TOURNAMENT_ID, registration_ids=[50, 51, 52]
        )
        self.assertEqual([entry.id for entry in batch.checked_in], [50, 51, 52])
        self.assertTrue(
            all(
                entry.status == RegistrationStatus.CHECKED_IN
                for entry in batch.checked_in
            )
        )

    def test_the_same_registration_named_twice_is_one_check_in(self):
        """A screen can send a duplicate; it is still one player arriving"""
        self.repo.list_by_ids.return_value = [_seated(50, 40), _seated(51, 41)]

        self._check_in(50, 50, 51)

        self.repo.check_in_many.assert_called_once_with(
            tournament_id=TOURNAMENT_ID, registration_ids=[50, 51]
        )

    def test_a_player_already_checked_in_does_not_fail_the_batch(self):
        """The reason the batch is softer here than the one-registration
        route, which answers 409 for it: a selection of the whole list always
        holds a few who were already waved in, and refusing would mean the
        "check everybody in" button stops working after the first click.
        It is reported apart from what changed, never as a change."""
        self.repo.list_by_ids.return_value = [
            _seated(50, 40, status=RegistrationStatus.CHECKED_IN),
            _seated(51, 41),
        ]

        batch = self._check_in(50, 51)

        self.repo.check_in_many.assert_called_once_with(
            tournament_id=TOURNAMENT_ID, registration_ids=[51]
        )
        self.assertEqual([entry.id for entry in batch.checked_in], [51])
        self.assertEqual([entry.id for entry in batch.already_checked_in], [50])

    def test_a_cancelled_registration_refuses_the_whole_batch(self):
        """Somebody who gave the seat back is not a player of the tournament,
        so naming them is a mistake about who is in it. Skipping the row
        quietly is the one outcome that must not happen — a check-in asked
        for, not performed, and nothing in the answer saying so."""
        self.repo.list_by_ids.return_value = [
            _seated(50, 40),
            _seated(51, 41, status=RegistrationStatus.CANCELLED),
        ]

        with self.assertRaises(ConflictException) as caught:
            self._check_in(50, 51)

        self.repo.check_in_many.assert_not_called()
        self.assertEqual(caught.exception.reason, "registrations_not_confirmed")

    def test_the_refusal_names_the_rows_in_the_way(self):
        """The organizer has to know which of the names they ticked is the
        problem, and in which state it is"""
        self.repo.list_by_ids.return_value = [
            _seated(50, 40),
            _seated(51, 41, status=RegistrationStatus.WAITLISTED),
        ]

        with self.assertRaises(ConflictException) as caught:
            self._check_in(50, 51)

        self.assertEqual(
            caught.exception.details["refused"],
            [
                {
                    "registrationId": 51,
                    "playerId": 41,
                    "playerName": "Jogador 41",
                    "status": "waitlisted",
                }
            ],
        )

    def test_a_waitlisted_player_cannot_be_waved_in_by_the_batch(self):
        """The queue is not the field: a seat has to be claimed and confirmed
        before anybody checks in on it"""
        self.repo.list_by_ids.return_value = [
            _seated(50, 40, status=RegistrationStatus.WAITLISTED)
        ]

        with self.assertRaises(ConflictException):
            self._check_in(50)

    def test_a_registration_of_another_tournament_is_not_found(self):
        """The read is narrowed by the tournament, so an id belonging to
        somebody else's tournament comes back missing rather than readable.
        Nothing is written, and the organizer is told which ids were wrong."""
        self.repo.list_by_ids.return_value = [_seated(50, 40)]

        with self.assertRaises(NotFoundException) as caught:
            self._check_in(50, 999)

        self.repo.check_in_many.assert_not_called()
        self.assertIn("999", str(caught.exception))

    def test_a_tournament_of_another_organizer_is_not_found(self):
        """The guard is the same one the rest of the organizer side uses"""
        self.tournaments_service.get_my_tournament.side_effect = NotFoundException(
            "Tournament not found."
        )

        with self.assertRaises(NotFoundException):
            self._check_in(50)

        self.repo.list_by_ids.assert_not_called()
