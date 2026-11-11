"""
@module: test_registrations_service
"""

import logging
from datetime import datetime, timedelta
from unittest import TestCase
from unittest.mock import MagicMock, patch

import requests

from application.domain.enums.card_format import CardFormat
from application.domain.enums.card_game import CardGame
from application.domain.enums.notification_type import NotificationType
from application.domain.enums.refund_reason import RefundReason
from application.domain.enums.refund_status import RefundStatus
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
from application.domain.models.registered_tournament import TournamentStanding
from application.domain.models.registration import Registration
from application.domain.models.tournament import Tournament
from application.domain.models.user import User
from application.services.registrations_service import (
    PAYMENT_UNDER_REVIEW_REASON,
    WAITLIST_RULES_REQUIRED_REASON,
    RegistrationsService,
    payment_created_at,
)
from utils.datetime_utils import APP_TIMEZONE, now
from utils.exceptions.common_exceptions import (
    ConflictException,
    ExternalServiceException,
    ForbiddenException,
    NotFoundException,
    RepositoryException,
)

# The seat offer, the payment hold, the refund and the payable check are private helpers of the
# service that these tests run (and replace) on their own, on purpose.
# pylint: disable=protected-access

MAX_PLAYERS = 32
TOURNAMENT_ID = 30
PAYMENT_ID = "123"
GONE = (
    "Esta vaga não está mais reservada para você: o prazo de 30 minutos terminou ou ela "
    "foi recusada. Se ainda quiser jogar, entre na fila de novo."
)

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


def _payment(**overrides) -> dict:
    """An approved payment of the total due of the default tournament (R$ 42,80)."""
    data = {
        "id": 123,
        "status": "approved",
        "external_reference": "ref-1",
        "transaction_amount": 42.8,
    }
    data.update(overrides)
    return data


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
        self.payment_accounts_service = MagicMock()
        self.mercado_pago_client = MagicMock()
        self.tasks = MagicMock()

        self.tournaments_service.require_tournament.return_value = _tournament()
        self.tournaments_service.get_my_tournament.return_value = _tournament()
        self.organizers_service.get_profile.return_value = None
        self.players_repo.get_or_create_by_user.return_value = PLAYER
        self.players_repo.get_by_user_id.return_value = PLAYER
        self.repo.get_by_player_and_tournament.return_value = None
        self.repo.count_occupied_seats.return_value = 0
        self.repo.count_waitlisted.return_value = 0
        self.repo.expire_offers.return_value = []
        self.repo.offer_seats.return_value = []
        self.repo.list_overdue_checkouts.return_value = []
        self.repo.count_overdue_checkouts.return_value = 0
        self.repo.count_seats_taken_by_others.return_value = 0
        self.repo.expire_abandoned_checkouts.return_value = 0
        self.mercado_pago_client.search_payments.return_value = []
        # The suite does not depend on the hour it runs: the night and its pause are
        # switched off here and tested where the clock is set.
        self.quiet_patch = patch(
            "application.services.registrations_service.in_quiet_hours", return_value=False
        )
        self.deadline_patch = patch(
            "application.services.registrations_service.offer_deadline",
            side_effect=lambda start: start + timedelta(minutes=30),
        )
        self.quiet_patch.start()
        self.deadline_patch.start()
        self.addCleanup(patch.stopall)
        self.repo.create.side_effect = lambda registration: registration
        self.repo.update_status.side_effect = self._stored_status
        self.repo.reactivate.side_effect = self._stored_reactivated
        # Under the lock the row reads the same as before it, unless a test
        # says somebody wrote in between.
        self.repo.lock_for_payment.side_effect = (
            lambda **_: self.repo.get_by_player_and_tournament.return_value
        )
        self.resend_client.send_waitlist_offer_email.return_value = "resend-id"
        self.resend_client.send_waitlist_expired_email.return_value = "resend-id"
        self.payment_accounts_service.require_access_token.return_value = "STORE-token"
        self.payment_accounts_service.refund.return_value = True
        # An error that is not a refusal of the store's token marks nothing.
        self.payment_accounts_service.disconnect_on_refusal.return_value = None
        self.mercado_pago_client.create_registration_preference.return_value = {
            "init_point": "https://mercadopago.test/checkout"
        }
        self.repo.mark_paid.side_effect = (
            lambda registration_id, status, payment_id: _registration(
                id=registration_id, status=status, payment_id=payment_id
            )
        )
        self.repo.set_payment_reference.side_effect = (
            lambda registration_id, payment_reference: _registration(
                id=registration_id,
                status=RegistrationStatus.HELD,
                held_until=now() + timedelta(minutes=5),
                payment_reference=payment_reference,
            )
        )

        self.sut = RegistrationsService(
            repo=self.repo,
            tournaments_service=self.tournaments_service,
            players_repo=self.players_repo,
            organizers_service=self.organizers_service,
            notifications_service=self.notifications_service,
            resend_client=self.resend_client,
            payment_accounts_service=self.payment_accounts_service,
            mercado_pago_client=self.mercado_pago_client,
        )

    @staticmethod
    def _stored_status(registration_id, status, held_until=None) -> Registration:
        """Answer what the repository would answer after a status change."""
        return _registration(id=registration_id, status=status, held_until=held_until)

    @staticmethod
    def _stored_reactivated(
        registration_id, status, registered_at, held_until=None, waitlist_rules_accepted_at=None
    ) -> Registration:
        """Answer what the repository would answer after reviving a row."""
        return _registration(
            id=registration_id,
            status=status,
            registered_at=registered_at,
            held_until=held_until,
            waitlist_rules_accepted_at=waitlist_rules_accepted_at,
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
        """A paid tournament with room keeps the seat for twenty minutes to pay"""
        result = self.sut.register(USER, tournament_id=TOURNAMENT_ID)

        self.assertEqual(result.status, RegistrationStatus.AWAITING_PAYMENT)
        self.assertEqual(result.held_until - result.registered_at, timedelta(minutes=20))
        self.assertEqual(result.player.id, PLAYER.id)
        self.assertEqual(result.tournament_id, TOURNAMENT_ID)
        self.players_repo.get_or_create_by_user.assert_called_once_with(user=USER)
        self.repo.create.assert_called_once()

    def test_register_checks_the_store_account_in_the_database_for_a_seat_to_pay(self):
        """A seat that awaits payment asks the account of the store, and only the database"""
        self.sut.register(USER, tournament_id=TOURNAMENT_ID)

        self.payment_accounts_service.require_account_for_player.assert_called_once_with(
            company_id=10
        )
        self.payment_accounts_service.require_access_token.assert_not_called()
        self.mercado_pago_client.search_payments.assert_not_called()

    def test_register_refuses_a_seat_to_pay_when_the_store_has_no_usable_account(self):
        """Missing or lost, the sign-up answers its 409 and writes nothing"""
        for reason in ("payment_account_missing", "payment_account_disconnected"):
            with self.subTest(reason=reason):
                self.repo.reset_mock()
                self.payment_accounts_service.require_account_for_player.side_effect = (
                    ConflictException("unavailable", reason=reason)
                )

                with self.assertRaises(ConflictException) as refusal:
                    self.sut.register(USER, tournament_id=TOURNAMENT_ID)

                self.assertEqual(refusal.exception.reason, reason)
                self.repo.create.assert_not_called()
                self.repo.reactivate.assert_not_called()
                self.assertEqual(self._calls_of_the_repo()[-1], "release")

    def test_register_in_the_queue_never_asks_the_account(self):
        """The seat is charged only when offered, so a lost connection does not close the queue"""
        self.tournaments_service.require_tournament.return_value = _tournament(
            allows_waitlist=True
        )
        self.repo.count_occupied_seats.return_value = MAX_PLAYERS
        self.payment_accounts_service.require_account_for_player.side_effect = ConflictException(
            "unavailable", reason="payment_account_disconnected"
        )

        result = self.sut.register(USER, tournament_id=TOURNAMENT_ID, accept_waitlist_rules=True)

        self.assertEqual(result.status, RegistrationStatus.WAITLISTED)
        self.payment_accounts_service.require_account_for_player.assert_not_called()

    def test_register_in_a_free_tournament_never_asks_the_account(self):
        """A free tournament takes no payment, so the account is none of its business"""
        self.tournaments_service.require_tournament.return_value = _tournament(entry_fee=0)

        self.sut.register(USER, tournament_id=TOURNAMENT_ID)

        self.payment_accounts_service.require_account_for_player.assert_not_called()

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

        with self.assertRaises(ConflictException) as refusal:
            self.sut.register(USER, tournament_id=TOURNAMENT_ID)

        self._assert_refusal(
            refusal, "registration_closed", "As inscrições deste torneio não estão abertas."
        )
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

        with self.assertRaises(ConflictException) as refusal:
            self.sut.register(USER, tournament_id=TOURNAMENT_ID)

        self._assert_refusal(
            refusal, "tournament_full", "O torneio lotou e não tem fila de espera."
        )
        self.repo.create.assert_not_called()

    def test_register_when_full_with_a_waitlist(self):
        """A full tournament that keeps a queue answers a waitlisted registration"""
        self.tournaments_service.require_tournament.return_value = _tournament(
            allows_waitlist=True
        )
        self.repo.count_occupied_seats.return_value = MAX_PLAYERS

        result = self.sut.register(USER, tournament_id=TOURNAMENT_ID, accept_waitlist_rules=True)

        self.assertEqual(result.status, RegistrationStatus.WAITLISTED)
        self.repo.create.assert_called_once()

    def test_register_when_the_waitlist_is_full(self):
        """The queue stops at half the seats, rounded down"""
        self.tournaments_service.require_tournament.return_value = _tournament(
            allows_waitlist=True
        )
        self.repo.count_occupied_seats.return_value = MAX_PLAYERS
        self.repo.count_waitlisted.return_value = MAX_PLAYERS // 2

        with self.assertRaises(ConflictException) as refusal:
            self.sut.register(USER, tournament_id=TOURNAMENT_ID)

        self._assert_refusal(
            refusal, "waitlist_full", "O torneio e a fila de espera estão lotados."
        )
        self.repo.create.assert_not_called()

    def test_register_with_the_last_place_of_the_waitlist(self):
        """One short of the limit still gets into the queue"""
        self.tournaments_service.require_tournament.return_value = _tournament(
            allows_waitlist=True
        )
        self.repo.count_occupied_seats.return_value = MAX_PLAYERS
        self.repo.count_waitlisted.return_value = MAX_PLAYERS // 2 - 1

        result = self.sut.register(USER, tournament_id=TOURNAMENT_ID, accept_waitlist_rules=True)

        self.assertEqual(result.status, RegistrationStatus.WAITLISTED)

    def _calls_of_the_repo(self) -> list[str]:
        """The order in which the service touched the repository"""
        return [call[0] for call in self.repo.method_calls]

    def test_register_locks_the_tournament_before_it_counts_and_writes(self):
        """lock -> count of the seats -> write, so simultaneous sign-ups line up behind the lock"""
        self.sut.register(USER, tournament_id=TOURNAMENT_ID)

        calls = self._calls_of_the_repo()

        self.repo.lock_tournament.assert_called_once_with(tournament_id=TOURNAMENT_ID)
        self.assertLess(calls.index("lock_tournament"), calls.index("count_occupied_seats"))
        self.assertLess(calls.index("count_occupied_seats"), calls.index("create"))
        self.assertLess(calls.index("lock_tournament"), calls.index("get_by_player_and_tournament"))

    def test_register_again_reads_the_old_row_and_revives_it_under_the_lock(self):
        """The reactivation is decided and written inside the same lock"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.CANCELLED
        )

        self.sut.register(USER, tournament_id=TOURNAMENT_ID)

        calls = self._calls_of_the_repo()

        self.assertLess(calls.index("lock_tournament"), calls.index("get_by_player_and_tournament"))
        self.assertLess(calls.index("count_occupied_seats"), calls.index("reactivate"))

    def test_register_gives_the_lock_back_on_a_refusal_and_never_asks_the_gateway(self):
        """A 409 that wrote nothing releases the row, and the gateway stays out of the lock"""
        self.repo.get_by_player_and_tournament.return_value = _registration()

        with self.assertRaises(ConflictException):
            self.sut.register(USER, tournament_id=TOURNAMENT_ID)

        self.assertEqual(self._calls_of_the_repo()[-1], "release")
        self.mercado_pago_client.search_payments.assert_not_called()

    def test_register_does_not_lock_for_a_refusal_it_can_make_without_it(self):
        """A closed tournament or an organizer never waits for the row"""
        self.tournaments_service.require_tournament.return_value = _tournament(
            status=TournamentStatus.CANCELLED
        )

        with self.assertRaises(ConflictException):
            self.sut.register(USER, tournament_id=TOURNAMENT_ID)

        self.repo.lock_tournament.assert_not_called()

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
            revived["held_until"] - revived["registered_at"], timedelta(minutes=20)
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
            revived["held_until"] - revived["registered_at"], timedelta(minutes=20)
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

        self.assertEqual(
            refusal.exception.error_message,
            "As inscrições fecharam: o prazo da decklist já passou.",
        )
        self.assertEqual(refusal.exception.reason, "decklist_closed")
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

        with self.assertRaises(ConflictException) as refusal:
            self.sut.register(USER, tournament_id=TOURNAMENT_ID)

        self._assert_refusal(
            refusal, "already_registered", "Você já está inscrito neste torneio."
        )
        self.repo.create.assert_not_called()
        self.repo.reactivate.assert_not_called()

    def _assert_refusal(self, refusal, reason: str, message: str) -> None:
        """The 409 of a sign-up carries its stable reason and its exact sentence"""
        self.assertEqual(refusal.exception.reason, reason)
        self.assertEqual(refusal.exception.error_message, message)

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

    def _ended_tournament(self, status: TournamentStatus):
        """Have the repository answer a tournament in this status, with a final table."""
        self.tournaments_service.require_tournament.return_value = _tournament(status=status)
        self.repo.get_by_player_and_tournament.return_value = _registration(placement=1)
        self.repo.list_standings.return_value = [
            TournamentStanding(placement=1, player_id=40, name="Gilson", points_awarded=200)
        ]

    def test_get_my_tournament_of_a_finished_one_brings_the_standings(self):
        """A finished tournament comes with its own registration and the final table"""
        self._ended_tournament(TournamentStatus.FINISHED)

        result = self.sut.get_my_tournament(USER, tournament_id=TOURNAMENT_ID)

        self.assertEqual(result.tournament.status, TournamentStatus.FINISHED)
        self.assertEqual(result.registration.placement, 1)
        self.assertEqual([line.name for line in result.standings], ["Gilson"])
        self.repo.list_standings.assert_called_once_with(tournament_id=TOURNAMENT_ID)
        self.repo.get_by_player_and_tournament.assert_called_once_with(
            player_id=PLAYER.id, tournament_id=TOURNAMENT_ID
        )

    def test_get_my_tournament_not_finished_has_no_standings_and_reads_none(self):
        """Open, under way or cancelled: no table, and the query is not even made"""
        for status in (
            TournamentStatus.OPEN,
            TournamentStatus.CLOSED,
            TournamentStatus.IN_PROGRESS,
            TournamentStatus.CANCELLED,
        ):
            with self.subTest(status=status):
                self._ended_tournament(status)
                self.repo.list_standings.reset_mock()

                result = self.sut.get_my_tournament(USER, tournament_id=TOURNAMENT_ID)

                self.assertEqual(result.standings, [])
                self.assertEqual(result.tournament.status, status)
                self.repo.list_standings.assert_not_called()

    def test_get_my_tournament_without_a_registration_is_not_found(self):
        """Not signed up, in any state: 404, and the tournament is not even loaded"""
        self.repo.get_by_player_and_tournament.return_value = None

        with self.assertRaises(NotFoundException):
            self.sut.get_my_tournament(USER, tournament_id=TOURNAMENT_ID)

        self.tournaments_service.require_tournament.assert_not_called()
        self.repo.list_standings.assert_not_called()

    def test_get_my_tournament_of_an_account_that_never_played_is_not_found(self):
        """No player profile, no registration: 404"""
        self.players_repo.get_by_user_id.return_value = None

        with self.assertRaises(NotFoundException):
            self.sut.get_my_tournament(USER, tournament_id=TOURNAMENT_ID)

        self.repo.get_by_player_and_tournament.assert_not_called()

    def test_get_my_tournament_of_a_missing_tournament_is_not_found(self):
        """A registration that points at nothing is the same 404"""
        self.repo.get_by_player_and_tournament.return_value = _registration()
        self.tournaments_service.require_tournament.side_effect = NotFoundException(
            "Tournament not found."
        )

        with self.assertRaises(NotFoundException):
            self.sut.get_my_tournament(USER, tournament_id=TOURNAMENT_ID)

    def test_get_my_tournament_of_a_draft_is_not_found(self):
        """A draft is nobody's to see, a registration in it or not"""
        self._ended_tournament(TournamentStatus.DRAFT)

        with self.assertRaises(NotFoundException):
            self.sut.get_my_tournament(USER, tournament_id=TOURNAMENT_ID)

        self.repo.list_standings.assert_not_called()

    def test_get_my_tournament_refuses_an_organizer(self):
        """An organizer account has no registrations: 403, and nothing is read"""
        self.organizers_service.get_profile.return_value = ORGANIZER

        with self.assertRaises(ForbiddenException):
            self.sut.get_my_tournament(USER, tournament_id=TOURNAMENT_ID)

        self.players_repo.get_by_user_id.assert_not_called()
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

    def _free_seats(self, seats: int):
        """Leave exactly this many seats free in the tournament."""
        self.repo.count_occupied_seats.return_value = MAX_PLAYERS - seats

    def _offered(self, *player_ids: int, held_for: int = 20) -> list:
        """What the repository answers when it hands the seats to these players."""
        offered = [
            _waiting(
                player_id,
                status=RegistrationStatus.HELD,
                held_until=now() + timedelta(minutes=held_for),
            )
            for player_id in player_ids
        ]
        self.repo.offer_seats.return_value = offered

        return offered

    def _cancel(self):
        """Have the logged-in player give the confirmed seat back."""
        self.repo.get_by_player_and_tournament.return_value = _registration()
        self.sut.cancel_own_registration(USER, tournament_id=TOURNAMENT_ID, tasks=self.tasks)

    def test_cancel_own_registration_offers_the_seat_to_the_first_of_the_queue_only(self):
        """One seat opens, so one player is offered it, for thirty minutes, and told"""
        self._free_seats(1)
        self._offered(41)

        self._cancel()

        self.assertEqual(
            self.repo.update_status.call_args.kwargs["status"], RegistrationStatus.CANCELLED
        )
        self.repo.lock_tournament.assert_called_once_with(tournament_id=TOURNAMENT_ID)
        offer = self.repo.offer_seats.call_args.kwargs
        self.assertEqual(offer["seats"], 1)
        self.assertEqual(offer["held_until"] - offer["now"], timedelta(minutes=30))
        self.repo.commit.assert_called_once()
        self.notifications_service.notify.assert_called_once()
        told = self.notifications_service.notify.call_args.kwargs
        self.assertEqual(told["user_id"], 41)
        self.assertEqual(told["notification_type"], NotificationType.WAITLIST_SEAT_OPEN)
        # The tournament is paid, so the bell opens the payment.
        self.assertEqual(told["link"], f"/campeonatos/{TOURNAMENT_ID}/pagamento")
        self.assertIn("é sua por 30 minutos", told["body"])
        self.assertIn("Cup do Bairro", told["body"])
        self.assertRegex(
            told["body"], r"Aceite até \d\d:\d\d de \d\d/\d\d ou ela passa para o próximo da fila\."
        )
        self.tasks.add_task.assert_called_once()

    def test_two_free_seats_are_offered_to_the_first_two(self):
        """Two seats, two offers: the repository is asked for both, and both are told"""
        self._free_seats(2)
        self._offered(41, 42)

        self._cancel()

        self.assertEqual(self.repo.offer_seats.call_args.kwargs["seats"], 2)
        self.assertEqual(
            [call.kwargs["user_id"] for call in self.notifications_service.notify.call_args_list],
            [41, 42],
        )
        self.assertEqual(self.tasks.add_task.call_count, 2)

    def test_no_free_seat_offers_nothing(self):
        """The cancelled seat was taken in between (or never counted): nobody is offered"""
        self._free_seats(0)

        self._cancel()

        self.repo.offer_seats.assert_not_called()
        self.notifications_service.notify.assert_not_called()
        self.repo.commit.assert_called_once()

    def test_the_offer_email_carries_the_deadline_and_whether_it_is_paid(self):
        """The queued email is the offer one, with the deadline and the right button"""
        self._free_seats(1)
        offered = self._offered(41)

        self._cancel()
        queued = self.tasks.add_task.call_args
        queued.args[0](**queued.kwargs)

        self.resend_client.send_waitlist_offer_email.assert_called_once_with(
            email="player41@email.com",
            player_name="Player 41",
            tournament_name="Cup do Bairro",
            tournament_id=TOURNAMENT_ID,
            held_until=offered[0].held_until,
            paid=True,
        )
        self.repo.set_waitlist_email_id.assert_called_once_with(
            registration_id=141, email_id="resend-id"
        )

    def test_the_offer_email_of_a_free_tournament_is_not_paid(self):
        """Free tournament: the button is 'Aceitar vaga'"""
        self.tournaments_service.require_tournament.return_value = _tournament(entry_fee=0)
        self._free_seats(1)
        self._offered(41)

        self._cancel()
        queued = self.tasks.add_task.call_args
        queued.args[0](**queued.kwargs)

        self.assertFalse(self.resend_client.send_waitlist_offer_email.call_args.kwargs["paid"])

    def test_the_bell_of_a_free_offer_opens_the_tournament(self):
        """No payment to make: the bell keeps opening the tournament page"""
        self.tournaments_service.require_tournament.return_value = _tournament(entry_fee=0)
        self._free_seats(1)
        self._offered(41)

        self._cancel()

        self.assertEqual(
            self.notifications_service.notify.call_args.kwargs["link"],
            f"/campeonatos/{TOURNAMENT_ID}",
        )

    def test_the_job_has_no_response_so_the_email_leaves_at_once(self):
        """Without a scheduler (the job) the email is sent right away"""
        self._free_seats(1)
        self._offered(41)

        done = self.sut._offer_free_seats(
            tournament_id=TOURNAMENT_ID, tasks=None, ask_gateway=True
        )

        self.assertEqual((done.offered, done.expired), (1, 0))
        self.resend_client.send_waitlist_offer_email.assert_called_once()
        self.tasks.add_task.assert_not_called()

    def test_the_email_failure_never_undoes_the_offer(self):
        """A mail provider outage is logged and nothing else happens"""
        self._free_seats(1)
        self._offered(41)
        self.resend_client.send_waitlist_offer_email.side_effect = Exception("resend is down")

        self._cancel()
        queued = self.tasks.add_task.call_args
        queued.args[0](**queued.kwargs)

        self.repo.commit.assert_called_once()
        self.repo.set_waitlist_email_id.assert_not_called()

    def test_a_player_without_an_email_is_only_told_in_the_bell(self):
        """No email on file: the bell is enough and nothing is sent"""
        self._free_seats(1)
        self.repo.offer_seats.return_value = [
            _waiting(
                41,
                status=RegistrationStatus.HELD,
                held_until=now() + timedelta(minutes=30),
                player=Player(id=41, user_id=41, name="Player 41"),
            )
        ]

        self._cancel()
        queued = self.tasks.add_task.call_args
        queued.args[0](**queued.kwargs)

        self.notifications_service.notify.assert_called_once()
        self.resend_client.send_waitlist_offer_email.assert_not_called()

    def test_a_failing_bell_does_not_stop_the_next_player_from_being_told(self):
        """A notice that blows up is logged, and the next player is still told"""
        self._free_seats(2)
        self._offered(41, 42)
        self.notifications_service.notify.side_effect = [Exception("bell is down"), None]

        self._cancel()

        self.assertEqual(self.notifications_service.notify.call_count, 2)
        self.assertEqual(self.tasks.add_task.call_count, 1)

    def test_a_failure_while_offering_does_not_break_the_cancellation(self):
        """The cancellation is stored; the job offers the seat a minute later"""
        self.repo.lock_tournament.side_effect = RepositoryException("db is down")

        with self.assertLogs("application.services.registrations_service", "ERROR"):
            self._cancel()

        self.repo.release.assert_called()
        self.notifications_service.notify.assert_not_called()

    def test_an_offer_that_ran_out_cancels_the_registration_and_tells_the_player(self):
        """Lost turn: bell with the new type, and the short email"""
        self._free_seats(0)
        self.repo.expire_offers.return_value = [
            _waiting(41, status=RegistrationStatus.CANCELLED)
        ]

        done = self.sut._offer_free_seats(
            tournament_id=TOURNAMENT_ID, tasks=None, ask_gateway=True
        )

        self.assertEqual((done.offered, done.expired), (0, 1))
        told = self.notifications_service.notify.call_args.kwargs
        self.assertEqual(told["notification_type"], NotificationType.WAITLIST_OFFER_EXPIRED)
        self.assertEqual(told["title"], "Você perdeu a vez em Cup do Bairro")
        self.assertEqual(
            told["body"],
            "O prazo de 30 minutos terminou e sua inscrição saiu da fila. "
            "Se ainda quiser jogar, entre na fila de novo.",
        )
        self.resend_client.send_waitlist_expired_email.assert_called_once_with(
            email="player41@email.com",
            player_name="Player 41",
            tournament_name="Cup do Bairro",
            tournament_id=TOURNAMENT_ID,
        )
        self.resend_client.send_waitlist_offer_email.assert_not_called()
        self.repo.set_waitlist_email_id.assert_not_called()

    def test_an_expired_offer_passes_the_seat_to_the_next_in_the_same_pass(self):
        """The player who lost the turn frees the seat the job offers to the next one"""
        self._free_seats(1)
        self.repo.expire_offers.return_value = [
            _waiting(41, status=RegistrationStatus.CANCELLED)
        ]
        self._offered(42)

        done = self.sut._offer_free_seats(
            tournament_id=TOURNAMENT_ID, tasks=None, ask_gateway=True
        )

        self.assertEqual((done.offered, done.expired), (1, 1))
        kinds = [
            call.kwargs["notification_type"]
            for call in self.notifications_service.notify.call_args_list
        ]
        self.assertEqual(
            kinds, [NotificationType.WAITLIST_OFFER_EXPIRED, NotificationType.WAITLIST_SEAT_OPEN]
        )

    def test_a_payment_that_ran_out_frees_the_seat_the_job_offers(self):
        """awaiting_payment past its deadline no longer counts as a seat, so the count
        leaves it free and the next one in the queue is offered it"""
        self._free_seats(1)
        self._offered(41)

        done = self.sut._offer_free_seats(
            tournament_id=TOURNAMENT_ID, tasks=None, ask_gateway=True
        )

        self.assertEqual(done.offered, 1)
        self.assertEqual(self.repo.offer_seats.call_args.kwargs["seats"], 1)

    def test_nothing_moves_once_the_tournament_is_not_open(self):
        """Started, finished, cancelled or still a draft: no offer, no expiry, no notice"""
        for status in (
            TournamentStatus.IN_PROGRESS,
            TournamentStatus.FINISHED,
            TournamentStatus.CANCELLED,
            TournamentStatus.DRAFT,
        ):
            with self.subTest(status=status):
                self.tournaments_service.require_tournament.return_value = _tournament(
                    status=status
                )
                self._free_seats(1)

                done = self.sut._offer_free_seats(
            tournament_id=TOURNAMENT_ID, tasks=None, ask_gateway=True
        )

                self.assertEqual((done.offered, done.expired), (0, 0))
                self.repo.expire_offers.assert_not_called()
                self.repo.offer_seats.assert_not_called()
                self.repo.release.assert_called()
                self.notifications_service.notify.assert_not_called()

    def test_nothing_is_offered_once_the_sign_ups_closed(self):
        """Past registration_closes_at the offers still run out, but no new one is made"""
        self.tournaments_service.require_tournament.return_value = _tournament(
            registration_closes_at=now() - timedelta(minutes=1)
        )
        self._free_seats(1)

        self.sut._offer_free_seats(
            tournament_id=TOURNAMENT_ID, tasks=None, ask_gateway=True
        )

        self.repo.expire_offers.assert_called_once()
        self.repo.offer_seats.assert_not_called()

    def test_nothing_is_offered_inside_the_decklist_deadline(self):
        """A seat nobody could take in time (the list is due ten minutes before the start)"""
        reference = now()
        self.tournaments_service.require_tournament.return_value = _tournament(
            requires_decklist=True,
            registration_closes_at=reference + timedelta(minutes=5),
            starts_at=reference + timedelta(minutes=9),
        )
        self._free_seats(1)

        self.sut._offer_free_seats(
            tournament_id=TOURNAMENT_ID, tasks=None, ask_gateway=True
        )

        self.repo.offer_seats.assert_not_called()
        self.notifications_service.notify.assert_not_called()

    def test_cancelling_a_seat_after_the_decklist_deadline_offers_nothing(self):
        """The same rule, through the cancellation"""
        reference = now()
        self.tournaments_service.require_tournament.return_value = _tournament(
            requires_decklist=True,
            registration_closes_at=reference + timedelta(minutes=5),
            starts_at=reference + timedelta(minutes=9),
        )
        self._free_seats(1)

        self._cancel()

        self.repo.offer_seats.assert_not_called()
        self.tasks.add_task.assert_not_called()

    def test_cancel_own_registration_from_the_waitlist_frees_no_seat(self):
        """Leaving the queue frees no seat, so there is nothing to offer"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.WAITLISTED
        )

        self.sut.cancel_own_registration(USER, tournament_id=TOURNAMENT_ID, tasks=self.tasks)

        self.repo.lock_tournament.assert_not_called()
        self.notifications_service.notify.assert_not_called()

    def test_cancel_own_registration_frees_the_seat_of_a_live_offer_or_payment(self):
        """A hold or a payment inside its deadline was holding a seat"""
        for status in (
            RegistrationStatus.HELD,
            RegistrationStatus.AWAITING_PAYMENT,
            RegistrationStatus.REQUIRES_DECKLIST,
        ):
            with self.subTest(status=status):
                self.repo.lock_tournament.reset_mock()
                self.repo.get_by_player_and_tournament.return_value = _registration(
                    status=status, held_until=now() + timedelta(minutes=5)
                )

                self.sut.cancel_own_registration(
                    USER, tournament_id=TOURNAMENT_ID, tasks=self.tasks
                )

                self.repo.lock_tournament.assert_called_once()

    def test_cancel_own_registration_with_an_expired_hold_frees_nothing(self):
        """An expired hold was holding nothing, so no seat opened"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.HELD, held_until=now() - timedelta(minutes=1)
        )

        self.sut.cancel_own_registration(USER, tournament_id=TOURNAMENT_ID, tasks=self.tasks)

        self.repo.lock_tournament.assert_not_called()

    def test_cancel_own_registration_already_cancelled(self):
        """Cancelling twice answers 409"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.CANCELLED
        )

        with self.assertRaises(ConflictException):
            self.sut.cancel_own_registration(USER, tournament_id=TOURNAMENT_ID, tasks=self.tasks)

        self.repo.update_status.assert_not_called()

    def test_cancel_own_registration_once_the_tournament_started_ended_or_was_cancelled(self):
        """Under way, finished or cancelled answers 409 and touches nothing: the
        seat was played, and giving it back would take it out of the standings"""
        for status in (
            TournamentStatus.IN_PROGRESS,
            TournamentStatus.FINISHED,
            TournamentStatus.CANCELLED,
        ):
            with self.subTest(status=status):
                self.repo.update_status.reset_mock()
                self.repo.lock_tournament.reset_mock()
                self.tournaments_service.require_tournament.return_value = _tournament(
                    status=status
                )
                self.repo.get_by_player_and_tournament.return_value = _registration()

                with patch.object(self.sut, "_offer_quietly") as offer:
                    with self.assertRaises(ConflictException) as ctx:
                        self.sut.cancel_own_registration(
                            USER, tournament_id=TOURNAMENT_ID, tasks=self.tasks
                        )

                self.assertIn("can no longer be given back", str(ctx.exception))
                self.repo.update_status.assert_not_called()
                offer.assert_not_called()
                self.repo.lock_tournament.assert_not_called()

    def test_cancel_own_registration_of_a_stranger_to_a_finished_tournament_is_not_found(self):
        """Who never signed up gets 404 before the 409, so the answer does not
        tell a stranger the tournament already started"""
        self.tournaments_service.require_tournament.return_value = _tournament(
            status=TournamentStatus.FINISHED
        )
        self.repo.get_by_player_and_tournament.return_value = None

        with self.assertRaises(NotFoundException):
            self.sut.cancel_own_registration(USER, tournament_id=TOURNAMENT_ID, tasks=self.tasks)

    def test_cancel_own_registration_after_the_registrations_closed_still_cancels(self):
        """Open, and open with the registrations already closed by the clock, give
        the seat back: closed is not started, and the front offers the button"""
        for closes_at in (datetime(2099, 10, 3, 23, 59), datetime(2000, 1, 1)):
            with self.subTest(closes_at=closes_at):
                self.repo.update_status.reset_mock()
                self.tournaments_service.require_tournament.return_value = _tournament(
                    registration_closes_at=closes_at
                )
                self.repo.get_by_player_and_tournament.return_value = _registration()

                self.sut.cancel_own_registration(
                    USER, tournament_id=TOURNAMENT_ID, tasks=self.tasks
                )

                self.assertEqual(
                    self.repo.update_status.call_args.kwargs["status"],
                    RegistrationStatus.CANCELLED,
                )

    def test_cancel_own_registration_of_somebody_who_never_signed_up(self):
        """A user without a player profile answers 404"""
        self.players_repo.get_by_user_id.return_value = None

        with self.assertRaises(NotFoundException):
            self.sut.cancel_own_registration(USER, tournament_id=TOURNAMENT_ID, tasks=self.tasks)

        self.repo.get_by_player_and_tournament.assert_not_called()

    def _accept(self):
        """Have the logged-in player accept the seat."""
        return self.sut.accept_seat(USER, tournament_id=TOURNAMENT_ID)

    def _offer_to_me(self, **overrides):
        """The logged-in player holds an offer, with minutes left unless said otherwise."""
        data = {
            "status": RegistrationStatus.HELD,
            "held_until": now() + timedelta(minutes=10),
        }
        data.update(overrides)
        self.repo.get_by_player_and_tournament.return_value = _registration(**data)

    def test_accept_seat_in_a_free_tournament_confirms(self):
        """Nothing to pay: the offer becomes a confirmed seat and the deadline is gone"""
        self.tournaments_service.require_tournament.return_value = _tournament(entry_fee=0)
        self._offer_to_me()

        result = self._accept()

        self.assertEqual(result.status, RegistrationStatus.CONFIRMED)
        update = self.repo.update_status.call_args.kwargs
        self.assertEqual(update["status"], RegistrationStatus.CONFIRMED)
        self.assertNotIn("held_until", update)
        self.repo.lock_for_payment.assert_called_once()
        self.repo.release.assert_called()
        self.notifications_service.notify.assert_called_once()
        self.assertEqual(
            self.notifications_service.notify.call_args.kwargs["notification_type"],
            NotificationType.REGISTRATION_CONFIRMED,
        )

    def test_accept_seat_in_a_free_tournament_with_a_decklist(self):
        """A free seat of a decklist tournament lands requiring the list"""
        self.tournaments_service.require_tournament.return_value = _tournament(
            entry_fee=0, requires_decklist=True
        )
        self._offer_to_me()

        result = self._accept()

        self.assertEqual(result.status, RegistrationStatus.REQUIRES_DECKLIST)
        self.notifications_service.notify.assert_not_called()

    def test_accept_seat_in_a_paid_tournament_is_paying(self):
        """Paid: accepting is the checkout, so the route says so and writes nothing"""
        self._offer_to_me()

        with self.assertRaises(ConflictException) as refusal:
            self._accept()

        self.assertEqual(
            refusal.exception.error_message, "Neste torneio, a vaga é confirmada com o pagamento."
        )
        self.repo.update_status.assert_not_called()

    def test_accept_seat_after_the_deadline_cancels_and_says_so(self):
        """The 30 minutes ran out: the registration is cancelled, the player left the queue"""
        self.tournaments_service.require_tournament.return_value = _tournament(entry_fee=0)
        self._offer_to_me(held_until=now() - timedelta(seconds=1))

        with self.assertRaises(ConflictException) as refusal:
            self._accept()

        self.assertEqual(
            refusal.exception.error_message,
            "O prazo para aceitar a vaga terminou e você saiu da fila.",
        )
        self.assertEqual(
            self.repo.update_status.call_args.kwargs["status"], RegistrationStatus.CANCELLED
        )

    def test_accept_seat_of_anything_but_an_offer_is_refused(self):
        """Only a held registration accepts"""
        self.tournaments_service.require_tournament.return_value = _tournament(entry_fee=0)

        for status in (
            RegistrationStatus.WAITLISTED,
            RegistrationStatus.CONFIRMED,
            RegistrationStatus.AWAITING_PAYMENT,
            RegistrationStatus.CANCELLED,
            RegistrationStatus.REQUIRES_DECKLIST,
        ):
            with self.subTest(status=status):
                self._offer_to_me(status=status)

                with self.assertRaises(ConflictException):
                    self._accept()

        self.repo.update_status.assert_not_called()

    def test_accept_seat_of_a_cancelled_registration_says_the_seat_is_gone(self):
        """Cancelled: the row cannot tell the deadline from a refusal, so the sentence does not
        either"""
        self.tournaments_service.require_tournament.return_value = _tournament(entry_fee=0)
        self._offer_to_me(status=RegistrationStatus.CANCELLED, held_until=None)

        with self.assertRaises(ConflictException) as refusal:
            self._accept()

        self.assertEqual(refusal.exception.error_message, GONE)
        self.repo.update_status.assert_not_called()

    def test_accept_seat_of_a_confirmed_registration_keeps_the_generic_sentence(self):
        """Any other status: there never was an offer to accept"""
        self.tournaments_service.require_tournament.return_value = _tournament(entry_fee=0)
        self._offer_to_me(status=RegistrationStatus.CONFIRMED, held_until=None)

        with self.assertRaises(ConflictException) as refusal:
            self._accept()

        self.assertEqual(
            refusal.exception.error_message, "Não há vaga oferecida para você neste torneio."
        )

    def test_accept_seat_after_the_deadline_still_says_the_deadline_ended(self):
        """A held offer past its time keeps its own sentence, and is cancelled"""
        self.tournaments_service.require_tournament.return_value = _tournament(entry_fee=0)
        self._offer_to_me(held_until=now() - timedelta(seconds=1))

        with self.assertRaises(ConflictException) as refusal:
            self._accept()

        self.assertEqual(
            refusal.exception.error_message,
            "O prazo para aceitar a vaga terminou e você saiu da fila.",
        )

    def test_a_seat_that_stopped_being_an_offer_under_the_lock_is_refused_untouched(self):
        """Read as held, but the lock finds it confirmed or cancelled (the job or another tab
        got there first): 409, nothing written, nothing offered, the locks released"""
        self.tournaments_service.require_tournament.return_value = _tournament(entry_fee=0)

        for action in (self._accept, self._decline):
            for status, sentence in (
                (RegistrationStatus.CONFIRMED, "Não há vaga oferecida para você neste torneio."),
                (RegistrationStatus.CANCELLED, GONE),
            ):
                with self.subTest(action=action.__name__, status=status):
                    self._offer_to_me()
                    self.repo.lock_for_payment.side_effect = None
                    self.repo.lock_for_payment.return_value = _registration(status=status)
                    self.repo.release.reset_mock()

                    with self.assertRaises(ConflictException) as refusal:
                        action()

                    self.assertEqual(refusal.exception.error_message, sentence)
                    self.repo.update_status.assert_not_called()
                    self.repo.lock_tournament.assert_not_called()
                    self.repo.offer_seats.assert_not_called()
                    self.repo.release.assert_called()

    def test_decline_seat_of_a_cancelled_registration_says_the_seat_is_gone(self):
        """Declining twice, or after the job cancelled it: the way back is in the sentence"""
        self._offer_to_me(status=RegistrationStatus.CANCELLED, held_until=None)

        with self.assertRaises(ConflictException) as refusal:
            self._decline()

        self.assertEqual(refusal.exception.error_message, GONE)
        self.repo.update_status.assert_not_called()

    def test_the_last_of_the_queue_letting_the_offer_run_out_leaves_nobody_behind(self):
        """Nobody after them: one expired, none offered, the player is told they lost the turn"""
        self._free_seats(1)
        self.repo.expire_offers.return_value = [
            _waiting(41, status=RegistrationStatus.CANCELLED)
        ]
        self.repo.offer_seats.return_value = []

        done = self.sut._offer_free_seats(
            tournament_id=TOURNAMENT_ID, tasks=None, ask_gateway=True
        )

        self.assertEqual((done.expired, done.offered), (1, 0))
        self.repo.commit.assert_called_once()
        self.notifications_service.notify.assert_called_once()
        self.assertEqual(
            self.notifications_service.notify.call_args.kwargs["notification_type"],
            NotificationType.WAITLIST_OFFER_EXPIRED,
        )
        self.resend_client.send_waitlist_expired_email.assert_called_once()
        self.resend_client.send_waitlist_offer_email.assert_not_called()

    def test_accept_seat_that_changed_under_the_lock_is_refused(self):
        """Declined or expired by the job between the read and the lock"""
        self.tournaments_service.require_tournament.return_value = _tournament(entry_fee=0)
        self._offer_to_me()
        self.repo.lock_for_payment.side_effect = None
        self.repo.lock_for_payment.return_value = _registration(
            status=RegistrationStatus.CANCELLED
        )

        with self.assertRaises(ConflictException):
            self._accept()

        self.repo.update_status.assert_not_called()
        self.repo.release.assert_called()

    def test_accept_seat_of_a_tournament_that_started_or_was_cancelled(self):
        """The refusal is the one of the payment, and the offer is cancelled"""
        for status in (TournamentStatus.IN_PROGRESS, TournamentStatus.CANCELLED):
            with self.subTest(status=status):
                self.repo.update_status.reset_mock()
                self.tournaments_service.require_tournament.return_value = _tournament(
                    entry_fee=0, status=status
                )
                self._offer_to_me()

                with self.assertRaises(ConflictException):
                    self._accept()

                self.assertEqual(
                    self.repo.update_status.call_args.kwargs["status"],
                    RegistrationStatus.CANCELLED,
                )

    def test_accept_seat_inside_the_decklist_deadline_is_refused(self):
        """No time left to send the list, so the seat is not for sale"""
        reference = now()
        self.tournaments_service.require_tournament.return_value = _tournament(
            entry_fee=0,
            requires_decklist=True,
            registration_closes_at=reference + timedelta(minutes=5),
            starts_at=reference + timedelta(minutes=9),
        )
        self._offer_to_me()

        with self.assertRaises(ConflictException) as refusal:
            self._accept()

        self.assertIn("decklist deadline", refusal.exception.error_message)
        self.assertEqual(
            self.repo.update_status.call_args.kwargs["status"], RegistrationStatus.CANCELLED
        )

    def test_accept_seat_without_a_registration(self):
        """A player who never signed up answers 404"""
        self.repo.get_by_player_and_tournament.return_value = None

        with self.assertRaises(NotFoundException):
            self._accept()

    def _decline(self):
        """Have the logged-in player refuse the seat."""
        self.sut.decline_seat(USER, tournament_id=TOURNAMENT_ID, tasks=self.tasks)

    def test_decline_seat_cancels_and_offers_the_seat_to_the_next_at_once(self):
        """Declining leaves the queue, tells the decliner nothing, and the next one gets the seat"""
        self._offer_to_me()
        self._free_seats(1)
        self._offered(42)

        self._decline()

        self.assertEqual(
            self.repo.update_status.call_args.kwargs["status"], RegistrationStatus.CANCELLED
        )
        self.repo.offer_seats.assert_called_once()
        # Only the next player is told: the one who declined gets no notice and no email.
        self.assertEqual(self.notifications_service.notify.call_count, 1)
        self.assertEqual(self.notifications_service.notify.call_args.kwargs["user_id"], 42)
        self.resend_client.send_waitlist_expired_email.assert_not_called()
        self.tasks.add_task.assert_called_once()

    def test_decline_seat_of_anything_but_an_offer_is_refused(self):
        """Only a held registration declines, and nothing is offered"""
        for status in (
            RegistrationStatus.WAITLISTED,
            RegistrationStatus.CONFIRMED,
            RegistrationStatus.AWAITING_PAYMENT,
            RegistrationStatus.CANCELLED,
        ):
            with self.subTest(status=status):
                self._offer_to_me(status=status)

                with self.assertRaises(ConflictException):
                    self._decline()

        self.repo.update_status.assert_not_called()
        self.repo.offer_seats.assert_not_called()

    def test_decline_seat_without_a_registration(self):
        """A player who never signed up answers 404"""
        self.repo.get_by_player_and_tournament.return_value = None

        with self.assertRaises(NotFoundException):
            self._decline()

    def test_advance_waitlists_walks_every_tournament_and_adds_up(self):
        """The job: offers and expiries of all the tournaments, and the lock let go"""
        self.repo.try_lock_waitlists.return_value = True
        self.repo.list_tournament_ids_with_waitlist.return_value = [30, 31]
        self._free_seats(1)
        self._offered(41)

        run = self.sut.advance_waitlists()

        self.assertEqual((run.tournaments, run.offered, run.expired, run.failed), (2, 2, 0, 0))
        self.assertEqual(
            [call.kwargs["tournament_id"] for call in self.repo.lock_tournament.call_args_list],
            [30, 31],
        )
        self.repo.unlock_waitlists.assert_called_once()

    def test_advance_waitlists_leaves_when_another_run_holds_the_lock(self):
        """One run at a time: the second does nothing and does not unlock the first"""
        self.repo.try_lock_waitlists.return_value = False

        self.assertIsNone(self.sut.advance_waitlists())

        self.repo.list_tournament_ids_with_waitlist.assert_not_called()
        self.repo.unlock_waitlists.assert_not_called()

    def test_advance_waitlists_goes_on_after_a_tournament_fails(self):
        """One broken tournament is counted and logged, and the next one still moves"""
        self.repo.try_lock_waitlists.return_value = True
        self.repo.list_tournament_ids_with_waitlist.return_value = [30, 31]
        self._free_seats(1)
        self._offered(41)
        self.repo.lock_tournament.side_effect = [RepositoryException("boom"), None]

        with self.assertLogs("application.services.registrations_service", "ERROR"):
            run = self.sut.advance_waitlists()

        self.assertEqual((run.offered, run.failed), (1, 1))
        self.repo.unlock_waitlists.assert_called_once()

    def test_advance_waitlists_lets_go_of_the_lock_when_the_listing_fails(self):
        """The advisory lock belongs to the connection: it must be given back on a failure"""
        self.repo.try_lock_waitlists.return_value = True
        self.repo.list_tournament_ids_with_waitlist.side_effect = RepositoryException("boom")

        with self.assertRaises(RepositoryException):
            self.sut.advance_waitlists()

        self.repo.unlock_waitlists.assert_called_once()

    def test_a_free_seat_with_a_queue_does_not_go_to_the_newcomer(self):
        """The seat is promised to the first of the queue, so the newcomer queues behind"""
        self.tournaments_service.require_tournament.return_value = _tournament(
            allows_waitlist=True
        )
        self.repo.count_occupied_seats.return_value = MAX_PLAYERS - 1
        self.repo.count_waitlisted.return_value = 1

        result = self.sut.register(USER, tournament_id=TOURNAMENT_ID, accept_waitlist_rules=True)

        self.assertEqual(result.status, RegistrationStatus.WAITLISTED)

    def _overdue_checkout(self, **overrides) -> Registration:
        """A paid seat whose deadline and grace passed with a checkout open, in the job's table."""
        data = {
            "id": 77,
            "status": RegistrationStatus.HELD,
            "held_until": now() - timedelta(minutes=6),
            "payment_reference": "ref-77",
        }
        data.update(overrides)
        registration = _registration(**data)
        self.repo.list_overdue_checkouts.return_value = [registration]

        return registration

    @staticmethod
    def _gateway_payment(status: str, created: datetime) -> dict:
        """A payment as the search of the gateway answers it, with the offset of Brasília."""
        return {
            "id": 555,
            "status": status,
            "external_reference": "ref-77",
            "date_created": created.replace(tzinfo=APP_TIMEZONE).isoformat(timespec="milliseconds"),
        }

    def test_a_payment_created_inside_the_deadline_and_in_review_holds_the_seat_against_the_job(
        self
    ):
        """19:19:50 for a deadline of 19:20:00, still in review at 19:23: the seat is not let
        go, not counted as free, and the next one in the queue is offered nothing"""
        registration = self._overdue_checkout()
        self.mercado_pago_client.search_payments.return_value = [
            self._gateway_payment("in_process", registration.held_until - timedelta(seconds=10))
        ]
        self.repo.count_overdue_among.return_value = 1
        self._free_seats(1)

        done = self.sut._offer_free_seats(
            tournament_id=TOURNAMENT_ID, tasks=None, ask_gateway=True
        )

        self.assertEqual((done.expired, done.offered), (0, 0))
        self.assertEqual(self.repo.expire_offers.call_args.kwargs["keep_ids"], [77])
        self.repo.count_overdue_among.assert_called_once()
        self.repo.offer_seats.assert_not_called()
        self.mercado_pago_client.search_payments.assert_called_once_with(
            external_reference="ref-77", access_token="STORE-token"
        )
        self.lost_email_not_sent()

    def lost_email_not_sent(self):
        """Nobody is told they lost the turn while a payment holds the seat."""
        self.notifications_service.notify.assert_not_called()
        self.resend_client.send_waitlist_expired_email.assert_not_called()

    def test_every_live_status_of_a_payment_holds_the_seat(self):
        """approved, pending, in_process and authorized keep it"""
        for status in ("approved", "pending", "in_process", "authorized"):
            with self.subTest(status=status):
                registration = self._overdue_checkout()
                self.mercado_pago_client.search_payments.return_value = [
                    self._gateway_payment(status, registration.held_until - timedelta(seconds=1))
                ]

                self.assertEqual(
                    self.sut._ids_kept_by_a_payment(TOURNAMENT_ID, ask_gateway=True),
                    [registration.id],
                )

    def test_a_payment_that_was_refused_lets_the_seat_go_and_the_next_one_is_offered(self):
        """rejected, cancelled, refunded: the offer runs out as before and the queue moves"""
        for status in ("rejected", "cancelled", "refunded", "charged_back"):
            with self.subTest(status=status):
                self.repo.offer_seats.reset_mock()
                registration = self._overdue_checkout()
                self.mercado_pago_client.search_payments.return_value = [
                    self._gateway_payment(status, registration.held_until - timedelta(seconds=10))
                ]
                self._free_seats(1)
                self._offered(41)

                self.sut._offer_free_seats(
            tournament_id=TOURNAMENT_ID, tasks=None, ask_gateway=True
        )

                self.assertEqual(self.repo.expire_offers.call_args.kwargs["keep_ids"], [])
                self.repo.count_overdue_among.assert_not_called()
                self.repo.offer_seats.assert_called_once()

    def test_a_payment_created_after_the_deadline_does_not_hold_the_seat(self):
        """The hour of the payment is what counts: one created after the deadline is late"""
        registration = self._overdue_checkout()
        self.mercado_pago_client.search_payments.return_value = [
            self._gateway_payment("approved", registration.held_until + timedelta(seconds=1))
        ]

        self.assertEqual(self.sut._ids_kept_by_a_payment(TOURNAMENT_ID, ask_gateway=True), [])

    def test_a_payment_created_exactly_at_the_deadline_holds_the_seat(self):
        """date_created <= held_until"""
        registration = self._overdue_checkout()
        self.mercado_pago_client.search_payments.return_value = [
            self._gateway_payment("pending", registration.held_until)
        ]

        self.assertEqual(self.sut._ids_kept_by_a_payment(TOURNAMENT_ID, ask_gateway=True), [77])

    def test_the_zone_of_the_gateway_is_read_before_comparing(self):
        """A payment stamped in UTC at 22:19:50 is 19:19:50 in Brasília"""
        registration = self._overdue_checkout(
            held_until=datetime(2026, 11, 3, 19, 20, 0)
        )
        self.mercado_pago_client.search_payments.return_value = [
            {
                "status": "in_process",
                "date_created": "2026-11-03T22:19:50.000+00:00",
            }
        ]

        self.assertEqual(
            self.sut._ids_kept_by_a_payment(TOURNAMENT_ID, ask_gateway=True), [registration.id]
        )

    def test_a_failure_of_the_gateway_does_not_let_the_seat_go(self):
        """Network or 5xx: not expired now, the next pass asks again"""
        self._overdue_checkout()
        self.mercado_pago_client.search_payments.side_effect = requests.ConnectionError("down")
        self._free_seats(1)
        self._offered(41)

        with self.assertLogs("application.services.registrations_service", "WARNING") as logs:
            kept = self.sut._ids_kept_by_a_payment(TOURNAMENT_ID, ask_gateway=True)

        self.assertEqual(kept, [77])
        self.assertIn("seat is kept", logs.output[0])

    def test_a_gateway_silent_for_a_day_is_logged_as_an_error_and_still_keeps_the_seat(self):
        """24 hours without an answer: the log says so; the seat is still not let go"""
        self._overdue_checkout(held_until=now() - timedelta(hours=25))
        self.mercado_pago_client.search_payments.side_effect = requests.ConnectionError("down")

        with self.assertLogs("application.services.registrations_service", "ERROR"):
            kept = self.sut._ids_kept_by_a_payment(TOURNAMENT_ID, ask_gateway=True)

        self.assertEqual(kept, [77])

    def test_an_error_while_getting_the_token_also_keeps_the_seat(self):
        """The store token refresh failing is not an answer either"""
        self._overdue_checkout()
        self.payment_accounts_service.require_access_token.side_effect = ExternalServiceException(
            "down"
        )

        self.assertEqual(self.sut._ids_kept_by_a_payment(TOURNAMENT_ID, ask_gateway=True), [77])

    def test_the_gateway_is_not_asked_without_a_checkout_or_in_a_free_tournament(self):
        """No payment reference, or nothing to pay: nothing to look for"""
        self._overdue_checkout(payment_reference=None)
        self.assertEqual(self.sut._ids_kept_by_a_payment(TOURNAMENT_ID, ask_gateway=True), [])

        self._overdue_checkout()
        self.tournaments_service.require_tournament.return_value = _tournament(entry_fee=0)
        self.assertEqual(self.sut._ids_kept_by_a_payment(TOURNAMENT_ID, ask_gateway=True), [])

        self.mercado_pago_client.search_payments.assert_not_called()

    def test_the_gateway_is_never_asked_inside_the_transaction(self):
        """The question is made before the lock of the tournament, not while holding it"""
        order = []
        self.repo.lock_tournament.side_effect = lambda **_: order.append("lock")
        self.mercado_pago_client.search_payments.side_effect = (
            lambda **_: order.append("gateway") or []
        )
        self._overdue_checkout()

        self.sut._offer_free_seats(
            tournament_id=TOURNAMENT_ID, tasks=None, ask_gateway=True
        )

        self.assertEqual(order, ["gateway", "lock"])

    def test_an_approval_that_arrives_after_the_deadline_confirms_a_payment_created_inside_it(self):
        """19:19:50 with the deadline at 19:20:00, approved at 19:23: confirmed, not refunded"""
        held_until = now() - timedelta(minutes=3)
        registration = _registration(
            status=RegistrationStatus.HELD,
            held_until=held_until,
            payment_reference="ref-1",
        )
        paid = self._deliver(
            registration,
            date_created=self._gateway_payment("approved", held_until - timedelta(seconds=10))[
                "date_created"
            ],
        )

        self.assertEqual(paid.status, RegistrationStatus.CONFIRMED)
        self.repo.mark_paid.assert_called_once()
        self.payment_accounts_service.refund.assert_not_called()

    def test_an_approval_of_a_payment_created_after_the_deadline_is_refunded(self):
        """Created late: the refund of the rule that already existed"""
        held_until = now() - timedelta(minutes=3)
        registration = _registration(
            status=RegistrationStatus.HELD,
            held_until=held_until,
            payment_reference="ref-1",
        )
        paid = self._deliver(
            registration,
            date_created=self._gateway_payment("approved", held_until + timedelta(seconds=30))[
                "date_created"
            ],
        )

        self.assertIsNone(paid)
        self.repo.mark_paid.assert_not_called()
        self.payment_accounts_service.refund.assert_called_once()

    # -- payment at the last second: the grace of the job and the revival ----------------

    def test_the_job_leaves_a_checkout_alone_for_five_minutes_without_asking_the_gateway(self):
        """4:59 and exactly 5:00 after the deadline: kept, the gateway is not asked; 5:01 is
        past the grace: the gateway is asked, and with no payment found the seat goes"""
        moment = now()

        for late, asked in (
            (timedelta(minutes=4, seconds=59), False),
            (timedelta(minutes=5), False),
            (timedelta(minutes=5, seconds=1), True),
        ):
            with self.subTest(late=late):
                self.mercado_pago_client.search_payments.reset_mock()
                self._overdue_checkout(held_until=moment - late)

                with patch("application.services.registrations_service.now", return_value=moment):
                    kept = self.sut._ids_kept_by_a_payment(TOURNAMENT_ID, ask_gateway=True)

                self.assertEqual(kept, [] if asked else [77])
                self.assertEqual(self.mercado_pago_client.search_payments.called, asked)

    def _cancelled_by_the_job(self, **overrides) -> Registration:
        """What the job leaves: cancelled for the deadline, which it keeps, with the reference."""
        data = {
            "status": RegistrationStatus.CANCELLED,
            "held_until": now() - timedelta(minutes=6),
            "payment_reference": "ref-1",
        }
        data.update(overrides)

        return _registration(**data)

    def _created(self, moment: datetime) -> str:
        """The date of a payment as the gateway spells it."""
        return self._gateway_payment("approved", moment)["date_created"]

    def test_a_payment_made_inside_the_deadline_revives_what_the_job_cancelled(self):
        """Created 5 s before the deadline, indexed too late for the job: confirmed, no refund,
        and the seat is counted against the others under the lock"""
        row = self._cancelled_by_the_job()

        paid = self._deliver(row, date_created=self._created(row.held_until - timedelta(seconds=5)))

        self.assertEqual(paid.status, RegistrationStatus.CONFIRMED)
        self.repo.count_seats_taken_by_others.assert_called_once()
        self.repo.mark_paid.assert_called_once()
        self.payment_accounts_service.refund.assert_not_called()
        self.repo.update_status.assert_not_called()

    def test_a_payment_made_exactly_at_the_deadline_revives_it(self):
        """date_created <= held_until"""
        row = self._cancelled_by_the_job()

        paid = self._deliver(row, date_created=self._created(row.held_until))

        self.assertEqual(paid.status, RegistrationStatus.CONFIRMED)
        self.payment_accounts_service.refund.assert_not_called()

    def test_a_revival_without_a_seat_left_keeps_the_refund_and_logs_an_error(self):
        """The offer went on to the next one, who accepted: the money goes back"""
        row = self._cancelled_by_the_job()
        self.repo.count_seats_taken_by_others.return_value = MAX_PLAYERS

        with self.assertLogs("application.services.registrations_service", "ERROR"):
            paid = self._deliver(
                row, date_created=self._created(row.held_until - timedelta(seconds=5))
            )

        self.assertIsNone(paid)
        self.repo.mark_paid.assert_not_called()
        self.payment_accounts_service.refund.assert_called_once()

    def test_a_payment_made_after_the_deadline_is_refunded_even_if_the_job_cancelled_it(self):
        """One second late is late"""
        row = self._cancelled_by_the_job()

        paid = self._deliver(row, date_created=self._created(row.held_until + timedelta(seconds=1)))

        self.assertIsNone(paid)
        self.repo.mark_paid.assert_not_called()
        self.payment_accounts_service.refund.assert_called_once()

    def test_a_payment_without_a_date_does_not_revive(self):
        """Nothing says it was made inside the deadline"""
        paid = self._deliver(self._cancelled_by_the_job())

        self.assertIsNone(paid)
        self.payment_accounts_service.refund.assert_called_once()

    def test_a_cancelled_tournament_does_not_revive_a_registration(self):
        """The refusal of the tournament comes before any revival"""
        self.tournaments_service.require_tournament.return_value = _tournament(
            status=TournamentStatus.CANCELLED
        )
        row = self._cancelled_by_the_job()

        paid = self._deliver(row, date_created=self._created(row.held_until - timedelta(seconds=5)))

        self.assertIsNone(paid)
        self.repo.mark_paid.assert_not_called()
        self.payment_accounts_service.refund.assert_called_once()

    def test_declining_or_cancelling_leaves_a_registration_a_late_payment_cannot_revive(self):
        """The row decline and DELETE write has no deadline, so a payment made before the old
        deadline is refunded; the job is the only one that keeps it"""
        self._offer_to_me(held_until=now() + timedelta(minutes=10))
        deadline = self.repo.get_by_player_and_tournament.return_value.held_until
        self.sut.decline_seat(USER, tournament_id=TOURNAMENT_ID, tasks=self.tasks)
        declined = self.repo.update_status.call_args.kwargs

        self._offer_to_me(held_until=now() + timedelta(minutes=10))
        self.sut.cancel_own_registration(USER, tournament_id=TOURNAMENT_ID, tasks=self.tasks)
        deleted = self.repo.update_status.call_args.kwargs

        for left in (declined, deleted):
            with self.subTest(status=left["status"]):
                self.assertEqual(left["status"], RegistrationStatus.CANCELLED)
                row = _registration(
                    status=RegistrationStatus.CANCELLED,
                    held_until=left.get("held_until"),
                    payment_reference="ref-1",
                )
                self.payment_accounts_service.refund.reset_mock()

                paid = self._deliver(
                    row, date_created=self._created(deadline - timedelta(seconds=5))
                )

                self.assertIsNone(paid)
                self.payment_accounts_service.refund.assert_called_once()

    # -- Emenda 7: state of the payment, button blocked, refund notices ----------------------

    def _awaiting(self, **overrides) -> Registration:
        """A direct sign-up with its checkout open, within the deadline."""
        data = {
            "status": RegistrationStatus.AWAITING_PAYMENT,
            "held_until": now() + timedelta(minutes=15),
            "payment_reference": "ref-1",
        }
        data.update(overrides)

        return _registration(**data)

    def test_every_state_the_webhook_reports_is_stored_with_the_id_and_the_hour(self):
        """pending, in_process, approved, rejected, cancelled, refunded, charged_back, expired"""
        created = now().replace(microsecond=0) - timedelta(minutes=2)
        expires = created + timedelta(minutes=30)

        for state in (
            "pending",
            "in_process",
            "approved",
            "rejected",
            "cancelled",
            "refunded",
            "charged_back",
            "expired",
        ):
            with self.subTest(state=state):
                self.repo.set_payment_state.reset_mock()

                self._deliver(
                    self._awaiting(),
                    status=state,
                    date_created=self._created(created),
                    date_of_expiration=self._created(expires),
                )

                self.repo.set_payment_state.assert_called_once_with(
                    registration_id=50,
                    status=state,
                    payment_id=PAYMENT_ID,
                    created_at=created,
                    expires_at=expires,
                )

    def test_a_state_that_is_not_approved_confirms_and_refunds_nothing(self):
        """Only recorded: the seat stays as it is"""
        for state in ("pending", "in_process", "rejected", "expired"):
            with self.subTest(state=state):
                self.assertIsNone(self._deliver(self._awaiting(), status=state))

        self.repo.mark_paid.assert_not_called()
        self.payment_accounts_service.refund.assert_not_called()
        self.repo.lock_for_payment.assert_not_called()

    def test_a_payment_of_another_store_stores_nothing(self):
        """The company in the query string is not covered by the signature"""
        registration = self._awaiting()
        self.repo.get_by_payment_reference.return_value = registration
        self.mercado_pago_client.get_payment.return_value = _payment(status="pending")

        self.assertIsNone(self.sut.confirm_payment(company_id=999, payment_id=PAYMENT_ID))

        self.repo.set_payment_state.assert_not_called()

    def test_a_failure_to_store_the_state_does_not_stop_the_confirmation(self):
        """Logged, and the approved payment still pays the seat"""
        self.repo.set_payment_state.side_effect = RepositoryException("db down")

        with self.assertLogs("application.services.registrations_service", "ERROR"):
            paid = self._deliver(self._awaiting())

        self.assertEqual(paid.status, RegistrationStatus.CONFIRMED)

    def _checkout_calls(self) -> int:
        """How many times the checkout reached for the gateway or the token."""
        return (
            self.payment_accounts_service.require_access_token.call_count
            + self.mercado_pago_client.create_registration_preference.call_count
            + self.mercado_pago_client.search_payments.call_count
        )

    def test_a_second_pay_with_a_pix_waiting_is_refused_with_the_hour_and_no_call(self):
        """409 payment_in_progress, the Pix message with the expiry, nothing asked of the gateway"""
        expires = now().replace(hour=14, minute=5, second=0, microsecond=0) + timedelta(days=1)
        self.repo.get_by_player_and_tournament.return_value = self._awaiting(
            last_payment_status="pending",
            last_payment_id="999",
            last_payment_expires_at=expires,
        )

        with self.assertRaises(ConflictException) as raised:
            self._checkout()

        self.assertEqual(
            raised.exception.error_message,
            "Você já gerou um PIX para esta inscrição. Pague pelo código que recebeu; "
            "ele vale até 14:05.",
        )
        self.assertEqual(raised.exception.reason, "payment_in_progress")
        self.assertEqual(self._checkout_calls(), 0)
        self.repo.lock_for_payment.assert_not_called()
        self.repo.set_payment_reference.assert_not_called()

    def test_a_pix_waiting_with_no_expiry_is_refused_without_an_hour(self):
        """The webhook did not say when the Pix ends: the message has no time to give"""
        self.repo.get_by_player_and_tournament.return_value = self._awaiting(
            last_payment_status="pending", last_payment_id="999"
        )

        with self.assertRaises(ConflictException) as raised:
            self._checkout()

        self.assertEqual(
            raised.exception.error_message,
            "Você já gerou um PIX para esta inscrição. Pague pelo código que recebeu.",
        )
        self.assertEqual(raised.exception.reason, "payment_in_progress")

    def test_a_pay_with_a_card_in_analysis_is_refused_with_its_own_message(self):
        """in_process: nothing to pay again, wait for the confirmation"""
        self.repo.get_by_player_and_tournament.return_value = self._awaiting(
            last_payment_status="in_process", last_payment_id="999"
        )

        with self.assertRaises(ConflictException) as raised:
            self._checkout()

        self.assertEqual(
            raised.exception.error_message,
            "Seu pagamento está em análise no Mercado Pago. Aguarde a confirmação; "
            "não é preciso pagar de novo.",
        )
        self.assertEqual(raised.exception.reason, "payment_in_progress")
        self.assertEqual(self._checkout_calls(), 0)

    def test_the_pay_button_works_again_after_a_refusal_an_expiry_or_a_cancellation(self):
        """rejected, cancelled, expired, or a Pix whose hour passed: a new checkout opens"""
        past = now() - timedelta(minutes=1)

        for state, expires in (
            ("rejected", None),
            ("cancelled", None),
            ("expired", None),
            ("pending", past),
        ):
            with self.subTest(state=state, expires=expires):
                self.mercado_pago_client.create_registration_preference.reset_mock()
                self.repo.get_by_player_and_tournament.return_value = self._awaiting(
                    last_payment_status=state,
                    last_payment_id="999",
                    last_payment_expires_at=expires,
                )

                url = self._checkout()

                self.assertEqual(url, "https://mercadopago.test/checkout")
                self.mercado_pago_client.create_registration_preference.assert_called_once()

    def test_a_webhook_that_refuses_the_payment_turns_the_pay_button_back_on(self):
        """The state the webhook stores is the one the next click reads"""
        registration = self._awaiting()
        for state, blocked in (("pending", True), ("rejected", False)):
            with self.subTest(state=state):
                stored = registration.model_copy(update={"last_payment_status": state})

                self.assertEqual(stored.payment_in_progress(), blocked)

    def _refunded(self, registration: Registration, **payment):
        """Deliver a payment that has to go back, and answer the bell and the email sent."""
        self.notifications_service.reset_mock()
        self.resend_client.reset_mock()
        self.payment_accounts_service.refund.return_value = True

        self._deliver(registration, **payment)

        bell = self.notifications_service.notify.call_args
        mail = self.resend_client.send_payment_refunded_email.call_args

        return bell, mail

    def test_a_refund_for_each_reason_tells_the_player_why_by_the_literal_text(self):
        """Late, full, duplicate, cancelled by the organizer, seat gone to the next, and the
        amount that did not match: the bell and the email carry the sentence and the timing"""
        when = "No PIX, o valor volta em instantes. No cartão, aparece conforme a sua fatura."
        held_until = now() - timedelta(minutes=3)
        late = self._created(held_until + timedelta(seconds=30))
        cases = {}

        cases["late_payment"] = (
            self._awaiting(held_until=held_until),
            {"date_created": late},
            "O pagamento foi feito depois do prazo da inscrição.",
        )
        cases["tournament_cancelled"] = (
            self._awaiting(),
            {},
            "O organizador cancelou o torneio.",
        )
        cases["duplicate_payment"] = (
            _registration(status=RegistrationStatus.CONFIRMED, payment_id="999"),
            {},
            "Este pagamento era repetido: a sua inscrição já estava paga.",
        )
        cases["tournament_full"] = (
            self._awaiting(),
            {},
            "O torneio lotou antes de o pagamento ser confirmado.",
        )
        cases["seat_taken"] = (
            _registration(
                status=RegistrationStatus.CANCELLED,
                held_until=held_until,
                payment_reference="ref-1",
            ),
            {"date_created": self._created(held_until - timedelta(seconds=5))},
            "A vaga já tinha passado para o próximo da fila quando o pagamento chegou.",
        )
        cases["wrong_amount"] = (
            self._awaiting(),
            {"transaction_amount": 1.0},
            "O valor pago não era o valor da inscrição.",
        )

        for reason, (registration, payment, text) in cases.items():
            with self.subTest(reason=reason):
                self.tournaments_service.require_tournament.return_value = _tournament(
                    status=TournamentStatus.CANCELLED
                    if reason == "tournament_cancelled"
                    else TournamentStatus.OPEN
                )
                self.repo.count_seats_taken_by_others.return_value = (
                    MAX_PLAYERS if reason in ("tournament_full", "seat_taken") else 0
                )
                self.repo.set_refund.reset_mock()

                bell, mail = self._refunded(registration, **payment)

                self.assertEqual(
                    bell.kwargs["body"],
                    f"Seu pagamento em Cup do Bairro foi devolvido. {text} {when}",
                )
                self.assertEqual(bell.kwargs["title"], "Seu pagamento foi devolvido")
                self.assertEqual(
                    bell.kwargs["link"],
                    "/minhas-inscricoes"
                    if reason == "tournament_cancelled"
                    else f"/campeonatos/{TOURNAMENT_ID}",
                )
                self.assertEqual(mail.kwargs["link_path"], bell.kwargs["link"])
                self.assertEqual(mail.kwargs["reason_text"], text)
                self.assertEqual(mail.kwargs["when_text"], when)
                self.assertEqual(self.repo.set_refund.call_args.kwargs["refund_reason"], reason)

    def test_a_payment_after_the_deadline_of_what_the_job_cancelled_is_late_not_closed(self):
        """The job kept the deadline: the reason is the late payment; a cancellation by the
        player (no deadline kept) is a registration that was closed"""
        held_until = now() - timedelta(minutes=6)
        late = self._created(held_until + timedelta(seconds=1))

        by_the_job = _registration(
            status=RegistrationStatus.CANCELLED, held_until=held_until, payment_reference="ref-1"
        )
        by_the_player = _registration(
            status=RegistrationStatus.CANCELLED, payment_reference="ref-1"
        )

        for registration, reason in (
            (by_the_job, "late_payment"),
            (by_the_player, "registration_closed"),
        ):
            with self.subTest(reason=reason):
                self.repo.set_refund.reset_mock()

                self._deliver(registration, date_created=late)

                self.assertEqual(self.repo.set_refund.call_args.kwargs["refund_reason"], reason)

    def _reason_of_the_refund(self, registration: Registration, tournament: Tournament, **payment):
        """The reason stored when this payment is delivered for this registration."""
        self.tournaments_service.require_tournament.return_value = tournament
        self.repo.set_refund.reset_mock()

        self._deliver(registration, **payment)

        return self.repo.set_refund.call_args.kwargs["refund_reason"]

    def test_a_late_payment_of_a_cancelled_tournament_is_told_as_that(self):
        """The job had cancelled the seat for its deadline, and then the organizer cancelled
        the tournament: the money goes back because of the tournament, not of the deadline"""
        held_until = now() - timedelta(minutes=6)
        by_the_job = _registration(
            status=RegistrationStatus.CANCELLED, held_until=held_until, payment_reference="ref-1"
        )

        reason = self._reason_of_the_refund(
            by_the_job,
            _tournament(status=TournamentStatus.CANCELLED),
            date_created=self._created(held_until - timedelta(seconds=5)),
        )

        self.assertEqual(reason, "tournament_cancelled")

    def test_a_payment_after_the_tournament_started_is_late_and_not_a_cancellation(self):
        """Started or finished, or past the deadline of the decklist: late, whatever the status
        the registration was left in, and the tournament is not said to be cancelled"""
        held_until = now() - timedelta(minutes=6)
        for status in (TournamentStatus.IN_PROGRESS, TournamentStatus.FINISHED):
            for registration in (
                _registration(
                    status=RegistrationStatus.CANCELLED,
                    held_until=held_until,
                    payment_reference="ref-1",
                ),
                self._awaiting(),
            ):
                with self.subTest(tournament=status, registration=registration.status):
                    reason = self._reason_of_the_refund(registration, _tournament(status=status))

                    self.assertEqual(reason, "late_payment")

    def test_a_second_payment_of_a_paid_seat_is_a_duplicate_in_every_paid_status(self):
        """Confirmed, checked in, and waiting for the decklist"""
        for status in (
            RegistrationStatus.CONFIRMED,
            RegistrationStatus.CHECKED_IN,
            RegistrationStatus.REQUIRES_DECKLIST,
        ):
            with self.subTest(status=status):
                reason = self._reason_of_the_refund(
                    _registration(status=status, payment_id="999"), _tournament()
                )

                self.assertEqual(reason, "duplicate_payment")

    def test_a_payment_the_registration_was_not_open_for_is_told_as_that(self):
        """No deadline kept: the player or the organizer ended it, which is not 'late'. The
        default of the reason is the closed registration for a refusal that names none"""
        refusal = ConflictException("closed")

        with patch.object(self.sut, "_pay", side_effect=refusal):
            self.repo.get_by_payment_reference.return_value = _registration(
                status=RegistrationStatus.AWAITING_PAYMENT, payment_reference="ref-1"
            )
            self.mercado_pago_client.get_payment.return_value = _payment(
                date_created=self._created(now())
            )

            self.sut.confirm_payment(company_id=10, payment_id=PAYMENT_ID)

        self.assertEqual(
            self.repo.set_refund.call_args.kwargs["refund_reason"], "registration_closed"
        )

    def test_a_payment_that_is_not_approved_and_matches_nothing_is_not_refunded(self):
        """A pending payment of a stale checkout has no money to give back yet"""
        self.repo.get_by_payment_reference.return_value = None
        self.mercado_pago_client.get_payment.return_value = _payment(status="pending")

        self.assertIsNone(self.sut.confirm_payment(company_id=10, payment_id=PAYMENT_ID))

        self.payment_accounts_service.refund.assert_not_called()

    def test_a_refund_that_changed_nothing_is_not_told_again(self):
        """The second delivery of the same notification finds the row already refunded"""
        self.payment_accounts_service.refund.return_value = True
        held_until = now() - timedelta(minutes=3)
        registration = self._awaiting(held_until=held_until)
        late = {"date_created": self._created(held_until + timedelta(seconds=30))}

        for changed, told in ((True, 1), (False, 0)):
            with self.subTest(changed=changed):
                self.repo.set_refund.return_value = changed
                self.notifications_service.reset_mock()
                self.resend_client.reset_mock()

                self._deliver(registration, **late)

                self.assertEqual(self.notifications_service.notify.call_count, told)
                self.assertEqual(self.resend_client.send_payment_refunded_email.call_count, told)

    def test_a_refund_that_changed_nothing_is_told_once_when_the_row_keeps_another_payment(self):
        """A duplicate, a wrong amount and a stale payment after a cancellation find a row that
        keeps the other payment: it never changes, and the player is still told"""
        self.repo.set_refund.return_value = False
        cases = {
            "duplicate_payment": (
                _registration(status=RegistrationStatus.CONFIRMED, payment_id="999"),
                {},
            ),
            "wrong_amount": (
                _registration(status=RegistrationStatus.CONFIRMED, payment_id="999"),
                {"transaction_amount": 1.0},
            ),
            "registration_closed": (
                _registration(
                    status=RegistrationStatus.CANCELLED,
                    payment_id="999",
                    payment_reference="ref-1",
                ),
                {},
            ),
        }

        for reason, (registration, payment) in cases.items():
            with self.subTest(reason=reason):
                self.repo.set_refund.reset_mock()

                self._refunded(registration, **payment)

                self.assertEqual(self.repo.set_refund.call_args.kwargs["refund_reason"], reason)
                self.assertEqual(self.notifications_service.notify.call_count, 1)
                self.assertEqual(self.resend_client.send_payment_refunded_email.call_count, 1)

    def test_a_refund_that_changed_nothing_is_not_told_when_the_row_keeps_this_payment(self):
        """The row already holds this very payment as refunded, or holds none: nobody is told"""
        self.payment_accounts_service.refund.return_value = True
        self.repo.set_refund.return_value = False
        tournament = _tournament()

        for stored in (PAYMENT_ID, None):
            with self.subTest(stored=stored):
                self.notifications_service.reset_mock()
                self.resend_client.reset_mock()

                self.sut._refund_payment(
                    company_id=10,
                    payment_id=PAYMENT_ID,
                    registration=_registration(payment_id=stored),
                    tournament=tournament,
                    reason=RefundReason.DUPLICATE_PAYMENT,
                )

                self.notifications_service.notify.assert_not_called()
                self.resend_client.send_payment_refunded_email.assert_not_called()

    def test_a_refund_that_failed_is_not_told_as_returned(self):
        """The gateway refused: the registration is marked for a person, the player hears nothing"""
        self.payment_accounts_service.refund.return_value = False
        held_until = now() - timedelta(minutes=3)
        self.notifications_service.reset_mock()

        self._deliver(
            self._awaiting(held_until=held_until),
            date_created=self._created(held_until + timedelta(seconds=30)),
        )

        self.assertEqual(
            self.repo.set_refund.call_args.kwargs["refund_status"], RefundStatus.FAILED
        )
        self.notifications_service.notify.assert_not_called()
        self.resend_client.send_payment_refunded_email.assert_not_called()

    def test_a_payment_that_matches_no_registration_tells_nobody(self):
        """There is no player to write to"""
        self.repo.get_by_payment_reference.return_value = None
        self.mercado_pago_client.get_payment.return_value = _payment()
        self.notifications_service.reset_mock()

        self.assertIsNone(self.sut.confirm_payment(company_id=10, payment_id=PAYMENT_ID))

        self.payment_accounts_service.refund.assert_called_once()
        self.notifications_service.notify.assert_not_called()

    def test_an_approved_payment_without_a_date_keeps_the_old_rule(self):
        """No date_created to read: the deadline at the moment of the approval decides"""
        registration = _registration(
            status=RegistrationStatus.AWAITING_PAYMENT,
            held_until=now() - timedelta(minutes=3),
            payment_reference="ref-1",
        )
        self.assertIsNone(self._deliver(registration))
        self.payment_accounts_service.refund.assert_called_once()

    def test_a_late_approval_confirms_an_awaiting_payment_too(self):
        """The same rule for the registration that signed up directly"""
        held_until = now() - timedelta(minutes=3)
        registration = _registration(
            status=RegistrationStatus.AWAITING_PAYMENT,
            held_until=held_until,
            payment_reference="ref-1",
        )
        paid = self._deliver(
            registration,
            date_created=self._gateway_payment("approved", held_until - timedelta(seconds=1))[
                "date_created"
            ],
        )

        self.assertEqual(paid.status, RegistrationStatus.CONFIRMED)

    def test_opening_a_checkout_past_the_deadline_with_a_payment_in_review_cancels_nothing(self):
        """The player clicks again: told the payment is being confirmed, the seat stays"""
        held_until = now() - timedelta(minutes=3)
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.HELD, held_until=held_until, payment_reference="ref-1"
        )
        self.mercado_pago_client.search_payments.return_value = [
            self._gateway_payment("in_process", held_until - timedelta(seconds=5))
        ]

        with self.assertRaises(ConflictException) as refusal:
            self._checkout()

        self.assertIn("sendo confirmado", refusal.exception.error_message)
        self.repo.update_status.assert_not_called()
        self.mercado_pago_client.create_registration_preference.assert_not_called()

    def test_signing_up_again_over_a_payment_still_in_review_is_refused(self):
        """An expired awaiting_payment with a live payment is not revived: the payment would
        be left pointing at nothing"""
        held_until = now() - timedelta(minutes=3)
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.AWAITING_PAYMENT,
            held_until=held_until,
            payment_reference="ref-1",
        )
        self.mercado_pago_client.search_payments.return_value = [
            self._gateway_payment("pending", held_until - timedelta(seconds=5))
        ]

        with self.assertRaises(ConflictException):
            self.sut.register(USER, tournament_id=TOURNAMENT_ID)

        self.repo.reactivate.assert_not_called()

    # -- the rules of the waitlist ------------------------------------------

    def _full_with_a_waitlist(self):
        """A full tournament that keeps a queue."""
        self.tournaments_service.require_tournament.return_value = _tournament(
            allows_waitlist=True
        )
        self.repo.count_occupied_seats.return_value = MAX_PLAYERS

    def test_the_queue_without_the_rules_accepted_is_refused_and_writes_nothing(self):
        """409 with the sentence of the contract, nothing stored"""
        self._full_with_a_waitlist()

        with self.assertRaises(ConflictException) as refusal:
            self.sut.register(USER, tournament_id=TOURNAMENT_ID)

        self.assertEqual(
            refusal.exception.error_message,
            "Para entrar na fila de espera, leia e aceite as regras da fila.",
        )
        self.assertEqual(refusal.exception.reason, WAITLIST_RULES_REQUIRED_REASON)

        self.repo.create.assert_not_called()
        self.repo.reactivate.assert_not_called()

    def test_the_queue_with_the_rules_accepted_stores_the_moment(self):
        """The row carries waitlist_rules_accepted_at, the moment of the sign-up"""
        self._full_with_a_waitlist()

        result = self.sut.register(USER, tournament_id=TOURNAMENT_ID, accept_waitlist_rules=True)

        self.assertEqual(result.status, RegistrationStatus.WAITLISTED)
        self.assertEqual(result.waitlist_rules_accepted_at, result.registered_at)

    def test_reviving_a_cancelled_row_into_the_queue_also_needs_and_stores_the_acceptance(self):
        """Coming back after declining: the rules are accepted again"""
        self._full_with_a_waitlist()
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.CANCELLED
        )

        with self.assertRaises(ConflictException):
            self.sut.register(USER, tournament_id=TOURNAMENT_ID)
        self.repo.reactivate.assert_not_called()

        self.sut.register(USER, tournament_id=TOURNAMENT_ID, accept_waitlist_rules=True)

        revived = self.repo.reactivate.call_args.kwargs
        self.assertEqual(revived["waitlist_rules_accepted_at"], revived["registered_at"])

    def test_a_direct_seat_needs_no_acceptance_and_stores_none(self):
        """Whoever takes a seat directly never saw the rules of the queue"""
        for accepted in (False, True):
            with self.subTest(accepted=accepted):
                result = self.sut.register(
                    USER, tournament_id=TOURNAMENT_ID, accept_waitlist_rules=accepted
                )

                self.assertEqual(result.status, RegistrationStatus.AWAITING_PAYMENT)
                self.assertIsNone(result.waitlist_rules_accepted_at)

    # -- no offers at night --------------------------------------------------

    def _at(self, moment: datetime):
        """Run the service as if it were this moment, with the real rules of the night."""
        self.quiet_patch.stop()
        self.deadline_patch.stop()
        patcher = patch("application.services.registrations_service.now", return_value=moment)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_seat_that_opens_at_night_is_not_offered(self):
        """23:00: nothing offered, nobody told, though a seat is free"""
        self._at(datetime(2026, 11, 3, 23, 0))
        self._free_seats(1)

        done = self.sut._offer_free_seats(
            tournament_id=TOURNAMENT_ID, tasks=None, ask_gateway=True
        )

        self.assertEqual(done.offered, 0)
        self.repo.offer_seats.assert_not_called()
        self.repo.commit.assert_called_once()
        self.notifications_service.notify.assert_not_called()

    def test_the_first_pass_of_the_morning_offers_it_with_the_full_30_minutes(self):
        """08:00: offered, and the deadline is 08:30"""
        self._at(datetime(2026, 11, 4, 8, 0))
        self._free_seats(1)
        self._offered(41)

        self.sut._offer_free_seats(
            tournament_id=TOURNAMENT_ID, tasks=None, ask_gateway=True
        )

        self.assertEqual(
            self.repo.offer_seats.call_args.kwargs["held_until"], datetime(2026, 11, 4, 8, 30)
        )

    def test_the_last_second_of_the_night_still_offers_nothing(self):
        """07:59:59 is still the night"""
        self._free_seats(1)
        self._at(datetime(2026, 11, 4, 7, 59, 59))
        self.sut._offer_free_seats(
            tournament_id=TOURNAMENT_ID, tasks=None, ask_gateway=True
        )
        self.repo.offer_seats.assert_not_called()

    def test_an_offer_made_at_21_50_runs_out_at_08_20_and_the_player_is_told_so(self):
        """The deadline is paused through the night, and the bell and the email say the real one"""
        self._at(datetime(2026, 11, 3, 21, 50))
        self._free_seats(1)
        self.repo.offer_seats.side_effect = lambda **kwargs: [
            _waiting(
                41,
                status=RegistrationStatus.HELD,
                held_until=kwargs["held_until"],
            )
        ]

        self.sut._offer_free_seats(
            tournament_id=TOURNAMENT_ID, tasks=None, ask_gateway=True
        )

        self.assertEqual(
            self.repo.offer_seats.call_args.kwargs["held_until"], datetime(2026, 11, 4, 8, 20)
        )
        self.assertIn(
            "até 08:20 de 04/11", self.notifications_service.notify.call_args.kwargs["body"]
        )
        self.assertEqual(
            self.resend_client.send_waitlist_offer_email.call_args.kwargs["held_until"],
            datetime(2026, 11, 4, 8, 20),
        )

    def test_offers_that_ran_out_still_expire_through_the_night_pass(self):
        """The deadline of an offer is never inside the night (it was pushed to the morning),
        so the expiry is the same query at any hour"""
        self._at(datetime(2026, 11, 4, 8, 11))
        self.repo.expire_offers.return_value = [
            _waiting(41, status=RegistrationStatus.CANCELLED)
        ]
        self._free_seats(1)
        self._offered(42)

        done = self.sut._offer_free_seats(
            tournament_id=TOURNAMENT_ID, tasks=None, ask_gateway=True
        )

        self.assertEqual((done.expired, done.offered), (1, 1))

    def _deliver(self, registration: Registration, **payment):
        """Deliver an approved payment with these fields, once, for this registration."""
        self.repo.get_by_player_and_tournament.return_value = registration
        self.repo.get_by_payment_reference.return_value = registration
        self.mercado_pago_client.get_payment.return_value = _payment(**payment)

        return self.sut.confirm_payment(company_id=10, payment_id=PAYMENT_ID)

    def _pay_by_webhook(self, registration: Registration):
        """Deliver an approved payment of the store for this registration.

        The registration is what the reference finds and, unless a test says
        otherwise, what the lock reads again.
        """
        self.repo.get_by_player_and_tournament.return_value = registration
        self.repo.get_by_payment_reference.return_value = registration
        self.mercado_pago_client.get_payment.return_value = _payment()

        return self.sut.confirm_payment(company_id=10, payment_id=PAYMENT_ID)

    def test_confirm_inside_the_hold(self):
        """Paying a hold in time clears the deadline and notifies the player"""
        result = self._pay_by_webhook(
            _registration(status=RegistrationStatus.HELD, held_until=now() + timedelta(minutes=5))
        )

        self.assertEqual(result.status, RegistrationStatus.CONFIRMED)
        self.assertIsNone(result.held_until)
        self.repo.mark_paid.assert_called_once_with(
            registration_id=50, status=RegistrationStatus.CONFIRMED, payment_id=PAYMENT_ID
        )
        self.assertEqual(
            self.notifications_service.notify.call_args.kwargs["notification_type"],
            NotificationType.REGISTRATION_CONFIRMED,
        )
        self.payment_accounts_service.refund.assert_not_called()

    def test_confirm_a_hold_of_a_tournament_that_demands_a_decklist(self):
        """A seat from the queue owes the list after paying, like any other"""
        self.tournaments_service.require_tournament.return_value = _tournament(
            requires_decklist=True
        )

        result = self._pay_by_webhook(
            _registration(status=RegistrationStatus.HELD, held_until=now() + timedelta(minutes=5))
        )

        self.assertEqual(result.status, RegistrationStatus.REQUIRES_DECKLIST)
        self.notifications_service.notify.assert_not_called()

    def test_pay_inside_the_deadline(self):
        """Paying in time confirms the seat when no decklist is asked"""
        result = self._pay_by_webhook(
            _registration(
                status=RegistrationStatus.AWAITING_PAYMENT,
                held_until=now() + timedelta(minutes=5),
            )
        )

        self.assertEqual(result.status, RegistrationStatus.CONFIRMED)
        self.assertEqual(result.payment_id, PAYMENT_ID)
        self.mercado_pago_client.get_payment.assert_called_once_with(
            payment_id=PAYMENT_ID, access_token="STORE-token"
        )
        self.payment_accounts_service.require_access_token.assert_called_once_with(
            company_id=10
        )
        self.repo.get_by_payment_reference.assert_called_once_with(payment_reference="ref-1")

    def test_pay_inside_the_deadline_of_a_tournament_that_demands_a_decklist(self):
        """Paying in time is not confirmed yet: the decklist is still owed"""
        self.tournaments_service.require_tournament.return_value = _tournament(
            requires_decklist=True
        )

        result = self._pay_by_webhook(
            _registration(
                status=RegistrationStatus.AWAITING_PAYMENT,
                held_until=now() + timedelta(minutes=5),
            )
        )

        self.assertEqual(result.status, RegistrationStatus.REQUIRES_DECKLIST)
        self.assertIsNone(result.held_until)
        self.assertEqual(
            self.repo.mark_paid.call_args.kwargs["status"], RegistrationStatus.REQUIRES_DECKLIST
        )
        self.notifications_service.notify.assert_not_called()

    def test_pay_locks_before_reading_the_tournament(self):
        """The status of the tournament is read again once its row is locked,
        so the start cannot run in between the read and the write"""
        order = MagicMock()
        order.attach_mock(self.repo.lock_for_payment, "lock")
        order.attach_mock(self.tournaments_service.require_tournament, "read_tournament")
        order.attach_mock(self.repo.mark_paid, "write")
        order.attach_mock(self.repo.release, "release")

        self._pay_by_webhook(
            _registration(
                status=RegistrationStatus.AWAITING_PAYMENT,
                held_until=now() + timedelta(minutes=5),
            )
        )

        self.assertEqual(
            [call[0] for call in order.mock_calls],
            ["read_tournament", "lock", "read_tournament", "write", "release"],
        )
        self.assertEqual(
            self.repo.lock_for_payment.call_args.kwargs,
            {"registration_id": 50, "tournament_id": TOURNAMENT_ID},
        )

    def test_confirm_survives_a_failing_notice(self):
        """The confirmation stands even when the bell is down"""
        self.notifications_service.notify.side_effect = Exception("bell is down")

        result = self._pay_by_webhook(
            _registration(status=RegistrationStatus.HELD, held_until=now() + timedelta(minutes=5))
        )

        self.assertEqual(result.status, RegistrationStatus.CONFIRMED)

    def test_webhook_twice_applies_the_payment_once(self):
        """A resent notification finds the payment under the lock and changes nothing"""
        result = self._pay_by_webhook(
            _registration(status=RegistrationStatus.CONFIRMED, payment_id=PAYMENT_ID)
        )

        self.assertEqual(result.payment_id, PAYMENT_ID)
        self.repo.mark_paid.assert_not_called()
        self.repo.update_status.assert_not_called()
        self.payment_accounts_service.refund.assert_not_called()
        self.repo.set_refund.assert_not_called()
        self.repo.release.assert_called_once()

    def test_webhook_twice_racing_finds_the_payment_under_the_lock(self):
        """Two deliveries at once: the second reads the paid row under the lock"""
        self.repo.lock_for_payment.side_effect = None
        self.repo.lock_for_payment.return_value = _registration(
            status=RegistrationStatus.CONFIRMED, payment_id=PAYMENT_ID
        )

        self._pay_by_webhook(
            _registration(
                status=RegistrationStatus.AWAITING_PAYMENT,
                held_until=now() + timedelta(minutes=5),
            )
        )

        self.repo.mark_paid.assert_not_called()
        self.payment_accounts_service.refund.assert_not_called()

    def test_webhook_payment_after_the_hold_expired_is_refunded(self):
        """A payment the seat cannot take any more is refunded at once"""
        result = self._pay_by_webhook(
            _registration(
                status=RegistrationStatus.AWAITING_PAYMENT,
                held_until=now() - timedelta(seconds=1),
            )
        )

        self.assertIsNone(result)
        self.repo.update_status.assert_called_once_with(
            registration_id=50, status=RegistrationStatus.CANCELLED
        )
        self.payment_accounts_service.refund.assert_called_once_with(
            company_id=10, payment_id=PAYMENT_ID, idempotency_key=f"refund-{PAYMENT_ID}"
        )
        self.repo.set_refund.assert_called_once_with(
            registration_id=50,
            payment_id=PAYMENT_ID,
            refund_status=RefundStatus.REFUNDED,
            refund_reason="late_payment",
        )
        self.repo.mark_paid.assert_not_called()
        self.repo.release.assert_called_once()

    def test_webhook_payment_of_a_cancelled_or_started_tournament_is_refunded(self):
        """A tournament that will not happen, or already did, sends the money back"""
        for tournament_status in (
            TournamentStatus.CANCELLED,
            TournamentStatus.IN_PROGRESS,
            TournamentStatus.FINISHED,
        ):
            with self.subTest(tournament=tournament_status):
                self.payment_accounts_service.refund.reset_mock()
                self.repo.set_refund.reset_mock()
                self.tournaments_service.require_tournament.return_value = _tournament(
                    status=tournament_status
                )

                self._pay_by_webhook(
                    _registration(
                        status=RegistrationStatus.AWAITING_PAYMENT,
                        held_until=now() + timedelta(minutes=5),
                    )
                )

                self.payment_accounts_service.refund.assert_called_once()
                self.assertEqual(
                    self.repo.set_refund.call_args.kwargs["refund_status"],
                    RefundStatus.REFUNDED,
                )

        self.repo.mark_paid.assert_not_called()

    def test_webhook_refund_that_fails_is_marked_failed(self):
        """A refund the gateway refuses marks the registration for a person to resolve"""
        self.payment_accounts_service.refund.return_value = False

        self._pay_by_webhook(
            _registration(status=RegistrationStatus.HELD, held_until=now() - timedelta(seconds=1))
        )

        self.repo.set_refund.assert_called_once_with(
            registration_id=50,
            payment_id=PAYMENT_ID,
            refund_status=RefundStatus.FAILED,
            refund_reason="late_payment",
        )

    def test_webhook_second_payment_of_a_paid_seat_is_refunded(self):
        """Paying a seat already paid with another payment refunds the new one"""
        self._pay_by_webhook(
            _registration(status=RegistrationStatus.CONFIRMED, payment_id="999")
        )

        self.payment_accounts_service.refund.assert_called_once_with(
            company_id=10, payment_id=PAYMENT_ID, idempotency_key=f"refund-{PAYMENT_ID}"
        )
        self.repo.mark_paid.assert_not_called()

    def test_webhook_payment_not_approved_changes_nothing(self):
        """A pending or rejected payment is only acknowledged"""
        self.mercado_pago_client.get_payment.return_value = _payment(status="pending")

        self.assertIsNone(self.sut.confirm_payment(company_id=10, payment_id=PAYMENT_ID))

        self.repo.lock_for_payment.assert_not_called()
        self.repo.mark_paid.assert_not_called()
        self.payment_accounts_service.refund.assert_not_called()
        self.repo.set_refund.assert_not_called()

    def test_webhook_unknown_payment_changes_nothing(self):
        """A payment the gateway does not know answers 200 with no effect"""
        response = MagicMock()
        response.status_code = 404
        self.mercado_pago_client.get_payment.side_effect = requests.HTTPError(
            "404", response=response
        )

        self.assertIsNone(self.sut.confirm_payment(company_id=10, payment_id=PAYMENT_ID))

        self.repo.get_by_payment_reference.assert_not_called()

    def test_webhook_gateway_unavailable(self):
        """Any other gateway error is a 503, so the notification is resent"""
        for error in (
            requests.HTTPError("500", response=MagicMock(status_code=500)),
            requests.ConnectionError("down"),
        ):
            with self.subTest(error=error):
                self.mercado_pago_client.get_payment.side_effect = error

                with self.assertRaises(ExternalServiceException):
                    self.sut.confirm_payment(company_id=10, payment_id=PAYMENT_ID)

        self.repo.get_by_payment_reference.assert_not_called()

    def test_webhook_payment_matching_no_registration_is_refunded(self):
        """A payment of a reference no registration holds any more (it was revived with a
        new one) pays no seat, so it goes back with the store token"""
        self.mercado_pago_client.get_payment.return_value = _payment(
            external_reference="stale-ref"
        )
        self.repo.get_by_payment_reference.return_value = None

        self.assertIsNone(self.sut.confirm_payment(company_id=10, payment_id=PAYMENT_ID))

        self.payment_accounts_service.refund.assert_called_once_with(
            company_id=10, payment_id=PAYMENT_ID, idempotency_key=f"refund-{PAYMENT_ID}"
        )
        self.repo.lock_for_payment.assert_not_called()
        self.repo.set_refund.assert_not_called()

    def test_webhook_payment_of_the_wrong_amount_is_refunded(self):
        """A payment that is not the total due seats nobody and goes back"""
        for amount in (42.79, 42.81, 40.0, None):
            with self.subTest(amount=amount):
                self.payment_accounts_service.refund.reset_mock()
                self.repo.set_refund.reset_mock()
                registration = _registration(
                    status=RegistrationStatus.AWAITING_PAYMENT,
                    held_until=now() + timedelta(minutes=5),
                )
                self.repo.get_by_payment_reference.return_value = registration
                self.mercado_pago_client.get_payment.return_value = _payment(
                    transaction_amount=amount
                )

                result = self.sut.confirm_payment(company_id=10, payment_id=PAYMENT_ID)

                self.assertIsNone(result)
                self.payment_accounts_service.refund.assert_called_once_with(
                    company_id=10, payment_id=PAYMENT_ID,
                    idempotency_key=f"refund-{PAYMENT_ID}",
                )
                self.repo.set_refund.assert_called_once_with(
                    registration_id=50, payment_id=PAYMENT_ID,
                    refund_status=RefundStatus.REFUNDED,
                    refund_reason="wrong_amount",
                )

        self.repo.lock_for_payment.assert_not_called()
        self.repo.mark_paid.assert_not_called()

    def test_webhook_payment_of_the_exact_amount_seats_the_player(self):
        """Entry fee plus 7% to the cent: R$ 10,00 is paid with R$ 10,70"""
        self.tournaments_service.require_tournament.return_value = _tournament(entry_fee=1000)
        registration = _registration(
            status=RegistrationStatus.AWAITING_PAYMENT, held_until=now() + timedelta(minutes=5)
        )
        self.repo.get_by_player_and_tournament.return_value = registration
        self.repo.get_by_payment_reference.return_value = registration
        self.mercado_pago_client.get_payment.return_value = _payment(transaction_amount=10.7)

        result = self.sut.confirm_payment(company_id=10, payment_id=PAYMENT_ID)

        self.assertEqual(result.status, RegistrationStatus.CONFIRMED)
        self.payment_accounts_service.refund.assert_not_called()

    def test_webhook_payment_whose_float_falls_short_of_the_cent_seats_the_player(self):
        """R$ 19,99 is 1998.9999... cents as a float: rounded, not truncated, it pays"""
        self.tournaments_service.require_tournament.return_value = _tournament(entry_fee=1868)
        registration = _registration(
            status=RegistrationStatus.AWAITING_PAYMENT, held_until=now() + timedelta(minutes=5)
        )
        self.repo.get_by_player_and_tournament.return_value = registration
        self.repo.get_by_payment_reference.return_value = registration
        self.mercado_pago_client.get_payment.return_value = _payment(transaction_amount=19.99)

        result = self.sut.confirm_payment(company_id=10, payment_id=PAYMENT_ID)

        self.assertEqual(result.status, RegistrationStatus.CONFIRMED)
        self.repo.mark_paid.assert_called_once_with(
            registration_id=50, status=RegistrationStatus.CONFIRMED, payment_id=PAYMENT_ID
        )
        self.payment_accounts_service.refund.assert_not_called()
        self.repo.set_refund.assert_not_called()

    def test_webhook_payment_of_another_store_changes_nothing(self):
        """The company in the query has to host the tournament of the registration"""
        self.tournaments_service.require_tournament.return_value = _tournament(
            company=_tournament().company.model_copy(update={"id": 99})
        )

        result = self._pay_by_webhook(
            _registration(
                status=RegistrationStatus.AWAITING_PAYMENT,
                held_until=now() + timedelta(minutes=5),
            )
        )

        self.assertIsNone(result)
        self.repo.lock_for_payment.assert_not_called()
        self.payment_accounts_service.refund.assert_not_called()

    def test_webhook_store_without_an_account(self):
        """Resending cannot bring the account back: logged and answered as handled"""
        self.payment_accounts_service.require_access_token.side_effect = ConflictException(
            "This store has no Mercado Pago account connected.",
            reason="payment_account_missing",
        )

        self.assertIsNone(self.sut.confirm_payment(company_id=10, payment_id=PAYMENT_ID))

        self.mercado_pago_client.get_payment.assert_not_called()
        self.payment_accounts_service.refund.assert_not_called()

    def test_webhook_store_token_renewal_gateway_down(self):
        """A gateway outage while renewing the token is still a 503"""
        self.payment_accounts_service.require_access_token.side_effect = (
            ExternalServiceException("The payment gateway is unavailable. Try again later.")
        )

        with self.assertRaises(ExternalServiceException):
            self.sut.confirm_payment(company_id=10, payment_id=PAYMENT_ID)

    def _checkout(self):
        """Open the checkout of the logged-in player."""
        return self.sut.create_checkout(USER, tournament_id=TOURNAMENT_ID)

    def test_checkout_creates_the_split_preference(self):
        """The player pays entry fee plus service fee; the fee is the platform's"""
        held_until = now() + timedelta(minutes=40)
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.AWAITING_PAYMENT, held_until=held_until
        )
        self.repo.set_payment_reference.side_effect = (
            lambda registration_id, payment_reference: _registration(
                id=registration_id,
                status=RegistrationStatus.AWAITING_PAYMENT,
                held_until=held_until,
                payment_reference=payment_reference,
            )
        )

        with patch(
            "application.services.registrations_service.ApiConfig"
        ) as config:
            config.mercado_pago_notification_url.return_value = "https://api.test/webhooks/mp"
            config.app_link.return_value = "https://app.test"
            url = self._checkout()

        self.assertEqual(url, "https://mercadopago.test/checkout")
        reference = self.repo.set_payment_reference.call_args.kwargs["payment_reference"]
        self.assertEqual(len(reference), 36)
        self.mercado_pago_client.create_registration_preference.assert_called_once_with(
            access_token="STORE-token",
            title="Inscrição - Cup do Bairro",
            unit_price=42.8,
            marketplace_fee=2.8,
            external_reference=reference,
            back_url="https://app.test/campeonatos/30/pagamento",
            notification_url="https://api.test/webhooks/mp?company_id=10",
            expires_at=held_until.replace(tzinfo=APP_TIMEZONE),
        )
        self.repo.release.assert_called_once()
        self.repo.update_status.assert_not_called()

    def test_the_pix_lives_at_least_30_minutes_and_never_less_than_the_seat(self):
        """The preference expires at the later of the deadline and 30 minutes from now: a seat
        held for 20 or 5 minutes still gets a Pix of 30, a deadline further than that is kept
        (45 minutes, and 10 hours for an offer of the night)"""
        moment = now()

        for label, held_for, lives_for in (
            ("20 minutes", timedelta(minutes=20), timedelta(minutes=30)),
            ("5 minutes", timedelta(minutes=5), timedelta(minutes=30)),
            ("45 minutes", timedelta(minutes=45), timedelta(minutes=45)),
            ("10 hours", timedelta(hours=10), timedelta(hours=10)),
        ):
            with self.subTest(held_until=label):
                held_until = moment + held_for
                self.repo.get_by_player_and_tournament.return_value = _registration(
                    status=RegistrationStatus.HELD, held_until=held_until
                )
                self.repo.set_payment_reference.side_effect = (
                    lambda registration_id, payment_reference, kept=held_until: _registration(
                        id=registration_id,
                        status=RegistrationStatus.HELD,
                        held_until=kept,
                        payment_reference=payment_reference,
                    )
                )
                self.mercado_pago_client.create_registration_preference.reset_mock()

                with patch(
                    "application.services.registrations_service.now", return_value=moment
                ), patch("application.services.registrations_service.ApiConfig") as config:
                    config.mercado_pago_notification_url.return_value = None
                    config.app_link.return_value = "https://app.test"
                    self._checkout()

                sent = self.mercado_pago_client.create_registration_preference.call_args.kwargs
                self.assertEqual(
                    sent["expires_at"], (moment + lives_for).replace(tzinfo=APP_TIMEZONE)
                )

    def test_checkout_of_a_free_tournament_answers_409(self):
        """A free tournament has nothing to pay: no account, no gateway, no write"""
        self.tournaments_service.require_tournament.return_value = _tournament(entry_fee=0)
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.HELD, held_until=now() + timedelta(minutes=5)
        )

        with self.assertRaises(ConflictException) as refusal:
            self._checkout()

        self.assertEqual(refusal.exception.error_message, "This tournament takes no payment.")
        self.payment_accounts_service.require_access_token.assert_not_called()
        self.mercado_pago_client.create_registration_preference.assert_not_called()
        self.repo.set_payment_reference.assert_not_called()

    def test_checkout_without_a_notification_url(self):
        """Without the variable the gateway uses the url on its panel"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.HELD, held_until=now() + timedelta(minutes=5)
        )

        with patch(
            "application.services.registrations_service.ApiConfig"
        ) as config:
            config.mercado_pago_notification_url.return_value = None
            config.app_link.return_value = "https://app.test"
            self._checkout()

        self.assertIsNone(
            self.mercado_pago_client.create_registration_preference.call_args.kwargs[
                "notification_url"
            ]
        )

    def test_checkout_store_without_an_account(self):
        """A store with no account answers 409 before anything is written"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.HELD, held_until=now() + timedelta(minutes=5)
        )
        self.payment_accounts_service.require_access_token.side_effect = ConflictException(
            "This store has no Mercado Pago account connected.",
            reason="payment_account_missing",
        )

        with self.assertRaises(ConflictException) as refusal:
            self._checkout()

        self.assertEqual(refusal.exception.reason, "payment_account_missing")
        self.repo.lock_for_payment.assert_not_called()
        self.mercado_pago_client.create_registration_preference.assert_not_called()

    def test_checkout_gateway_unavailable(self):
        """A gateway outage is a 503"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.HELD, held_until=now() + timedelta(minutes=5)
        )
        self.mercado_pago_client.create_registration_preference.side_effect = (
            requests.ConnectionError("down")
        )

        with self.assertRaises(ExternalServiceException):
            self._checkout()

        self.payment_accounts_service.disconnect_on_refusal.assert_called_once()

    def test_checkout_refused_by_the_store_token_answers_the_account_refusal(self):
        """A 401 or 403 of the preference is the lost connection: the player gets its 409"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.HELD, held_until=now() + timedelta(minutes=5)
        )
        error = requests.HTTPError("401")
        self.mercado_pago_client.create_registration_preference.side_effect = error
        refusal = ConflictException("unavailable", reason="payment_account_disconnected")
        self.payment_accounts_service.disconnect_on_refusal.return_value = refusal

        with self.assertRaises(ConflictException) as raised:
            self._checkout()

        self.assertIs(raised.exception, refusal)
        self.payment_accounts_service.disconnect_on_refusal.assert_called_once_with(
            company_id=10, error=error, access_token="STORE-token"
        )

    def test_confirm_after_the_hold_expired(self):
        """An expired offer answers 409 and the player leaves the queue"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.HELD, held_until=now() - timedelta(seconds=1)
        )

        with self.assertRaises(ConflictException) as refusal:
            self._checkout()

        self.assertEqual(
            refusal.exception.error_message,
            "O prazo para aceitar a vaga terminou e você saiu da fila.",
        )
        self.assertEqual(
            self.repo.update_status.call_args.kwargs["status"], RegistrationStatus.CANCELLED
        )
        self.mercado_pago_client.create_registration_preference.assert_not_called()

    def test_pay_after_the_deadline(self):
        """A late checkout answers 409 and cancels the registration"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.AWAITING_PAYMENT,
            held_until=now() - timedelta(seconds=1),
        )

        with self.assertRaises(ConflictException) as refusal:
            self._checkout()

        self.assertIn("payment deadline", str(refusal.exception.error_message))
        self.repo.update_status.assert_called_once_with(
            registration_id=50, status=RegistrationStatus.CANCELLED
        )
        self.repo.set_payment_reference.assert_not_called()

    def test_pay_after_the_tournament_started(self):
        """The refund already ran, so a late checkout is refused and cancelled"""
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
                        self._checkout()

                    self.assertIn("already started", str(refusal.exception.error_message))
                    self.repo.update_status.assert_called_once_with(
                        registration_id=50, status=RegistrationStatus.CANCELLED
                    )

        self.mercado_pago_client.create_registration_preference.assert_not_called()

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
                    self._checkout()

                self.assertIn("was cancelled", str(refusal.exception.error_message))
                self.repo.update_status.assert_called_once_with(
                    registration_id=50, status=RegistrationStatus.CANCELLED
                )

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
                    self._checkout()

                self.assertIn("decklist deadline", str(refusal.exception.error_message))
                self.repo.update_status.assert_called_once_with(
                    registration_id=50, status=RegistrationStatus.CANCELLED
                )

    def test_pay_when_the_tournament_started_under_the_lock(self):
        """The start won the race: the tournament read after the lock is under
        way, so the checkout is refused, whatever the first read said"""
        self.tournaments_service.require_tournament.side_effect = [
            _tournament(),
            _tournament(status=TournamentStatus.IN_PROGRESS, requires_decklist=True),
        ]
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.AWAITING_PAYMENT,
            held_until=now() + timedelta(minutes=5),
        )

        with self.assertRaises(ConflictException) as refusal:
            self._checkout()

        self.assertIn("already started", str(refusal.exception.error_message))
        self.repo.update_status.assert_called_once_with(
            registration_id=50, status=RegistrationStatus.CANCELLED
        )
        self.repo.release.assert_called_once()

    def test_pay_after_the_start_cancelled_the_registration(self):
        """The start cancels whoever had not paid; paying then names the start"""
        self.tournaments_service.require_tournament.return_value = _tournament(
            status=TournamentStatus.IN_PROGRESS
        )
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.CANCELLED
        )

        with self.assertRaises(ConflictException) as refusal:
            self._checkout()

        self.assertIn("already started", str(refusal.exception.error_message))
        self.repo.update_status.assert_not_called()
        self.repo.release.assert_called_once()

    def test_pay_reads_the_registration_again_under_the_lock(self):
        """Somebody paid in between: the lock finds the seat paid"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.AWAITING_PAYMENT,
            held_until=now() + timedelta(minutes=5),
        )
        self.repo.lock_for_payment.side_effect = None
        self.repo.lock_for_payment.return_value = _registration(
            status=RegistrationStatus.CONFIRMED
        )

        with self.assertRaises(ConflictException):
            self._checkout()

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
                    self._checkout()

        self.repo.update_status.assert_not_called()

    def test_confirm_without_a_hold(self):
        """Only a held seat can be paid"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.WAITLISTED
        )

        with self.assertRaises(ConflictException):
            self._checkout()

        self.repo.update_status.assert_not_called()

    def test_checkout_without_a_registration(self):
        """A player who never signed up has nothing to pay"""
        self.repo.get_by_player_and_tournament.return_value = None

        with self.assertRaises(NotFoundException):
            self._checkout()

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
        self.repo.lock_tournament.assert_not_called()

    def test_update_registration_check_in_of_a_waitlisted_player(self):
        """Only a confirmed player can be waved in"""
        self.repo.get_by_id.return_value = _registration(
            status=RegistrationStatus.WAITLISTED
        )

        with self.assertRaises(ConflictException):
            self._update(RegistrationStatus.CHECKED_IN)

        self.repo.update_status.assert_not_called()

    def test_update_registration_removes_a_player_and_offers_the_seat_to_the_first(self):
        """Removing a player frees the seat, which goes to the first of the queue only"""
        self.repo.get_by_id.return_value = _registration()
        self._free_seats(1)
        self._offered(41)

        result = self._update(RegistrationStatus.CANCELLED)

        self.assertEqual(result.status, RegistrationStatus.CANCELLED)
        self.assertEqual(self.repo.offer_seats.call_args.kwargs["seats"], 1)
        self.notifications_service.notify.assert_called_once()
        self.tasks.add_task.assert_called_once()

    def test_update_registration_removing_somebody_twice(self):
        """A seat already given back answers 409"""
        self.repo.get_by_id.return_value = _registration(status=RegistrationStatus.CANCELLED)

        with self.assertRaises(ConflictException):
            self._update(RegistrationStatus.CANCELLED)

    def test_update_registration_cannot_remove_once_the_tournament_started_ended_or_was_cancelled(
        self,
    ):
        """Under way, finished or cancelled answers 409 and touches nothing: the
        seat was played, and removing it would take it out of the standings"""
        for status in (
            TournamentStatus.IN_PROGRESS,
            TournamentStatus.FINISHED,
            TournamentStatus.CANCELLED,
        ):
            with self.subTest(status=status):
                self.repo.update_status.reset_mock()
                self.tournaments_service.get_my_tournament.return_value = _tournament(
                    status=status
                )
                self.repo.get_by_id.return_value = _registration()

                with patch.object(self.sut, "_offer_quietly") as offer:
                    with self.assertRaises(ConflictException) as ctx:
                        self._update(RegistrationStatus.CANCELLED)

                self.assertIn("a player can no longer be removed", str(ctx.exception))
                self.repo.update_status.assert_not_called()
                offer.assert_not_called()

    def test_update_registration_removes_while_registrations_closed_and_nobody_started(self):
        """Open, and open with the registrations already closed by the clock, still
        remove: the guard reads the column, as the guard of the player does"""
        for closes_at in (datetime(2099, 10, 3, 23, 59), datetime(2000, 1, 1)):
            with self.subTest(closes_at=closes_at):
                self.repo.update_status.reset_mock()
                self.tournaments_service.get_my_tournament.return_value = _tournament(
                    registration_closes_at=closes_at
                )
                self.repo.get_by_id.return_value = _registration()

                self._update(RegistrationStatus.CANCELLED)

                self.assertEqual(
                    self.repo.update_status.call_args.kwargs["status"],
                    RegistrationStatus.CANCELLED,
                )

    def test_update_registration_check_in_keeps_working_under_way(self):
        """Only the removal is refused: the organizer still waves a player in"""
        self.tournaments_service.get_my_tournament.return_value = _tournament(
            status=TournamentStatus.IN_PROGRESS
        )
        self.repo.get_by_id.return_value = _registration()

        result = self._update(RegistrationStatus.CHECKED_IN)

        self.assertEqual(result.status, RegistrationStatus.CHECKED_IN)

    def test_update_registration_of_another_tournament_in_a_finished_one_is_not_found(self):
        """A registration outside this tournament answers 404 before the 409"""
        self.tournaments_service.get_my_tournament.return_value = _tournament(
            status=TournamentStatus.FINISHED
        )
        self.repo.get_by_id.return_value = _registration(tournament_id=999)

        with self.assertRaises(NotFoundException):
            self._update(RegistrationStatus.CANCELLED)

        self.repo.update_status.assert_not_called()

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

    # -- the checkout that ran out of time keeps its seat for the job --------

    def test_a_newcomer_queues_when_the_last_seat_is_held_by_an_overdue_checkout(self):
        """Max 2, one confirmed and one past its deadline with a checkout open: the
        newcomer is not given the seat that a late payment may still take. Without the
        rules accepted it gets the 409 of the queue, with them it waits; the gateway is
        never asked on a request"""
        self.tournaments_service.require_tournament.return_value = _tournament(
            max_players=2, allows_waitlist=True
        )
        self.repo.count_occupied_seats.return_value = 1
        self.repo.count_overdue_checkouts.return_value = 1

        with self.assertRaises(ConflictException) as refusal:
            self.sut.register(USER, tournament_id=TOURNAMENT_ID)

        self.assertEqual(
            refusal.exception.error_message,
            "Para entrar na fila de espera, leia e aceite as regras da fila.",
        )
        self.assertEqual(refusal.exception.reason, "waitlist_rules_required")
        self.repo.create.assert_not_called()

        queued = self.sut.register(USER, tournament_id=TOURNAMENT_ID, accept_waitlist_rules=True)

        self.assertEqual(queued.status, RegistrationStatus.WAITLISTED)
        self.repo.count_overdue_checkouts.assert_called_with(
            tournament_id=TOURNAMENT_ID, now=queued.registered_at
        )
        self.mercado_pago_client.search_payments.assert_not_called()
        self.payment_accounts_service.require_access_token.assert_not_called()

    def test_a_seat_with_no_overdue_checkout_is_still_taken_directly(self):
        """The count of the overdue checkouts is the only difference: at zero the
        newcomer takes the free seat as before"""
        self.tournaments_service.require_tournament.return_value = _tournament(
            max_players=2, allows_waitlist=True
        )
        self.repo.count_occupied_seats.return_value = 1
        self.repo.count_overdue_checkouts.return_value = 0

        result = self.sut.register(USER, tournament_id=TOURNAMENT_ID)

        self.assertEqual(result.status, RegistrationStatus.AWAITING_PAYMENT)

    def test_signing_up_again_over_an_overdue_checkout_never_asks_the_gateway(self):
        """Own awaiting_payment past its deadline with a checkout open stays registered
        until the job decides"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.AWAITING_PAYMENT,
            held_until=now() - timedelta(minutes=3),
            payment_reference="ref-1",
        )

        with self.assertRaises(ConflictException):
            self.sut.register(USER, tournament_id=TOURNAMENT_ID)

        self.mercado_pago_client.search_payments.assert_not_called()
        self.repo.reactivate.assert_not_called()

    def test_giving_a_seat_back_never_asks_the_gateway_about_the_overdue_checkouts(self):
        """Cancelling, declining and removing keep the seats of the overdue checkouts, with
        the gateway untouched: only the job asks"""
        for name in ("cancel", "decline", "remove"):
            with self.subTest(path=name):
                self.repo.expire_offers.reset_mock()
                self.repo.offer_seats.reset_mock()
                self._overdue_checkout()
                self.repo.count_overdue_among.return_value = 1
                self._free_seats(1)
                self._offered(41)

                if name == "cancel":
                    self._cancel()
                elif name == "decline":
                    self._offer_to_me()
                    self._decline()
                else:
                    self.repo.get_by_id.return_value = _registration()
                    self._update(RegistrationStatus.CANCELLED)

                self.assertEqual(self.repo.expire_offers.call_args.kwargs["keep_ids"], [77])
                self.assertEqual(self.repo.count_overdue_among.call_args.kwargs["ids"], [77])
                # 32 seats, 31 taken, one more held by the overdue checkout: none free.
                self.repo.offer_seats.assert_not_called()

        self.mercado_pago_client.search_payments.assert_not_called()
        self.payment_accounts_service.require_access_token.assert_not_called()

    def test_a_payment_never_confirms_beyond_the_seats_of_the_tournament(self):
        """If the tournament is already full of the others, the payment goes back and the
        log says so as an error"""
        self.repo.count_seats_taken_by_others.return_value = MAX_PLAYERS

        with self.assertLogs("application.services.registrations_service", "ERROR") as logs:
            result = self._pay_by_webhook(
                _registration(
                    status=RegistrationStatus.HELD, held_until=now() + timedelta(minutes=5)
                )
            )

        self.assertIsNone(result)
        self.repo.mark_paid.assert_not_called()
        self.payment_accounts_service.refund.assert_called_once()
        self.assertIn("would exceed", logs.output[0])

    def test_a_payment_that_fits_confirms_and_counts_the_others_only(self):
        """One seat left for it: confirmed, counting everybody but itself"""
        self.repo.count_seats_taken_by_others.return_value = MAX_PLAYERS - 1

        result = self._pay_by_webhook(
            _registration(status=RegistrationStatus.HELD, held_until=now() + timedelta(minutes=5))
        )

        self.assertEqual(result.status, RegistrationStatus.CONFIRMED)
        self.assertEqual(
            self.repo.count_seats_taken_by_others.call_args.kwargs["registration_id"], 50
        )

    # -- the job lets the abandoned checkout go for good ---------------------

    def test_a_checkout_nobody_paid_is_cancelled_by_the_job_and_asked_about_once(self):
        """awaiting_payment past its deadline with no live payment: cancelled with no mail,
        and the next pass does not find it again, so the gateway is asked once"""
        registration = self._overdue_checkout(status=RegistrationStatus.AWAITING_PAYMENT)
        self.repo.list_overdue_checkouts.side_effect = [[registration], []]
        self.repo.expire_abandoned_checkouts.side_effect = [1, 0]

        first = self.sut._offer_free_seats(
            tournament_id=TOURNAMENT_ID, tasks=None, ask_gateway=True
        )
        second = self.sut._offer_free_seats(
            tournament_id=TOURNAMENT_ID, tasks=None, ask_gateway=True
        )

        self.assertEqual((first.abandoned, first.expired), (1, 0))
        self.assertEqual(second.abandoned, 0)
        self.assertEqual(
            self.repo.expire_abandoned_checkouts.call_args_list[0].kwargs["keep_ids"], []
        )
        self.mercado_pago_client.search_payments.assert_called_once()
        self.lost_email_not_sent()

    def test_a_checkout_with_a_live_payment_is_not_cancelled(self):
        """The same pass keeps the one a payment holds"""
        registration = self._overdue_checkout(status=RegistrationStatus.AWAITING_PAYMENT)
        self.mercado_pago_client.search_payments.return_value = [
            self._gateway_payment("pending", registration.held_until - timedelta(seconds=5))
        ]

        self._free_seats(1)
        self.repo.count_overdue_among.return_value = 1

        self.sut._offer_free_seats(tournament_id=TOURNAMENT_ID, tasks=None, ask_gateway=True)

        self.assertEqual(
            self.repo.expire_abandoned_checkouts.call_args.kwargs["keep_ids"], [77]
        )

    def test_the_job_counts_what_it_abandoned_and_lists_with_the_clock(self):
        """The totals of the pass carry the abandoned checkouts, and the listing of the
        tournaments gets the reference time"""
        self.repo.try_lock_waitlists.return_value = True
        self.repo.list_tournament_ids_with_waitlist.return_value = [30, 31]
        self.repo.expire_abandoned_checkouts.return_value = 2

        run = self.sut.advance_waitlists()

        self.assertEqual((run.tournaments, run.abandoned), (2, 4))
        self.assertIn("now", self.repo.list_tournament_ids_with_waitlist.call_args.kwargs)

    # -- the gateway is never asked under the lock ---------------------------

    def test_opening_a_checkout_asks_the_gateway_before_the_lock(self):
        """Overdue with a checkout: the question comes first, the lock after it"""
        order = []
        held_until = now() - timedelta(minutes=6)
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.HELD, held_until=held_until, payment_reference="ref-1"
        )
        self.repo.lock_for_payment.side_effect = lambda **_: order.append("lock") or (
            self.repo.get_by_player_and_tournament.return_value
        )
        self.mercado_pago_client.search_payments.side_effect = (
            lambda **_: order.append("gateway") or []
        )

        with self.assertRaises(ConflictException):
            self._checkout()

        self.assertEqual(order, ["gateway", "lock"])
        self.assertEqual(
            self.repo.update_status.call_args.kwargs["status"], RegistrationStatus.CANCELLED
        )

    def test_a_late_payment_without_a_date_asks_the_gateway_before_the_lock(self):
        """Approved, no date_created, past the deadline: same order in the webhook"""
        order = []
        registration = _registration(
            status=RegistrationStatus.HELD,
            held_until=now() - timedelta(minutes=3),
            payment_reference="ref-1",
        )
        self.repo.lock_for_payment.side_effect = lambda **_: order.append("lock") or registration
        self.mercado_pago_client.search_payments.side_effect = (
            lambda **_: order.append("gateway") or []
        )

        self.assertIsNone(self._deliver(registration))

        self.assertEqual(order, ["gateway", "lock"])

    def test_a_late_payment_the_gateway_has_no_live_payment_for_is_refused_and_cancels_the_seat(
        self
    ):
        """The webhook hands the answer of the gateway (this reference is dead) to the payment,
        so the seat is let go and the money goes back; without it the answer would be 'under
        review' and nothing would be written"""
        registration = _registration(
            status=RegistrationStatus.HELD,
            held_until=now() - timedelta(minutes=6),
            payment_reference="ref-1",
        )

        self.assertIsNone(self._deliver(registration))

        self.mercado_pago_client.search_payments.assert_called_once()
        self.assertEqual(
            self.repo.update_status.call_args.kwargs["status"], RegistrationStatus.CANCELLED
        )
        self.repo.mark_paid.assert_not_called()
        self.payment_accounts_service.refund.assert_called_once()

    def test_the_gateway_is_not_asked_about_a_registration_that_is_confirmed_or_cancelled(self):
        """Only a held seat or a payment due has a deadline to ask about: the others never
        cost a call, whatever date they carry"""
        for status in (RegistrationStatus.CONFIRMED, RegistrationStatus.CANCELLED):
            with self.subTest(status=status):
                registration = _registration(
                    status=status,
                    held_until=now() - timedelta(minutes=3),
                    payment_reference="ref-1",
                )

                self.assertIsNone(self._deliver(registration))

                self.mercado_pago_client.search_payments.assert_not_called()

    def test_a_payment_due_that_never_opened_a_checkout_is_cancelled_by_the_job_without_a_call(
        self
    ):
        """No reference, no call to the gateway: the registration is not listed as an overdue
        checkout, and the job still cancels it and counts it as abandoned"""
        self.repo.list_overdue_checkouts.return_value = []
        self.repo.expire_abandoned_checkouts.return_value = 1

        done = self.sut._offer_free_seats(
            tournament_id=TOURNAMENT_ID, tasks=None, ask_gateway=True
        )

        self.assertEqual((done.abandoned, done.expired, done.offered), (1, 0, 0))
        self.assertEqual(
            self.repo.expire_abandoned_checkouts.call_args.kwargs["keep_ids"], []
        )
        self.mercado_pago_client.search_payments.assert_not_called()
        self.payment_accounts_service.require_access_token.assert_not_called()
        self.lost_email_not_sent()

    def test_a_hold_that_ran_out_between_the_read_and_the_lock_is_not_decided_by_the_gateway(self):
        """Valid when read, over under the lock: the gateway is not asked inside it, the
        answer is 'under review' and nothing is written"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.HELD,
            held_until=now() + timedelta(minutes=5),
            payment_reference="ref-1",
        )
        self.repo.lock_for_payment.side_effect = lambda **_: _registration(
            status=RegistrationStatus.HELD,
            held_until=now() - timedelta(seconds=1),
            payment_reference="ref-1",
        )

        with self.assertRaises(ConflictException) as refusal:
            self._checkout()

        self.assertEqual(refusal.exception.reason, PAYMENT_UNDER_REVIEW_REASON)
        self.mercado_pago_client.search_payments.assert_not_called()
        self.repo.update_status.assert_not_called()
        self.repo.release.assert_called_once()

    def test_a_reference_that_changed_under_the_lock_is_not_taken_as_dead(self):
        """The gateway found no payment for the reference it was asked about, but the row now
        holds another one: nothing is cancelled"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.HELD,
            held_until=now() - timedelta(minutes=3),
            payment_reference="ref-1",
        )
        self.repo.lock_for_payment.side_effect = lambda **_: _registration(
            status=RegistrationStatus.HELD,
            held_until=now() - timedelta(minutes=3),
            payment_reference="ref-2",
        )

        with self.assertRaises(ConflictException) as refusal:
            self._checkout()

        self.assertEqual(refusal.exception.reason, PAYMENT_UNDER_REVIEW_REASON)
        self.repo.update_status.assert_not_called()

    # -- one reference per registration ---------------------------------------

    def _checkouts_of_one_registration(self, **overrides) -> dict:
        """A registration whose lock and stored reference follow what the checkouts write."""
        state = {
            "row": _registration(
                status=RegistrationStatus.AWAITING_PAYMENT,
                held_until=now() + timedelta(minutes=5),
                **overrides,
            )
        }
        self.repo.get_by_player_and_tournament.side_effect = lambda **_: state["row"]
        self.repo.lock_for_payment.side_effect = lambda **_: state["row"]

        def store(registration_id, payment_reference):
            state["row"] = state["row"].model_copy(
                update={"id": registration_id, "payment_reference": payment_reference}
            )

            return state["row"]

        self.repo.set_payment_reference.side_effect = store

        return state

    def test_two_checkouts_in_a_row_use_the_same_reference(self):
        """The second click, or the other tab, keeps the reference of the first: the
        reference is written once and both preferences carry it"""
        self._checkouts_of_one_registration()

        self._checkout()
        self._checkout()

        self.repo.set_payment_reference.assert_called_once()
        first, second = [
            call.kwargs["external_reference"]
            for call in self.mercado_pago_client.create_registration_preference.call_args_list
        ]
        self.assertEqual(first, second)
        self.assertEqual(
            first, self.repo.set_payment_reference.call_args.kwargs["payment_reference"]
        )

    def test_the_pix_of_the_first_click_keeps_the_seat_after_the_second_checkout(self):
        """Pix pending from the first click, a second checkout, the deadline passes: the
        job asks for the one reference, finds the Pix and the seat does not go to the next"""
        state = self._checkouts_of_one_registration()
        self._checkout()
        self._checkout()
        reference = state["row"].payment_reference
        overdue = state["row"].model_copy(update={"held_until": now() - timedelta(minutes=6)})
        self.repo.list_overdue_checkouts.return_value = [overdue]
        self.mercado_pago_client.search_payments.return_value = [
            self._gateway_payment("pending", overdue.held_until - timedelta(seconds=30))
        ]
        self.repo.count_overdue_among.return_value = 1
        self._free_seats(1)
        self._offered(41)

        done = self.sut._offer_free_seats(
            tournament_id=TOURNAMENT_ID, tasks=None, ask_gateway=True
        )

        self.mercado_pago_client.search_payments.assert_called_once_with(
            external_reference=reference, access_token="STORE-token"
        )
        self.assertEqual((done.expired, done.abandoned, done.offered), (0, 0, 0))
        self.repo.offer_seats.assert_not_called()

    def test_the_webhook_of_the_first_pix_confirms_the_seat(self):
        """The approval of that Pix, created inside the deadline, finds the registration by
        the reference both checkouts share"""
        state = self._checkouts_of_one_registration()
        self._checkout()
        self._checkout()
        reference = state["row"].payment_reference
        late = state["row"].model_copy(update={"held_until": now() - timedelta(minutes=1)})
        self.repo.lock_for_payment.side_effect = lambda **_: late
        self.repo.get_by_payment_reference.return_value = late
        self.mercado_pago_client.get_payment.return_value = _payment(
            external_reference=reference,
            date_created=self._gateway_payment(
                "approved", late.held_until - timedelta(seconds=30)
            )["date_created"],
        )

        paid = self.sut.confirm_payment(company_id=10, payment_id=PAYMENT_ID)

        self.assertEqual(paid.status, RegistrationStatus.CONFIRMED)
        self.payment_accounts_service.refund.assert_not_called()
        self.repo.get_by_payment_reference.assert_called_once_with(payment_reference=reference)

    def test_the_preference_expires_with_the_seat(self):
        """The preference carries the deadline of the registration (when it is further than
        the 30 minutes of a Pix), timezone aware"""
        held_until = now() + timedelta(minutes=40)
        row = _registration(
            status=RegistrationStatus.AWAITING_PAYMENT,
            held_until=held_until,
            payment_reference="ref-1",
        )
        self.repo.get_by_player_and_tournament.return_value = row
        self.repo.lock_for_payment.side_effect = lambda **_: row

        self._checkout()

        expires_at = self.mercado_pago_client.create_registration_preference.call_args.kwargs[
            "expires_at"
        ]
        self.assertEqual(expires_at, held_until.replace(tzinfo=APP_TIMEZONE))
        self.assertIsNotNone(expires_at.utcoffset())

    # -- a payment in review is told apart ------------------------------------

    def test_the_refusal_of_a_payment_in_review_carries_its_reason(self):
        """409 with the stable identifier the screen matches on, not on the sentence"""
        held_until = now() - timedelta(minutes=3)
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.AWAITING_PAYMENT,
            held_until=held_until,
            payment_reference="ref-1",
        )
        self.mercado_pago_client.search_payments.return_value = [
            self._gateway_payment("pending", held_until - timedelta(seconds=5))
        ]

        with self.assertRaises(ConflictException) as refusal:
            self._checkout()

        self.assertEqual(refusal.exception.reason, "payment_under_review")
        self.assertEqual(
            refusal.exception.error_message,
            "Seu pagamento ainda está sendo confirmado; a vaga fica reservada até ele ser "
            "resolvido.",
        )

    def test_an_overdue_checkout_with_no_live_payment_is_cancelled_by_the_player_click(self):
        """The gateway says no payment is alive: the deadline wins and the registration goes"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.AWAITING_PAYMENT,
            held_until=now() - timedelta(minutes=6),
            payment_reference="ref-1",
        )

        with self.assertRaises(ConflictException) as refusal:
            self._checkout()

        self.assertEqual(
            refusal.exception.error_message,
            "The payment deadline is over and the registration was cancelled.",
        )
        self.assertIsNone(refusal.exception.reason)
        self.assertEqual(
            self.repo.update_status.call_args.kwargs["status"], RegistrationStatus.CANCELLED
        )

    # -- the click of the player inside the grace --------------------------------

    def _click_after_the_deadline(self, seconds: float, *, status=RegistrationStatus.HELD,
                                  payment_reference="ref-1"):
        """Open a checkout this long after the deadline, on a frozen clock, and say what came."""
        moment = datetime(2026, 11, 3, 12, 0, 0)
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=status,
            held_until=moment - timedelta(seconds=seconds),
            payment_reference=payment_reference,
        )

        with patch("application.services.registrations_service.now", return_value=moment):
            with self.assertRaises(ConflictException) as refusal:
                self._checkout()

        return refusal.exception

    def test_a_click_inside_the_grace_is_under_review_and_cancels_nothing(self):
        """A minute past the deadline, no payment found yet: the registration stays as it is,
        so the payment that was made inside the deadline can still pay for it"""
        for status in (RegistrationStatus.HELD, RegistrationStatus.AWAITING_PAYMENT):
            with self.subTest(status=status):
                self.repo.update_status.reset_mock()

                refusal = self._click_after_the_deadline(60, status=status)

                self.assertEqual(refusal.reason, "payment_under_review")
                self.assertEqual(
                    refusal.error_message,
                    "Seu pagamento ainda está sendo confirmado; a vaga fica reservada até ele "
                    "ser resolvido.",
                )
                self.repo.update_status.assert_not_called()
                self.repo.release.assert_called()
                self.mercado_pago_client.create_registration_preference.assert_not_called()

    def test_the_grace_of_the_click_ends_where_the_one_of_the_job_ends(self):
        """At 5:00 after the deadline the seat is still kept (the job's `held_until + grace <
        now` does not cancel it), at 5:01 the click cancels it"""
        for seconds, kept in ((299, True), (300, True), (301, False), (3600, False)):
            with self.subTest(seconds=seconds):
                self.repo.update_status.reset_mock()

                refusal = self._click_after_the_deadline(seconds)

                self.assertEqual(refusal.reason == "payment_under_review", kept)
                self.assertEqual(self.repo.update_status.called, not kept)

        self.assertEqual(
            self.repo.update_status.call_args.kwargs["status"], RegistrationStatus.CANCELLED
        )

    def test_a_click_past_the_deadline_with_no_checkout_open_has_no_grace(self):
        """Without a reference there is no payment to wait for: it ends at the deadline"""
        refusal = self._click_after_the_deadline(60, payment_reference=None)

        self.assertIsNone(refusal.reason)
        self.assertEqual(
            self.repo.update_status.call_args.kwargs["status"], RegistrationStatus.CANCELLED
        )

    def test_a_payment_with_no_date_inside_the_grace_is_not_a_closed_registration(self):
        """Nothing says it was made inside the deadline, so it goes back, as late; but the seat
        is left to the job and the reason is not 'the registration was not open'"""
        registration = _registration(
            status=RegistrationStatus.HELD,
            held_until=now() - timedelta(seconds=60),
            payment_reference="ref-1",
        )

        self.assertIsNone(self._deliver(registration))

        self.repo.update_status.assert_not_called()
        self.repo.mark_paid.assert_not_called()
        self.assertEqual(
            self.repo.set_refund.call_args.kwargs["refund_reason"], RefundReason.LATE_PAYMENT.value
        )

    # -- Emenda 9: no 500 with no deadline, the click far past the grace, the late payment ---------

    def test_a_checkout_with_no_deadline_stored_is_a_409_and_not_a_500(self):
        """An old or manual row with a reference and no `held_until` has no grace to add to"""
        for status in (RegistrationStatus.HELD, RegistrationStatus.AWAITING_PAYMENT):
            with self.subTest(status=status):
                self.repo.update_status.reset_mock()
                self.repo.get_by_player_and_tournament.return_value = _registration(
                    status=status, held_until=None, payment_reference="ref-1"
                )

                with self.assertRaises(ConflictException):
                    self._checkout()

                self.assertEqual(
                    self.repo.update_status.call_args.kwargs["status"],
                    RegistrationStatus.CANCELLED,
                )
                self.mercado_pago_client.create_registration_preference.assert_not_called()

    def test_a_payment_without_a_date_for_a_row_with_no_deadline_is_refunded_and_not_a_500(self):
        """The same row reached by the webhook: the money goes back, nothing is raised"""
        self.payment_accounts_service.refund.return_value = True
        registration = _registration(
            status=RegistrationStatus.AWAITING_PAYMENT, held_until=None, payment_reference="ref-1"
        )

        self.assertIsNone(self._deliver(registration))

        self.payment_accounts_service.refund.assert_called_once()
        self.repo.mark_paid.assert_not_called()
        self.assertEqual(
            self.repo.update_status.call_args.kwargs["status"], RegistrationStatus.CANCELLED
        )

    def test_a_dated_payment_for_a_row_with_no_deadline_is_refunded_as_late_and_not_a_500(self):
        """With `date_created` there is a date to compare, but nothing to compare it with: it is
        a late payment, one refund, the seat cancelled, and no TypeError"""
        self.payment_accounts_service.refund.return_value = True
        for status in (RegistrationStatus.HELD, RegistrationStatus.AWAITING_PAYMENT):
            with self.subTest(status=status):
                self.payment_accounts_service.refund.reset_mock()
                self.repo.update_status.reset_mock()
                self.repo.mark_paid.reset_mock()
                registration = _registration(
                    status=status, held_until=None, payment_reference="ref-1"
                )

                self.assertIsNone(
                    self._deliver(
                        registration,
                        date_created=self._gateway_payment("approved", now())["date_created"],
                    )
                )

                self.payment_accounts_service.refund.assert_called_once()
                self.repo.mark_paid.assert_not_called()
                self.assertEqual(
                    self.repo.update_status.call_args.kwargs["status"],
                    RegistrationStatus.CANCELLED,
                )
                self.assertEqual(
                    self.repo.set_refund.call_args.kwargs["refund_reason"],
                    RefundReason.LATE_PAYMENT.value,
                )

    def test_a_click_on_a_row_with_no_deadline_and_a_live_payment_is_a_plain_409(self):
        """A live Pix cannot keep a seat that has no deadline to be past: the click ends the
        row, with the plain reason and not 'payment_under_review'"""
        for status in (RegistrationStatus.HELD, RegistrationStatus.AWAITING_PAYMENT):
            with self.subTest(status=status):
                self.repo.update_status.reset_mock()
                self.repo.get_by_player_and_tournament.return_value = _registration(
                    status=status, held_until=None, payment_reference="ref-77"
                )
                self.mercado_pago_client.search_payments.return_value = [
                    self._gateway_payment("pending", now())
                ]

                with self.assertRaises(ConflictException) as refusal:
                    self._checkout()

                self.assertIsNone(refusal.exception.reason)
                self.assertEqual(
                    self.repo.update_status.call_args.kwargs["status"],
                    RegistrationStatus.CANCELLED,
                )
                self.mercado_pago_client.create_registration_preference.assert_not_called()

    def test_a_click_past_the_grace_with_a_live_payment_is_under_review_and_cancels_nothing(self):
        """400 s after the deadline, 100 s past the grace, a Pix created inside the deadline is
        still alive at the gateway: the seat stays and the answer says it is under review"""
        for status in (RegistrationStatus.HELD, RegistrationStatus.AWAITING_PAYMENT):
            with self.subTest(status=status):
                self.repo.update_status.reset_mock()
                held_until = now() - timedelta(seconds=400)
                self.repo.get_by_player_and_tournament.return_value = _registration(
                    status=status, held_until=held_until, payment_reference="ref-77"
                )
                self.mercado_pago_client.search_payments.return_value = [
                    self._gateway_payment("pending", held_until - timedelta(seconds=10))
                ]

                with self.assertRaises(ConflictException) as refusal:
                    self._checkout()

                self.assertEqual(refusal.exception.reason, "payment_under_review")
                self.assertEqual(
                    refusal.exception.error_message,
                    "Seu pagamento ainda está sendo confirmado; a vaga fica reservada até ele "
                    "ser resolvido.",
                )
                self.repo.update_status.assert_not_called()

    def test_a_click_past_the_grace_with_no_live_payment_cancels(self):
        """The same click when the gateway shows nothing alive: the deadline wins"""
        for status in (RegistrationStatus.HELD, RegistrationStatus.AWAITING_PAYMENT):
            with self.subTest(status=status):
                self.repo.update_status.reset_mock()
                self.mercado_pago_client.search_payments.return_value = []
                self.repo.get_by_player_and_tournament.return_value = _registration(
                    status=status,
                    held_until=now() - timedelta(seconds=400),
                    payment_reference="ref-77",
                )

                with self.assertRaises(ConflictException) as refusal:
                    self._checkout()

                self.assertIsNone(refusal.exception.reason)
                self.assertEqual(
                    self.repo.update_status.call_args.kwargs["status"],
                    RegistrationStatus.CANCELLED,
                )

    def test_only_a_payable_checkout_the_gateway_did_not_declare_dead_is_under_review(self):
        """The branch of the 409 asks for a fee, a reference, and a reference that is not the
        dead one: without any of them the registration is cancelled"""
        past = now() - timedelta(seconds=400)
        cases = {
            "free": (_tournament(entry_fee=0), "ref-1", None),
            "no_reference": (_tournament(), None, "ref-1"),
            "dead_reference": (_tournament(), "ref-1", "ref-1"),
        }

        for name, (tournament, reference, dead_reference) in cases.items():
            with self.subTest(case=name):
                self.repo.update_status.reset_mock()
                self.tournaments_service.require_tournament.return_value = tournament

                with self.assertRaises(ConflictException) as refusal:
                    self.sut._require_payable(
                        _registration(
                            status=RegistrationStatus.AWAITING_PAYMENT,
                            held_until=past,
                            payment_reference=reference,
                        ),
                        dead_reference=dead_reference,
                    )

                self.assertIsNone(refusal.exception.reason)
                self.assertEqual(
                    self.repo.update_status.call_args.kwargs["status"],
                    RegistrationStatus.CANCELLED,
                )

    def test_a_payment_created_after_the_deadline_inside_the_grace_cancels_and_is_refunded(self):
        """Created 30 s late and notified a minute past the deadline: the grace is for a click,
        or a payment with no date. This one has a date and it is late, so the seat goes"""
        for status in (RegistrationStatus.HELD, RegistrationStatus.AWAITING_PAYMENT):
            with self.subTest(status=status):
                self.repo.update_status.reset_mock()
                self.repo.set_refund.reset_mock()
                self.repo.set_refund.return_value = True
                self.payment_accounts_service.refund.reset_mock()
                held_until = now() - timedelta(seconds=60)
                registration = _registration(
                    status=status, held_until=held_until, payment_reference="ref-1"
                )

                self._refunded(
                    registration, date_created=self._created(held_until + timedelta(seconds=30))
                )

                self.assertEqual(
                    self.repo.update_status.call_args.kwargs["status"],
                    RegistrationStatus.CANCELLED,
                )
                self.assertEqual(
                    self.repo.set_refund.call_args.kwargs["refund_reason"], "late_payment"
                )
                self.assertEqual(self.payment_accounts_service.refund.call_count, 1)
                self.assertEqual(self.notifications_service.notify.call_count, 1)
                self.repo.mark_paid.assert_not_called()

    # -- what the gateway answers that is not an answer ----------------------

    def test_a_refused_renewal_of_the_token_keeps_the_seat_of_who_paid(self):
        """The renewal answers ConflictException: that is a failed query, not 'no payment'"""
        self._overdue_checkout()
        self.payment_accounts_service.require_access_token.side_effect = ConflictException(
            "This store has no Mercado Pago account connected.",
            reason="payment_account_missing",
        )

        with self.assertLogs("application.services.registrations_service", "WARNING") as logs:
            kept = self.sut._ids_kept_by_a_payment(TOURNAMENT_ID, ask_gateway=True)

        self.assertEqual(kept, [77])
        self.assertIn("no Mercado Pago account", logs.output[0])
        self.mercado_pago_client.search_payments.assert_not_called()

    def test_a_payment_that_is_not_an_object_is_a_warning_and_the_rest_is_read(self):
        """A list with junk in it: the junk is logged and skipped, the live payment still holds"""
        registration = self._overdue_checkout()
        self.mercado_pago_client.search_payments.return_value = [
            "x",
            5,
            None,
            self._gateway_payment("pending", registration.held_until - timedelta(seconds=5)),
        ]

        with self.assertLogs("application.services.registrations_service", "WARNING") as logs:
            kept = self.sut._ids_kept_by_a_payment(TOURNAMENT_ID, ask_gateway=True)

        self.assertEqual(kept, [77])
        self.assertEqual(len(logs.output), 3)

    def test_junk_alone_holds_nothing_and_never_breaks_the_pass(self):
        """Only junk: nothing is alive, the pass goes on and the seat is let go"""
        self._overdue_checkout()
        self.mercado_pago_client.search_payments.return_value = ["x", 5]
        self._free_seats(1)
        self._offered(41)

        with self.assertLogs("application.services.registrations_service", "WARNING"):
            done = self.sut._offer_free_seats(
                tournament_id=TOURNAMENT_ID, tasks=None, ask_gateway=True
            )

        self.assertEqual(done.offered, 1)

    # -- which payment holds the seat, and what the dates of the gateway mean --

    def test_any_live_payment_of_the_checkout_holds_the_seat_not_only_the_newest(self):
        """Newest first: a payment made after the deadline and refused, then the Pix of the
        first click, pending and made inside it. The Pix still holds the seat"""
        registration = self._overdue_checkout()
        self.mercado_pago_client.search_payments.return_value = [
            self._gateway_payment("rejected", registration.held_until + timedelta(minutes=1)),
            self._gateway_payment("pending", registration.held_until - timedelta(seconds=30)),
        ]

        self.assertEqual(self.sut._ids_kept_by_a_payment(TOURNAMENT_ID, ask_gateway=True), [77])

    def test_a_payment_without_a_readable_date_holds_nothing(self):
        """No date_created, or one that is not a date: it cannot be said to be inside the
        deadline, so it does not keep the seat"""
        self._overdue_checkout()
        self.mercado_pago_client.search_payments.return_value = [
            {"status": "pending"},
            {"status": "approved", "date_created": "yesterday"},
            {"status": "approved", "date_created": 5},
        ]

        self.assertEqual(self.sut._ids_kept_by_a_payment(TOURNAMENT_ID, ask_gateway=True), [])

    def test_the_date_of_the_gateway_is_read_in_the_zone_it_carries_or_as_ours(self):
        """With an offset it is brought to the platform clock; without one it already is"""
        self.assertEqual(
            payment_created_at({"date_created": "2026-11-03T22:19:50.000+00:00"}),
            datetime(2026, 11, 3, 19, 19, 50),
        )
        self.assertEqual(
            payment_created_at({"date_created": "2026-11-03T19:19:50"}),
            datetime(2026, 11, 3, 19, 19, 50),
        )
        self.assertIsNone(payment_created_at({}))
        self.assertIsNone(payment_created_at({"date_created": ""}))

    def test_a_payment_with_a_date_that_has_no_zone_holds_the_seat(self):
        """The same reading, through the decision"""
        registration = self._overdue_checkout()
        self.mercado_pago_client.search_payments.return_value = [
            {
                "status": "pending",
                "date_created": (registration.held_until - timedelta(seconds=5)).isoformat(),
            }
        ]

        self.assertEqual(self.sut._ids_kept_by_a_payment(TOURNAMENT_ID, ask_gateway=True), [77])

    def test_the_log_turns_into_an_error_exactly_after_24_hours_without_an_answer(self):
        """Under a day it is a warning, from a day on it is an error; the seat is kept in both"""
        for silent, level in (
            (timedelta(hours=23, minutes=59), logging.WARNING),
            (timedelta(hours=24, seconds=1), logging.ERROR),
            (timedelta(minutes=6), logging.WARNING),
        ):
            with self.subTest(silent=silent):
                self._overdue_checkout(held_until=now() - silent)
                self.mercado_pago_client.search_payments.side_effect = requests.ConnectionError(
                    "down"
                )

                with self.assertLogs("application.services.registrations_service") as logs:
                    kept = self.sut._ids_kept_by_a_payment(TOURNAMENT_ID, ask_gateway=True)

                self.assertEqual(kept, [77])
                self.assertEqual(logs.records[0].levelno, level)

    def test_a_refused_renewal_of_the_token_is_logged_as_a_warning(self):
        """Not a debug line nobody reads: the seat is kept and the log says why"""
        self._overdue_checkout()
        self.payment_accounts_service.require_access_token.side_effect = ConflictException(
            "no account"
        )

        with self.assertLogs("application.services.registrations_service") as logs:
            self.sut._ids_kept_by_a_payment(TOURNAMENT_ID, ask_gateway=True)

        self.assertEqual(logs.records[0].levelno, logging.WARNING)

    def test_the_gateway_is_not_listed_for_a_free_or_a_closed_tournament(self):
        """The overdue checkouts are not even read where nothing is paid or the tournament
        is not open"""
        for tournament in (
            _tournament(entry_fee=0),
            _tournament(status=TournamentStatus.IN_PROGRESS),
            _tournament(status=TournamentStatus.CANCELLED),
        ):
            with self.subTest(fee=tournament.entry_fee, status=tournament.status):
                self.tournaments_service.require_tournament.return_value = tournament

                self.assertEqual(
                    self.sut._ids_kept_by_a_payment(TOURNAMENT_ID, ask_gateway=True), []
                )

        self.repo.list_overdue_checkouts.assert_not_called()

    # -- the totals of a pass of the job --------------------------------------

    def test_the_job_adds_up_what_expired_in_each_tournament(self):
        """One offer ran out in each of two tournaments: two in the total"""
        self.repo.try_lock_waitlists.return_value = True
        self.repo.list_tournament_ids_with_waitlist.return_value = [30, 31]
        self.repo.expire_offers.return_value = [_waiting(41, status=RegistrationStatus.CANCELLED)]

        run = self.sut.advance_waitlists()

        self.assertEqual((run.expired, run.offered, run.failed), (2, 0, 0))

    def test_a_tournament_that_failed_adds_nothing_to_the_total(self):
        """The first one moves, the second fails: its numbers are not the first one's again"""
        self.repo.try_lock_waitlists.return_value = True
        self.repo.list_tournament_ids_with_waitlist.return_value = [30, 31]
        self._free_seats(1)
        self._offered(41)
        self.repo.expire_offers.return_value = [_waiting(42, status=RegistrationStatus.CANCELLED)]
        self.repo.lock_tournament.side_effect = [None, RepositoryException("boom")]

        with self.assertLogs("application.services.registrations_service", "ERROR"):
            run = self.sut.advance_waitlists()

        self.assertEqual((run.offered, run.expired, run.failed), (1, 1, 1))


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
            payment_accounts_service=MagicMock(),
            mercado_pago_client=MagicMock(),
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
