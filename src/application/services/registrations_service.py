"""
@module: registration service class
"""

import logging
from datetime import datetime, timedelta
from http import HTTPStatus
from typing import Iterable, NamedTuple, Optional
from uuid import uuid4

import requests

from application.domain.enums.card_format import CardFormat
from application.domain.enums.card_game import CardGame
from application.domain.enums.decklist_section import DecklistSection
from application.domain.enums.notification_type import NotificationType
from application.domain.enums.refund_reason import RefundReason
from application.domain.enums.refund_status import RefundStatus
from application.domain.enums.registration_status import RegistrationStatus
from application.domain.enums.tournament_status import TournamentStatus
from application.domain.models.deck_rules import DECK_RULES
from application.domain.models.decklist import Decklist, DecklistCard
from application.domain.models.offer_window import in_quiet_hours, offer_deadline
from application.domain.models.organizer import Organizer
from application.domain.models.player import Player
from application.domain.models.player_registration import PlayerRegistration
from application.domain.models.registered_tournament import RegisteredTournament
from application.domain.models.registration import (
    DEADLINE_STATUSES,
    PAYMENT_DURATION,
    PAYMENT_GRACE,
    BatchCheckIn,
    Registration,
)
from application.domain.models.service_fee import service_fee, total_due
from application.domain.models.tournament import Tournament
from application.domain.models.user import User
from application.interfaces.task_scheduler import TaskScheduler
from application.services.card_images_service import CardImagesService
from application.services.decklist_format_service import DecklistFormatService
from application.services.notifications_service import NotificationsService
from application.services.organizers_service import OrganizersService
from application.services.payment_accounts_service import PaymentAccountsService
from application.services.refund_notices_service import RefundNoticesService
from application.services.tournaments_service import TournamentsService
from infrastructure.clients.mercado_pago_client import MercadoPagoClient
from infrastructure.clients.resend_client import ResendClient
from infrastructure.repositories.players_repository import PlayersRepository
from infrastructure.repositories.registrations_repository import RegistrationsRepository
from utils.config import ApiConfig
from utils.datetime_utils import APP_TIMEZONE, now, now_ms
from utils.exceptions.common_exceptions import (
    ConflictException,
    ExternalServiceException,
    ForbiddenException,
    NotFoundException,
    RepositoryException,
    UnprocessableException,
)

logger = logging.getLogger(__name__)

# What the organizer is allowed to do to a registration: wave a player in on
# the day of the tournament, or take the seat back.
MANAGEABLE_STATUSES = (RegistrationStatus.CHECKED_IN, RegistrationStatus.CANCELLED)

# Stable identifier of the one refusal a batch check-in has of its own, next
# to the English sentence that explains it: the screen is in Portuguese and
# cannot be matching on prose. It follows the identifiers of the tournament
# start, which is the flow this endpoint exists to unblock.
NOT_CONFIRMED_REASON = "registrations_not_confirmed"

# Stable identifier of the decklist refusal the screen has to tell apart: past
# the deadline it stops offering to save or send the list.
DECKLIST_CLOSED_REASON = "decklist_closed"
# A Main under the minimum of the game does not confirm the seat; an empty one
# is only the far end of it. `details` carries `minimum` and `current`.
DECKLIST_TOO_SMALL_REASON = "decklist_too_small"
DECKLIST_TOO_BIG_REASON = "decklist_too_big"
# The Digi-Egg Deck takes 5 cards at most; `details` carries `maximum` and `current`.
DIGI_EGG_DECK_TOO_BIG_REASON = "digi_egg_deck_too_big"
# A draft over a list already sent would swap what the store reads as sent for
# something never sent. Once confirmed, the list only changes by sending again.
DECKLIST_ALREADY_SENT_REASON = "decklist_already_sent"
# A draft belongs to the player until it is sent: the organizer reads only
# what was sent, and is told so apart from "no such registration".
DECKLIST_NOT_SENT_REASON = "decklist_not_sent"

# Tournaments whose seats can no longer be paid for, next to what the refusal
# says. Started or finished: the decklist refund already ran at the start.
# Cancelled: it will not happen, and a real charge would bill for nothing.
_STARTED_REFUSAL = "This tournament has already started and the registration was cancelled."
# The refusals of a sign-up, each with a stable identifier: the screen shows the sentence
# next to the button and cannot be matching on prose.
_REGISTRATION_CLOSED = "As inscrições deste torneio não estão abertas."
REGISTRATION_CLOSED_REASON = "registration_closed"
_DECKLIST_CLOSED_SIGNUP = "As inscrições fecharam: o prazo da decklist já passou."
_ALREADY_REGISTERED = "Você já está inscrito neste torneio."
ALREADY_REGISTERED_REASON = "already_registered"
_TOURNAMENT_FULL = "O torneio lotou e não tem fila de espera."
TOURNAMENT_FULL_REASON = "tournament_full"
_WAITLIST_FULL = "O torneio e a fila de espera estão lotados."
WAITLIST_FULL_REASON = "waitlist_full"
_DECKLIST_CLOSED_REFUSAL = (
    "The decklist deadline of this tournament has passed and the registration "
    "was cancelled."
)
# A payment the gateway still holds for the player: created inside the deadline and not
# refused, cancelled or refunded. It keeps the seat until it is resolved.
_LIVE_PAYMENT_STATUSES = ("approved", "pending", "in_process", "authorized")
# A checkout the gateway cannot be asked about for this long after its deadline is
# logged as an error, though the seat still is not let go.
_UNREACHABLE_ERROR_AFTER = timedelta(hours=24)
# The gateway does not take a Pix that lives less than this, so the checkout of a seat
# held for less (a direct sign-up has 20 minutes to pay) still is payable for this long. A Pix made
# inside the deadline keeps the seat until it is paid or runs out.
_PIX_MINIMUM_VALIDITY = timedelta(minutes=30)
_PAYMENT_UNDER_REVIEW = (
    "Seu pagamento ainda está sendo confirmado; a vaga fica reservada até ele ser resolvido."
)
# Stable identifier of that refusal: the screen shows its sentence and does not treat
# the deadline as lost, so it cannot be matching on prose.
PAYMENT_UNDER_REVIEW_REASON = "payment_under_review"
_PIX_IN_PROGRESS = (
    "Você já gerou um PIX para esta inscrição. Pague pelo código que recebeu; ele vale até {until}."
)
_PIX_IN_PROGRESS_NO_TIME = (
    "Você já gerou um PIX para esta inscrição. Pague pelo código que recebeu."
)
_CARD_IN_PROGRESS = (
    "Seu pagamento está em análise no Mercado Pago. Aguarde a confirmação; "
    "não é preciso pagar de novo."
)
# Stable identifier of that refusal: the screen shows the message and keeps the button off.
PAYMENT_IN_PROGRESS_REASON = "payment_in_progress"
# A registration that already holds a payment: a second one is a duplicate.
PAID_STATUSES = (
    RegistrationStatus.CONFIRMED,
    RegistrationStatus.CHECKED_IN,
    RegistrationStatus.REQUIRES_DECKLIST,
)
# Tournaments whose field is settled: nobody gives a seat back or is removed any more. Read
# off the column, not the clock: registrations closed by the date still release seats.
_FIELD_SETTLED_STATUSES = (
    TournamentStatus.IN_PROGRESS,
    TournamentStatus.FINISHED,
    TournamentStatus.CANCELLED,
)
_RULES_NOT_ACCEPTED = "Para entrar na fila de espera, leia e aceite as regras da fila."
# Stable identifier of that refusal, so the screen opens the rules instead of a toast.
WAITLIST_RULES_REQUIRED_REASON = "waitlist_rules_required"
# Signing up again would wipe the mark of a refund that failed, the one trace of money owed.
_REFUND_PENDING = (
    "Seu estorno ainda não foi concluído. Fale com o organizador antes de se inscrever de novo."
)
REFUND_PENDING_REASON = "refund_pending"
# The refusals of the seat offered from the waitlist that the screen shows as they come.
_OFFER_EXPIRED = "O prazo para aceitar a vaga terminou e você saiu da fila."
_NOT_OFFERED = "Não há vaga oferecida para você neste torneio."
# A cancelled row cannot say whether the 30 minutes ran out or the player declined.
_OFFER_GONE = (
    "Esta vaga não está mais reservada para você: o prazo de 30 minutos terminou ou ela "
    "foi recusada. Se ainda quiser jogar, entre na fila de novo."
)
UNPAYABLE_TOURNAMENTS = {
    TournamentStatus.IN_PROGRESS: _STARTED_REFUSAL,
    TournamentStatus.FINISHED: _STARTED_REFUSAL,
    TournamentStatus.CANCELLED: (
        "This tournament was cancelled and the registration was cancelled too."
    ),
}


class _PaymentRefused(ConflictException):
    """A payment that cannot pay the seat and is refunded; `refund_reason` says why."""

    def __init__(
        self, error_message: str, refund_reason: RefundReason, reason: Optional[str] = None
    ):
        super().__init__(error_message, reason=reason)
        self.refund_reason = refund_reason


def payment_created_at(payment: dict) -> Optional[datetime]:
    """When the gateway says a payment was created, on the clock of the platform.

    Args:
        payment (dict): payment as the gateway answers it
    Returns:
        Optional[datetime]: naive wall clock time of the platform, None when the
            payment carries no readable date
    """
    return _gateway_moment(payment, "date_created")


def payment_expires_at(payment: dict) -> Optional[datetime]:
    """When the gateway says a payment (a Pix) expires, on the clock of the platform.

    Args:
        payment (dict): payment as the gateway answers it
    Returns:
        Optional[datetime]: naive wall clock time of the platform, None when the
            payment carries no readable expiry (a card has none)
    """
    return _gateway_moment(payment, "date_of_expiration")


def _gateway_moment(payment: dict, key: str) -> Optional[datetime]:
    """A date field of a payment as the gateway answers it, on the clock of the platform.

    Args:
        payment (dict): payment as the gateway answers it
        key (str): name of the field
    Returns:
        Optional[datetime]: naive wall clock time of the platform, None when unreadable
    """
    raw = payment.get(key)

    if not raw:
        return None

    try:
        created = datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        return None

    if created.tzinfo is None:
        return created

    return created.astimezone(APP_TIMEZONE).replace(tzinfo=None)


def _not_offered(status: RegistrationStatus) -> str:
    """Why a registration that holds no offer cannot accept or decline one.

    Args:
        status (RegistrationStatus): status the registration is in
    Returns:
        str: the refusal, which for a cancelled row is the one that explains the way back
    """
    return _OFFER_GONE if status == RegistrationStatus.CANCELLED else _NOT_OFFERED


class WaitlistRun(NamedTuple):
    """What a pass over the waitlists did: tournaments walked, offers made and ran out.

    `abandoned` counts the checkouts that were opened, never paid and let go.
    """

    tournaments: int
    offered: int
    expired: int
    failed: int
    abandoned: int = 0


class VerifiedList(NamedTuple):
    """A list the card APIs were already asked about, before the locks.

    `known` is the list as the server knows it (see DecklistFormatService.verify)
    and is only good for the very list, game and format it was made from.
    """

    game: CardGame
    card_format: CardFormat
    source: list[DecklistCard]
    known: list[DecklistCard]

    def covers(self, tournament: Tournament, cards: list[DecklistCard]) -> bool:
        """Whether this check still holds for the list about to be written.

        Args:
            tournament (Tournament): tournament as read under the locks
            cards (list[DecklistCard]): the list about to be written
        Returns:
            bool: True when it is the list, the game and the format that were checked
        """
        return (
            tournament.game == self.game
            and tournament.card_format == self.card_format
            and cards == self.source
        )


def require_game_sections(game: CardGame, sections: Iterable[DecklistSection]) -> None:
    """Refuse a card in a section a deck of the game does not have.

    Shared by the decklist of a registration and the saved decklists.

    Args:
        game (CardGame): game of the deck
        sections (Iterable[DecklistSection]): section of each card
    Raises:
        UnprocessableException: a card sits in a section the game has not
    """
    rules = DECK_RULES[game]
    foreign = sorted({section.value for section in sections if not rules.allows(section)})

    if foreign:
        names = ", ".join(foreign)
        raise UnprocessableException(f"A {game.value} deck has no {names} section.")


class RegistrationsService:
    """Registration service class

    The player side receives the logged-in user and turns it into a player on
    the first registration. The organizer side receives the organizer already
    resolved by the get_current_organizer guard.
    """

    def __init__(
        self,
        repo: Optional[RegistrationsRepository] = None,
        *,
        tournaments_service: Optional[TournamentsService] = None,
        players_repo: Optional[PlayersRepository] = None,
        organizers_service: Optional[OrganizersService] = None,
        notifications_service: Optional[NotificationsService] = None,
        resend_client: Optional[ResendClient] = None,
        payment_accounts_service: Optional[PaymentAccountsService] = None,
        mercado_pago_client: Optional[MercadoPagoClient] = None,
        card_images_service: Optional[CardImagesService] = None,
        decklist_format_service: Optional[DecklistFormatService] = None,
        refund_notices_service: Optional[RefundNoticesService] = None,
    ):
        self._repo = repo or RegistrationsRepository()
        self._tournaments_service = tournaments_service or TournamentsService()
        self._players_repo = players_repo or PlayersRepository()
        self._organizers_service = organizers_service or OrganizersService()
        self._notifications_service = notifications_service or NotificationsService()
        self._resend_client = resend_client or ResendClient()
        self._payment_accounts_service = payment_accounts_service or PaymentAccountsService()
        self._mercado_pago_client = mercado_pago_client or MercadoPagoClient()
        self._card_images_service = card_images_service or CardImagesService()
        self._decklist_format_service = decklist_format_service or DecklistFormatService()
        self._refund_notices = refund_notices_service or RefundNoticesService(
            notifications_service=self._notifications_service, resend_client=self._resend_client
        )

    def register(
        self, user: User, tournament_id: int, *, accept_waitlist_rules: bool = False
    ) -> Registration:
        """Sign the logged-in user up for a tournament

        The player profile is created here on the first registration, so an
        account never fills a form to play.

        Args:
            user (User): logged-in user
            tournament_id (int): tournament id
            accept_waitlist_rules (bool): the player read and accepted the rules
                of the queue; required only when the sign-up lands in it
        Returns:
            Registration: registration awaiting payment, or, in a free
                tournament, requiring a decklist or confirmed; waitlisted
                when the tournament is full
        Raises:
            ForbiddenException: the account is an organizer, and the two
                profiles are mutually exclusive
            NotFoundException: the tournament does not exist
            ConflictException: the tournament is not accepting registrations
                (reason `registration_closed`), its decklist deadline passed (reason
                `decklist_closed`), the user already has a live registration (reason
                `already_registered`), the tournament is full with no waitlist
                (reason `tournament_full`) or both are full (reason
                `waitlist_full`), the sign-up lands in the queue
                without the rules accepted (reason `waitlist_rules_required`), the
                seat would await payment and the store has no usable Mercado
                Pago account (reason `payment_account_missing` or
                `payment_account_disconnected`), or the refund of the seat given
                back failed (reason `refund_pending`)
        """
        tournament = self._tournaments_service.require_tournament(tournament_id=tournament_id)

        if not tournament.accepts_registrations():
            raise ConflictException(_REGISTRATION_CLOSED, reason=REGISTRATION_CLOSED_REASON)

        if tournament.decklist_closed():
            raise ConflictException(_DECKLIST_CLOSED_SIGNUP, reason=DECKLIST_CLOSED_REASON)

        # Asked before get_or_create_by_user, which would hand the organizer
        # the very player profile that keeps the two roles apart.
        if self._organizers_service.get_profile(user=user):
            raise ForbiddenException("An organizer account cannot sign up as a player.")

        player = self._players_repo.get_or_create_by_user(user=user)

        # The seats are counted and the row written under the lock of the tournament, so
        # simultaneous sign-ups cannot all see the same free seat, and the queue keeps the
        # order in which they got the lock. The gateway is never asked while it is held.
        self._repo.lock_tournament(tournament_id=tournament.id)

        try:
            reference = now()
            existing = self._repo.get_by_player_and_tournament(
                player_id=player.id, tournament_id=tournament.id
            )

            # A payment that ran out of time, with no checkout ever opened, gave the seat
            # back as surely as a cancellation did, so it is revived the same way
            # instead of answering "already registered" for good.
            if existing and not self._gave_the_seat_back(existing, reference):
                raise ConflictException(_ALREADY_REGISTERED, reason=ALREADY_REGISTERED_REASON)

            if existing and existing.refund_status == RefundStatus.FAILED:
                raise ConflictException(_REFUND_PENDING, reason=REFUND_PENDING_REASON)

            status = self._status_for_new_registration(tournament=tournament, reference=reference)

            # A seat that could not be paid is not given. The queue is allowed: it charges
            # only when the seat is offered. Reads the database, never the gateway.
            if status == RegistrationStatus.AWAITING_PAYMENT:
                self._payment_accounts_service.require_account_for_player(
                    company_id=tournament.company.id
                )

            if status == RegistrationStatus.WAITLISTED and not accept_waitlist_rules:
                raise ConflictException(
                    _RULES_NOT_ACCEPTED, reason=WAITLIST_RULES_REQUIRED_REASON
                )

            accepted_at = reference if status == RegistrationStatus.WAITLISTED else None
            held_until = (
                reference + PAYMENT_DURATION
                if status == RegistrationStatus.AWAITING_PAYMENT
                else None
            )

            logger.info(
                "Registering player %s in tournament %s as %s.",
                player.id,
                tournament.id,
                status.value,
            )

            if existing:
                # The unique constraint on (player_id, tournament_id) leaves no
                # room for a second row, so signing up again revives this one.
                return self._repo.reactivate(
                    registration_id=existing.id,
                    status=status,
                    registered_at=reference,
                    held_until=held_until,
                    waitlist_rules_accepted_at=accepted_at,
                )

            return self._repo.create(
                registration=Registration(
                    player=player,
                    tournament_id=tournament.id,
                    status=status,
                    registered_at=reference,
                    held_until=held_until,
                    waitlist_rules_accepted_at=accepted_at,
                )
            )
        finally:
            # A refusal that wrote nothing still holds the lock; after the write this is a no-op.
            self._repo.release()

    def get_my_registration(self, user: User, tournament_id: int) -> Registration:
        """Get the registration of the logged-in user in a tournament

        The tournament itself is not loaded first: no registration can point
        at one that does not exist, so a wrong id already answers 404.

        Args:
            user (User): logged-in user
            tournament_id (int): tournament id
        Returns:
            Registration: registration of the user in that tournament
        Raises:
            NotFoundException: the user never signed up for this tournament
        """
        return self._require_own_registration(user=user, tournament_id=tournament_id)

    def get_my_tournament(self, user: User, tournament_id: int) -> RegisteredTournament:
        """Read a tournament the logged-in player signed up for, in any status

        The public detail only shows open tournaments; this is how a player
        looks back at one that is under way, ended or cancelled. Having a
        registration, in any state, is what allows the read, so a tournament
        the player never joined answers 404 like one that does not exist.

        Args:
            user (User): logged-in user
            tournament_id (int): tournament id
        Returns:
            RegisteredTournament: tournament, registration of the player and,
                only once the tournament finished, the final standings
        Raises:
            ForbiddenException: the account is an organizer
            NotFoundException: the player has no registration in this
                tournament, or it is still a draft
        """
        if self._organizers_service.get_profile(user=user):
            raise ForbiddenException("An organizer account has no player registrations.")

        registration = self._require_own_registration(user=user, tournament_id=tournament_id)
        tournament = self._tournaments_service.require_tournament(tournament_id=tournament_id)

        if tournament.status == TournamentStatus.DRAFT:
            raise NotFoundException("Registration not found.")

        standings = (
            self._repo.list_standings(tournament_id=tournament_id)
            if tournament.status == TournamentStatus.FINISHED
            else []
        )

        return RegisteredTournament(
            tournament=tournament, registration=registration, standings=standings
        )

    def list_my_registrations(self, user: User) -> list[PlayerRegistration]:
        """List every registration of the logged-in user, latest first

        Args:
            user (User): logged-in user
        Returns:
            list[PlayerRegistration]: registrations with a summary of the
                tournament each one is for, empty when the user never played
        Raises:
            ForbiddenException: the account is an organizer, and the two
                profiles are mutually exclusive
        """
        if self._organizers_service.get_profile(user=user):
            raise ForbiddenException("An organizer account has no player registrations.")

        player: Optional[Player] = self._players_repo.get_by_user_id(user_id=user.id)

        # The profile is only created by the first registration, so an account
        # that never signed up has nothing to list rather than nothing to find.
        if not player:
            return []

        return self._repo.list_by_player(player_id=player.id)

    def cancel_own_registration(
        self, user: User, tournament_id: int, *, tasks: TaskScheduler
    ) -> None:
        """Give the seat of the logged-in user back

        The seat that opens is offered to the first of the waitlist, at once. A seat paid
        through Mercado Pago is refunded in full right after the cancellation is stored, and
        a refund that fails neither undoes the cancellation nor changes the answer.

        Args:
            user (User): logged-in user
            tournament_id (int): tournament id
            tasks (TaskScheduler): scheduler that mails the player who gets the offer
                after the response
        Raises:
            NotFoundException: the tournament or the registration does not exist
            ConflictException: the tournament already started, ended or was
                cancelled, or the registration was already cancelled
        """
        tournament = self._tournaments_service.require_tournament(tournament_id=tournament_id)
        registration = self._require_own_registration(user=user, tournament_id=tournament.id)

        # The column, not the clock: a tournament whose registrations closed but
        # that nobody started yet still gives the seat back, as the front does.
        if tournament.status in _FIELD_SETTLED_STATUSES:
            raise ConflictException(
                "This tournament already started, ended or was cancelled: "
                "the registration can no longer be given back."
            )

        if registration.status == RegistrationStatus.CANCELLED:
            raise ConflictException("This registration was already cancelled.")

        freed_a_seat = registration.occupies_seat(now(), starts_at=tournament.starts_at)

        logger.info("Cancelling registration %s.", registration.id)
        cancelled = self._repo.update_status(
            registration_id=registration.id, status=RegistrationStatus.CANCELLED
        )

        if freed_a_seat:
            self._offer_quietly(tournament_id=tournament.id, tasks=tasks)

        self._refund_given_back_seat(
            registration=cancelled, tournament=tournament, reason=RefundReason.PLAYER_CANCELLED
        )

    def accept_seat(self, user: User, tournament_id: int) -> Registration:
        """Accept the seat that was offered to the logged-in user, in a free tournament

        In a paid tournament accepting is paying, through the checkout.

        Args:
            user (User): logged-in user
            tournament_id (int): tournament id
        Returns:
            Registration: registration with the seat, requiring a decklist or confirmed
        Raises:
            NotFoundException: the tournament or the registration does not exist
            ConflictException: the registration holds no offer, the tournament is
                paid, the tournament started, was cancelled or is past its decklist
                deadline (which cancels the registration), or the 30 minutes ran out
                (which cancels it too)
        """
        own = self._require_own_registration(user=user, tournament_id=tournament_id)
        tournament = self._tournaments_service.require_tournament(tournament_id=tournament_id)

        if own.status != RegistrationStatus.HELD:
            raise ConflictException(_not_offered(own.status))

        if tournament.entry_fee > 0:
            raise ConflictException("Neste torneio, a vaga é confirmada com o pagamento.")

        try:
            registration = self._lock(own)

            if registration.status != RegistrationStatus.HELD:
                raise ConflictException(_not_offered(registration.status))

            tournament = self._require_payable(registration)
            status = self._paid_status(tournament)

            logger.info("Registration %s accepted the seat, now %s.", registration.id, status.value)
            accepted = self._repo.update_status(registration_id=registration.id, status=status)
        finally:
            # A refusal that wrote nothing still holds the two locks.
            self._repo.release()

        if status == RegistrationStatus.CONFIRMED:
            self._notify_confirmed(registration=accepted, tournament=tournament)

        return accepted

    def decline_seat(self, user: User, tournament_id: int, *, tasks: TaskScheduler) -> None:
        """Refuse the seat that was offered to the logged-in user

        The player leaves the queue and the seat goes to the next one at once.

        Args:
            user (User): logged-in user
            tournament_id (int): tournament id
            tasks (TaskScheduler): scheduler that mails the next player after the response
        Raises:
            NotFoundException: the tournament or the registration does not exist
            ConflictException: the registration holds no offer
        """
        tournament = self._tournaments_service.require_tournament(tournament_id=tournament_id)
        own = self._require_own_registration(user=user, tournament_id=tournament.id)

        try:
            registration = self._lock(own)

            if registration.status != RegistrationStatus.HELD:
                raise ConflictException(_not_offered(registration.status))

            logger.info("Registration %s declined the seat.", registration.id)
            self._repo.update_status(
                registration_id=registration.id, status=RegistrationStatus.CANCELLED
            )
        finally:
            self._repo.release()

        self._offer_quietly(tournament_id=tournament.id, tasks=tasks)

    def create_checkout(self, user: User, tournament_id: int) -> str:
        """Open the Mercado Pago checkout of the seat of the logged-in user

        The player pays the entry fee plus the service fee to the account of
        the store, and the service fee goes to the platform as the marketplace
        fee. A registration keeps the reference of its first checkout, so a payment
        from any of its tabs finds the seat, and the preference stops taking payments
        (the Pix included) at the later of the end of the hold and 30 minutes from
        now: the gateway takes no shorter Pix, and one made inside the hold keeps
        the seat until it is paid or runs out.

        The registration is checked under the same locks and with the same
        refusals as the payment itself: a seat that could not be paid now is
        not offered for payment.

        Args:
            user (User): logged-in user
            tournament_id (int): tournament id
        Returns:
            str: checkout url
        Raises:
            NotFoundException: the tournament or the registration does not exist
            ConflictException: the tournament is free and takes no payment;
                the store has no Mercado Pago account, or lost the connection to
                it (reason `payment_account_missing` or `payment_account_disconnected`,
                the latter also when the gateway answers 401 or 403 to the checkout);
                the registration is neither holding
                a seat nor awaiting payment; the tournament already started,
                was cancelled or is past its decklist deadline, which cancels
                it; or its deadline passed: an offer or a payment due is
                cancelled, unless a payment made inside it is still being
                confirmed (reason `payment_under_review`); or a payment of the
                registration is in progress, a Pix waiting or a card in analysis (reason
                `payment_in_progress`, answered before the gateway is asked anything)
            ExternalServiceException: 503 when the payment gateway is unreachable
        """
        own = self._require_own_registration(user=user, tournament_id=tournament_id)
        tournament = self._tournaments_service.require_tournament(tournament_id=tournament_id)

        if tournament.entry_fee == 0:
            raise ConflictException("This tournament takes no payment.")

        # What the webhook last said, never the gateway: a Pix waiting or a card in analysis
        # is not paid twice.
        if own.payment_in_progress(now()):
            raise ConflictException(
                self._in_progress_message(own), reason=PAYMENT_IN_PROGRESS_REASON
            )

        access_token = self._payment_accounts_service.require_access_token(
            company_id=tournament.company.id
        )
        # The gateway is asked before the lock, never inside it.
        dead_reference = self._reference_with_no_live_payment(own, tournament)

        try:
            registration = self._lock(own)
            tournament = self._require_payable(registration, dead_reference=dead_reference)
            payment_reference = registration.payment_reference or str(uuid4())

            logger.info("Opening a checkout for registration %s.", registration.id)

            if not registration.payment_reference:
                registration = self._repo.set_payment_reference(
                    registration_id=registration.id, payment_reference=payment_reference
                )
        finally:
            # A refusal that wrote nothing still holds the two locks.
            self._repo.release()

        notification_url = ApiConfig.mercado_pago_notification_url()

        try:
            preference = self._mercado_pago_client.create_registration_preference(
                access_token=access_token,
                title=f"Inscrição - {tournament.name}",
                unit_price=total_due(tournament.entry_fee) / 100,
                marketplace_fee=service_fee(tournament.entry_fee) / 100,
                external_reference=payment_reference,
                back_url=f"{ApiConfig.app_link()}/campeonatos/{tournament.id}/pagamento",
                notification_url=(
                    f"{notification_url}?company_id={tournament.company.id}"
                    if notification_url
                    else None
                ),
                expires_at=max(
                    registration.held_until, now() + _PIX_MINIMUM_VALIDITY
                ).replace(tzinfo=APP_TIMEZONE),
            )
        except requests.RequestException as exc:
            logger.error("Mercado Pago checkout failed: %s", exc)
            # A 401 or a 403 means the store took the platform's access back.
            refusal = self._payment_accounts_service.disconnect_on_refusal(
                company_id=tournament.company.id, error=exc, access_token=access_token
            )

            if refusal:
                raise refusal from exc

            raise ExternalServiceException(
                "The payment gateway is unavailable. Try again later."
            ) from exc

        return preference["init_point"]

    @staticmethod
    def _in_progress_message(registration: Registration) -> str:
        """What to tell a player whose payment is on its way, a Pix or a card.

        Args:
            registration (Registration): registration with a payment in progress
        Returns:
            str: the Pix message with the hour it expires, or the one of the card in analysis
        """
        if registration.last_payment_status != "pending":
            return _CARD_IN_PROGRESS

        if registration.last_payment_expires_at is None:
            return _PIX_IN_PROGRESS_NO_TIME

        return _PIX_IN_PROGRESS.format(until=f"{registration.last_payment_expires_at:%H:%M}")

    def confirm_payment(self, *, company_id: int, payment_id: str) -> Optional[Registration]:
        """Pay for the seat a Mercado Pago payment of a store was made for

        The payment is read back from the gateway with the token of the store,
        never taken from the notification. An approved payment that cannot pay
        a seat is refunded at once: one of a stale checkout that matches no
        registration, one of the wrong amount, and one the seat cannot take
        any more — the hold expired, the tournament started or was cancelled.
        The outcome of the refund is stored on the registration when there is
        one.

        Args:
            company_id (int): store the notification names
            payment_id (str): payment id received on the webhook
        Returns:
            Optional[Registration]: the paid registration, None when the
                payment changed nothing or was refunded
        Raises:
            ExternalServiceException: 503 when the payment gateway is
                unreachable, so the gateway resends the notification later
        """
        try:
            access_token = self._payment_accounts_service.require_access_token(
                company_id=company_id
            )
        except ConflictException as exc:
            # Resending will not bring the account back, so this is answered
            # as handled and left to be resolved by hand.
            logger.error("Payment %s of company %s cannot be read: %s",
                         payment_id, company_id, exc.error_message)
            return None

        payment = self._read_payment(payment_id=payment_id, access_token=access_token)

        if not payment:
            logger.info("Payment %s is not approved, nothing to confirm.", payment_id)
            return None

        registration = self._repo.get_by_payment_reference(
            payment_reference=payment.get("external_reference")
        )

        approved = payment.get("status") == "approved"

        if not registration:
            if approved:
                # A checkout of a registration that was revived since (a revival starts
                # over with no reference), so the money pays for no seat.
                logger.error("Approved payment %s matches no registration, refunding it.",
                             payment_id)
                self._refund_payment(company_id=company_id, payment_id=payment_id)
            else:
                logger.info("Payment %s is not approved, nothing to confirm.", payment_id)

            return None

        tournament = self._tournaments_service.require_tournament(
            tournament_id=registration.tournament_id
        )

        # The company comes from the query string, which the signature does
        # not cover: a payment only pays a seat of the store that received it.
        if tournament.company.id != company_id:
            logger.error("Payment %s of company %s is for a tournament of company %s.",
                         payment_id, company_id, tournament.company.id)
            return None

        self._remember_payment_state(
            registration=registration, payment=payment, payment_id=payment_id
        )

        if not approved:
            logger.info("Payment %s is not approved, nothing to confirm.", payment_id)
            return None

        # In cents, so a float of reais cannot miss by a rounding error. The
        # entry fee cannot change once registrations open, so this is the
        # amount the checkout charged.
        paid_cents = round(float(payment.get("transaction_amount") or 0) * 100)
        if paid_cents != total_due(tournament.entry_fee):
            logger.error("Payment %s paid %s cents for a seat of %s, refunding it.",
                         payment_id, paid_cents, total_due(tournament.entry_fee))
            self._refund_payment(
                company_id=company_id,
                payment_id=payment_id,
                registration=registration,
                tournament=tournament,
                reason=RefundReason.WRONG_AMOUNT,
            )
            return None

        paid_at = payment_created_at(payment)
        # Without the hour of the payment the gateway is asked, before the lock.
        dead_reference = (
            self._reference_with_no_live_payment(registration, tournament)
            if paid_at is None
            else None
        )

        try:
            return self._pay(
                registration,
                payment_id=payment_id,
                paid_at=paid_at,
                dead_reference=dead_reference,
            )
        except ConflictException as refusal:
            logger.info("Payment %s refused (%s), refunding it.", payment_id,
                        refusal.error_message)
            reason = getattr(refusal, "refund_reason", RefundReason.REGISTRATION_CLOSED)
        finally:
            # A refusal that wrote nothing still holds the two locks.
            self._repo.release()

        self._refund_payment(
            company_id=company_id,
            payment_id=payment_id,
            registration=registration,
            tournament=tournament,
            reason=reason,
        )

        return None

    def _remember_payment_state(
        self, *, registration: Registration, payment: dict, payment_id: str
    ) -> None:
        """Store the state the webhook found a payment in, whatever it is.

        This is what keeps the "Pagar" button off while a Pix waits or a card is in
        analysis, and what turns it back on when the payment is refused or runs out. A
        failure to store is logged and never stops the confirmation.

        Args:
            registration (Registration): registration the payment's reference belongs to
            payment (dict): payment as the gateway answers it
            payment_id (str): payment id
        """
        try:
            self._repo.set_payment_state(
                registration_id=registration.id,
                status=str(payment.get("status"))[:16],
                payment_id=str(payment_id),
                created_at=payment_created_at(payment),
                expires_at=payment_expires_at(payment),
            )
        except RepositoryException as exc:
            logger.error("Could not store the state of payment %s: %s", payment_id, exc)

    def _refund_payment(
        self,
        *,
        company_id: int,
        payment_id: str,
        registration: Optional[Registration] = None,
        tournament: Optional[Tournament] = None,
        reason: Optional[RefundReason] = None,
    ) -> bool:
        """Refund a payment that pays no seat, store how it went and tell the player.

        The player is told only of a refund the gateway accepted. The key is the same for
        every path that refunds the payment, so two of them make one refund at the gateway.

        Args:
            company_id (int): store that received the payment
            payment_id (str): payment to refund
            registration (Optional[Registration]): the registration it was
                for, None when it matches none
            tournament (Optional[Tournament]): its tournament
            reason (Optional[RefundReason]): why it is refunded
        Returns:
            bool: True when the gateway accepted the refund
        """
        refunded = self._payment_accounts_service.refund(
            company_id=company_id,
            payment_id=payment_id,
            idempotency_key=f"refund-{payment_id}",
        )

        if registration:
            changed = self._repo.set_refund(
                registration_id=registration.id,
                payment_id=payment_id,
                refund_status=RefundStatus.REFUNDED if refunded else RefundStatus.FAILED,
                refund_reason=reason.value if reason else None,
            )

            # A second delivery of the same notification finds the row already refunded
            # and changes nothing, so the player is told once. A row that keeps another
            # payment (a duplicate, a wrong amount, a stale payment after a cancellation)
            # never changes, so it tells on every delivery that gets its refund through:
            # it is told once only when Mercado Pago refuses the second refund.
            other_payment = registration.payment_id and registration.payment_id != payment_id

            if (changed or other_payment) and refunded and reason and tournament:
                self._refund_notices.tell(
                    registration=registration, tournament=tournament, reason=reason
                )

        return refunded

    def _refund_given_back_seat(
        self, *, registration: Registration, tournament: Tournament, reason: RefundReason
    ) -> Optional[bool]:
        """Refund the payment of a seat that was just given back, after the cancellation.

        Runs once the cancellation is stored and no lock is held, on the row the cancellation
        stored: a payment the webhook applied while it was being cancelled is refunded too.
        Nothing to do for a registration with no payment applied (free, held, awaiting
        payment) or whose refund was already made or failed (a failed one is resolved by
        hand). A refund that fails, or that cannot be stored, is logged and never undoes the
        cancellation.

        Args:
            registration (Registration): the registration as the cancellation stored it
            tournament (Tournament): its tournament
            reason (RefundReason): why it is refunded
        Returns:
            Optional[bool]: True when the gateway accepted the refund, False when it refused or
                the refund could not be stored, None when there was nothing to refund
        """
        if not registration.payment_id or registration.refund_status is not None:
            return None

        try:
            return self._refund_payment(
                company_id=tournament.company.id,
                payment_id=registration.payment_id,
                registration=registration,
                tournament=tournament,
                reason=reason,
            )
        except RepositoryException as exc:
            logger.error("Could not store the refund of registration %s: %s", registration.id, exc)

            return False

    def refund_given_back_seat(self, *, registration_id: int) -> Optional[bool]:
        """Refund a seat given back whose refund never happened, for the daily job.

        The row is read again: one signed up again, or refunded since the job listed it, is
        left alone, and so is one the start refunded as store credit for a missing decklist
        (never money too). Who gave the seat back is not stored, so the reason is a neutral one.

        Args:
            registration_id (int): the cancelled registration
        Returns:
            Optional[bool]: True when the gateway accepted the refund, False when it refused or
                the refund could not be stored, None when there is nothing to refund any more
        Raises:
            NotFoundException: the registration or its tournament does not exist
            RepositoryException: when the registration cannot be read
        """
        registration = self._repo.get_by_id(registration_id=registration_id)

        if not registration:
            raise NotFoundException("Registration not found.")

        if registration.status != RegistrationStatus.CANCELLED:
            return None

        if self._repo.has_decklist_credit(
            tournament_id=registration.tournament_id, player_id=registration.player.id
        ):
            return None

        tournament = self._tournaments_service.require_tournament(
            tournament_id=registration.tournament_id
        )

        return self._refund_given_back_seat(
            registration=registration,
            tournament=tournament,
            reason=RefundReason.REGISTRATION_CANCELLED,
        )

    def refund_duplicate_payment(self, *, registration_id: int, payment_id: str) -> Optional[bool]:
        """Refund a second approved payment of a seat the webhook did not catch.

        The registration keeps the payment it holds, read again here: when it holds no
        payment any more (signed up again) or holds this very one, nothing is refunded. The
        player is told when the gateway accepts the refund.

        Args:
            registration_id (int): registration the payment was made for
            payment_id (str): the payment that is not the one the registration holds
        Returns:
            Optional[bool]: True when the gateway accepted the refund, False when it refused,
                None when there is nothing to refund (no payment held, or this is the one that
                pays the seat)
        Raises:
            NotFoundException: the registration or its tournament does not exist
            RepositoryException: when the registration cannot be read
        """
        registration = self._repo.get_by_id(registration_id=registration_id)

        if not registration:
            raise NotFoundException("Registration not found.")

        if not registration.payment_id or registration.payment_id == payment_id:
            return None

        tournament = self._tournaments_service.require_tournament(
            tournament_id=registration.tournament_id
        )

        return self._refund_payment(
            company_id=tournament.company.id,
            payment_id=payment_id,
            registration=registration,
            tournament=tournament,
            reason=RefundReason.DUPLICATE_PAYMENT,
        )

    def _read_payment(self, *, payment_id: str, access_token: str) -> Optional[dict]:
        """Read a payment from the gateway with the token of the store.

        Args:
            payment_id (str): payment id
            access_token (str): token of the store
        Returns:
            Optional[dict]: the payment, None when the gateway does not know it
        Raises:
            ExternalServiceException: 503 when the gateway is unreachable
        """
        try:
            return self._mercado_pago_client.get_payment(
                payment_id=payment_id, access_token=access_token
            )
        except requests.RequestException as exc:
            # An unknown payment is an answer, not an outage: a 503 would make
            # the gateway resend it forever.
            if (
                isinstance(exc, requests.HTTPError)
                and exc.response is not None
                and exc.response.status_code == HTTPStatus.NOT_FOUND
            ):
                logger.warning("Payment %s is unknown to the gateway.", payment_id)
                return None

            logger.error("Mercado Pago payment %s could not be read: %s", payment_id, exc)
            raise ExternalServiceException(
                "The payment gateway is unavailable. Try again later."
            ) from exc

    def _lock(self, own: Registration) -> Registration:
        """Lock the tournament, then the registration, and read it again.

        The transaction is left open: the caller ends it with its write or
        with release.

        Args:
            own (Registration): registration as first read
        Returns:
            Registration: registration as it stands under the lock
        Raises:
            NotFoundException: the registration is gone
        """
        registration = self._repo.lock_for_payment(
            registration_id=own.id, tournament_id=own.tournament_id
        )

        if not registration:
            raise NotFoundException("Registration not found.")

        return registration

    def _pay(
        self,
        own: Registration,
        *,
        payment_id: str,
        paid_at: Optional[datetime] = None,
        dead_reference: Optional[str] = None,
    ) -> Registration:
        """Pay for a registration under the locks of its tournament and itself.

        The tournament row and the registration row are locked before either
        status is read, so paying cannot race the start of the tournament —
        a payment landing just after the decklist refund ran would owe a
        list nobody refunds — nor a second notification of the same payment.

        Args:
            own (Registration): registration the payment is for, as first read
            payment_id (str): id of the approved payment
            paid_at (Optional[datetime]): when the gateway says the payment was created;
                a payment created inside the deadline pays the seat even when the
                approval comes after it
            dead_reference (Optional[str]): see _require_payable
        Returns:
            Registration: registration as stored after the payment
        Raises:
            NotFoundException: the registration is gone
            ConflictException: the payment is refused, see _require_payable; or the
                tournament has no seat left for it, which is logged as an error
        """
        registration = self._lock(own)

        # Checked under the lock: two deliveries of the same notification
        # would otherwise both find the seat unpaid, and the second one would
        # refund the payment that paid it.
        if registration.payment_id == payment_id:
            logger.info("Payment %s was already applied.", payment_id)
            return registration

        tournament = self._require_payable(
            registration, paid_at=paid_at, dead_reference=dead_reference
        )

        # A seat kept for a late payment was counted as taken by every sign-up, so
        # this never fails unless something let the tournament go over: the money
        # goes back rather than confirm one player more than the tournament holds.
        # It does fail for a revived registration whose seat was given to somebody else.
        taken = self._repo.count_seats_taken_by_others(
            tournament_id=tournament.id, registration_id=registration.id, now=now()
        )

        if taken >= tournament.max_players:
            logger.error(
                "Tournament %s would exceed its %s seats with the payment %s of "
                "registration %s, refusing it.",
                tournament.id,
                tournament.max_players,
                payment_id,
                registration.id,
            )
            raise _PaymentRefused(
                "This tournament has no seat left for this payment.",
                RefundReason.SEAT_TAKEN
                if registration.lost_to_deadline()
                else RefundReason.TOURNAMENT_FULL,
            )

        status = self._paid_status(tournament)

        logger.info("Registration %s paid, now %s.", registration.id, status.value)
        paid = self._repo.mark_paid(
            registration_id=registration.id, status=status, payment_id=payment_id
        )

        if status == RegistrationStatus.CONFIRMED:
            self._notify_confirmed(registration=registration, tournament=tournament)

        return paid

    def _require_payable(
        self,
        registration: Registration,
        *,
        paid_at: Optional[datetime] = None,
        dead_reference: Optional[str] = None,
    ) -> Tournament:
        """Refuse a registration locked for payment that cannot be paid now.

        Args:
            registration (Registration): registration as read under the lock
            paid_at (Optional[datetime]): when the payment being applied was created,
                None for a checkout being opened
            dead_reference (Optional[str]): the checkout reference the gateway was asked
                about before the lock and found with no live payment, None when it was
                not asked or one is alive. The gateway is never asked under the lock:
                a reference that is not this one is treated as under review.
        Returns:
            Tournament: its tournament, read under the lock
        Raises:
            ConflictException: the registration is neither holding a seat nor
                awaiting payment; the tournament already started, was
                cancelled or is past its decklist deadline, which cancels it;
                or its deadline passed: an offer or a payment due is
                cancelled, unless a checkout is open and the gateway was not found
                with no live payment before the lock (the answer then says it is
                under review, reason `payment_under_review`). A registration the job
                cancelled for its deadline passes when `paid_at` is inside it (revived).
        """
        # Read only now: while the lock is held nothing starts or cancels it.
        tournament = self._tournaments_service.require_tournament(
            tournament_id=registration.tournament_id
        )
        reference = now()
        refusal = self._payment_refusal(tournament, reference)

        # Starting the tournament already cancelled whoever had not paid, so
        # the answer names the start instead of the status it left behind.
        if refusal and registration.status == RegistrationStatus.CANCELLED:
            raise _PaymentRefused(refusal, self._refusal_reason(tournament))

        # The job cancelled it for the deadline, but the payment was made inside it: the
        # gateway had not shown the payment to the search yet. The caller checks the seat.
        if (
            registration.lost_to_deadline()
            and paid_at is not None
            and paid_at <= registration.held_until
        ):
            logger.info(
                "Registration %s was cancelled for its deadline %s, and payment created at %s "
                "was made inside it: reviving it.",
                registration.id,
                registration.held_until,
                paid_at,
            )

            return tournament

        if registration.status not in DEADLINE_STATUSES:
            raise _PaymentRefused(
                "Only a held seat or a registration awaiting payment can be paid.",
                self._reason_for_a_closed_registration(registration),
            )

        if refusal:
            logger.info(
                "Registration %s paid in tournament %s, which takes no payment.",
                registration.id,
                tournament.id,
            )
            self._repo.update_status(
                registration_id=registration.id, status=RegistrationStatus.CANCELLED
            )
            raise _PaymentRefused(refusal, self._refusal_reason(tournament))

        if not registration.has_valid_hold(reference):
            created_inside = (
                paid_at is not None
                and registration.held_until is not None
                and paid_at <= registration.held_until
            )

            if created_inside:
                logger.info(
                    "Registration %s: payment created at %s, inside the deadline %s.",
                    registration.id,
                    paid_at,
                    registration.held_until,
                )
            elif (
                paid_at is None
                and registration.payment_reference
                and registration.held_until is not None
                and registration.held_until + PAYMENT_GRACE >= reference
            ):
                # The click of the player, or a payment with no date: inside the grace the
                # job still keeps the seat, so nothing is cancelled and a payment made inside
                # the deadline can still come. The same border as the SQL of the job.
                raise _PaymentRefused(
                    _PAYMENT_UNDER_REVIEW, RefundReason.LATE_PAYMENT, PAYMENT_UNDER_REVIEW_REASON
                )
            elif (
                paid_at is None
                and tournament.entry_fee > 0
                and registration.payment_reference
                and registration.payment_reference != dead_reference
            ):
                raise ConflictException(
                    _PAYMENT_UNDER_REVIEW, reason=PAYMENT_UNDER_REVIEW_REASON
                )
            else:
                self._expire(registration=registration)

        return tournament

    def _reference_with_no_live_payment(
        self, registration: Registration, tournament: Tournament
    ) -> Optional[str]:
        """Ask the gateway about an overdue checkout, outside any lock.

        Args:
            registration (Registration): registration as first read
            tournament (Tournament): its tournament
        Returns:
            Optional[str]: its checkout reference when the deadline passed and no
                payment created inside it is alive; None when there is nothing to
                ask, or one is alive, or nobody could say
        """
        if (
            registration.status not in DEADLINE_STATUSES
            or registration.has_valid_hold(now())
            or self._payment_alive(registration, tournament)
        ):
            return None

        return registration.payment_reference

    def _payment_alive(self, registration: Registration, tournament: Tournament) -> bool:
        """Whether a payment created inside the deadline is still alive for this seat.

        The deadline is the hour of the payment, not the hour of its approval: a
        Pix or a card under review at the gateway keeps the seat until it is
        resolved. An approved, pending, in-process or authorized payment created
        up to `held_until` does; a rejected, cancelled or refunded one does not.
        When the gateway cannot be asked (it is unreachable, answered something that is not
        a list of payments, or the renewal of the token of the store was refused) the seat
        is not let go (the next pass asks again); past 24 hours of that the log says so as
        an error. Only the job and the player's own click on a checkout ask: the sign-up, a
        cancellation, a refusal and the removal by the organizer never do.

        Args:
            registration (Registration): held or awaiting payment, past its deadline
            tournament (Tournament): its tournament
        Returns:
            bool: True when the seat must be kept for a payment still alive, or
                when nobody could say
        """
        if (
            not registration.payment_reference
            or registration.held_until is None
            or tournament.entry_fee == 0
        ):
            return False

        try:
            access_token = self._payment_accounts_service.require_access_token(
                company_id=tournament.company.id
            )
            payments = self._mercado_pago_client.search_payments(
                external_reference=registration.payment_reference, access_token=access_token
            )
        except (requests.RequestException, ExternalServiceException, ConflictException) as exc:
            # A refused renewal of the token (ConflictException) is a failed query as
            # well: it must not let go of the seat of somebody who paid.
            reason = exc.error_message if isinstance(exc, ConflictException) else exc
            silent_for = now() - registration.held_until
            level = logging.ERROR if silent_for >= _UNREACHABLE_ERROR_AFTER else logging.WARNING
            logger.log(
                level,
                "Registration %s: the gateway could not be asked about its payments "
                "for %s, the seat is kept: %s",
                registration.id,
                silent_for,
                reason,
            )
            return True

        for payment in payments:
            if not isinstance(payment, dict):
                logger.warning(
                    "Registration %s: the gateway listed a payment that is not an object.",
                    registration.id,
                )
                continue

            created = payment_created_at(payment)

            if (
                payment.get("status") in _LIVE_PAYMENT_STATUSES
                and created is not None
                and created <= registration.held_until
            ):
                return True

        return False

    def _notify_confirmed(self, registration: Registration, tournament: Tournament) -> None:
        """Tell the player the seat is confirmed, by payment or by the decklist.

        Args:
            registration (Registration): registration just confirmed
            tournament (Tournament): its tournament
        """
        self._notify_quietly(
            user_id=registration.player.user_id,
            notification_type=NotificationType.REGISTRATION_CONFIRMED,
            title="Inscrição confirmada",
            body=f"Sua vaga em {tournament.name} está confirmada.",
            link=f"/campeonatos/{tournament.id}",
        )

    @staticmethod
    def _reason_for_a_closed_registration(registration: Registration) -> RefundReason:
        """Why a payment for a registration that is not waiting for one goes back.

        Args:
            registration (Registration): registration neither held nor awaiting payment
        Returns:
            RefundReason: a duplicate when it is already paid, late when the job cancelled it
                for its deadline, otherwise the registration was simply closed
        """
        if registration.status in PAID_STATUSES:
            return RefundReason.DUPLICATE_PAYMENT

        if registration.lost_to_deadline():
            return RefundReason.LATE_PAYMENT

        return RefundReason.REGISTRATION_CLOSED

    @staticmethod
    def _refusal_reason(tournament: Tournament) -> RefundReason:
        """Why a payment the tournament refuses goes back.

        Args:
            tournament (Tournament): tournament that takes no payment
        Returns:
            RefundReason: cancelled by the organizer, or too late (started, past the decklist)
        """
        if tournament.status == TournamentStatus.CANCELLED:
            return RefundReason.TOURNAMENT_CANCELLED

        return RefundReason.LATE_PAYMENT

    @staticmethod
    def _payment_refusal(tournament: Tournament, reference: datetime) -> Optional[str]:
        """Why a tournament takes no payment at all right now, if it does not.

        Args:
            tournament (Tournament): tournament of the seat being paid
            reference (datetime): reference time of the payment
        Returns:
            Optional[str]: the refusal, None when the tournament takes payments
        """
        if tournament.status in UNPAYABLE_TOURNAMENTS:
            return UNPAYABLE_TOURNAMENTS[tournament.status]

        if tournament.decklist_closed(reference):
            return _DECKLIST_CLOSED_REFUSAL

        return None

    @staticmethod
    def _gave_the_seat_back(registration: Registration, reference: datetime) -> bool:
        """Whether an existing registration can be revived by signing up again.

        The gateway is never asked here: an overdue registration with a checkout
        open keeps its seat until the job decides, so signing up again waits for it.

        Args:
            registration (Registration): the row the player already has
            reference (datetime): reference time of the new sign-up
        Returns:
            bool: True when it was cancelled, or its payment deadline passed
                and no checkout was ever opened
        """
        if registration.status == RegistrationStatus.CANCELLED:
            return True

        return (
            registration.status == RegistrationStatus.AWAITING_PAYMENT
            and not registration.has_valid_hold(reference)
            and not registration.payment_reference
        )

    @staticmethod
    def _paid_status(tournament: Tournament) -> RegistrationStatus:
        """Where a paid seat lands, which is also where a free one starts.

        Args:
            tournament (Tournament): tournament of the seat
        Returns:
            RegistrationStatus: requiring a decklist when the tournament
                demands one, confirmed otherwise
        """
        if tournament.requires_decklist:
            return RegistrationStatus.REQUIRES_DECKLIST

        return RegistrationStatus.CONFIRMED

    def _expire(self, registration: Registration) -> None:
        """Undo a registration whose deadline passed, and refuse the payment or the acceptance.

        A seat offered from the waitlist that ran out leaves the queue.

        Args:
            registration (Registration): registration held or awaiting payment
        Raises:
            ConflictException: always, saying where the registration went
        """
        if registration.status == RegistrationStatus.HELD:
            logger.info("The offer of registration %s expired.", registration.id)
            self._repo.update_status(
                registration_id=registration.id, status=RegistrationStatus.CANCELLED
            )
            raise _PaymentRefused(_OFFER_EXPIRED, RefundReason.LATE_PAYMENT)

        logger.info("The payment deadline of registration %s passed.", registration.id)
        self._repo.update_status(
            registration_id=registration.id, status=RegistrationStatus.CANCELLED
        )
        raise _PaymentRefused(
            "The payment deadline is over and the registration was cancelled.",
            RefundReason.LATE_PAYMENT,
        )

    def get_my_decklist(self, user: User, tournament_id: int) -> Decklist:
        """Get the decklist of the logged-in user in a tournament, draft or sent

        No deadline here: past it, the screen still shows the list, read-only.

        Args:
            user (User): logged-in user
            tournament_id (int): tournament id
        Returns:
            Decklist: the stored list, or an empty one when none was saved yet
        Raises:
            NotFoundException: the registration or the tournament does not exist
            ConflictException: the tournament takes no decklist
        """
        registration = self._require_own_registration(user=user, tournament_id=tournament_id)
        tournament = self._tournaments_service.require_tournament(tournament_id=tournament_id)
        self._require_decklist_tournament(tournament)

        decklist = self._repo.get_decklist(registration_id=registration.id) or Decklist(
            registration_id=registration.id
        )

        return self._card_images_service.localize(tournament.game, decklist)

    def save_my_decklist(
        self,
        user: User,
        tournament_id: int,
        *,
        cards: list[DecklistCard],
        saved_at: Optional[int] = None,
        tasks: Optional[TaskScheduler] = None,
    ) -> Decklist:
        """Save the decklist of the logged-in user as a draft

        Neither sends it nor moves the registration. Only while the list is
        owed: once sent, it changes by sending again.

        Args:
            user (User): logged-in user
            tournament_id (int): tournament id
            cards (list[DecklistCard]): the whole list, replacing the stored one
            saved_at (Optional[int]): browser clock of the change, in
                milliseconds; not newer than the stored one, nothing is written
                and the stored list is answered (see Decklist.takes_draft)
            tasks (Optional[TaskScheduler]): queue that downloads the pictures
                of its cards after the response
        Returns:
            Decklist: decklist as stored
        Raises:
            NotFoundException: the registration or the tournament does not exist
            ConflictException: see _require_decklist_open; also a list already
                sent (reason `decklist_already_sent`)
            UnprocessableException: a card in a section the game has not
        """
        return self._write_decklist(
            user, tournament_id, cards=cards, submit=False, tasks=tasks, saved_at=saved_at
        )

    def submit_my_decklist(
        self,
        user: User,
        tournament_id: int,
        *,
        cards: Optional[list[DecklistCard]] = None,
        tasks: Optional[TaskScheduler] = None,
    ) -> Decklist:
        """Send the decklist of the logged-in user, which confirms the registration

        Sending again before the deadline is allowed and only moves
        `submitted_at`: the registration is confirmed already.

        Args:
            user (User): logged-in user
            tournament_id (int): tournament id
            cards (Optional[list[DecklistCard]]): the list to send; the stored
                draft is sent when omitted
            tasks (Optional[TaskScheduler]): queue that downloads the pictures
                of its cards after the response
        Returns:
            Decklist: decklist as stored, with its `submitted_at`
        Raises:
            NotFoundException: the registration or the tournament does not exist
            ConflictException: see _require_decklist_open; also a Main under
                the minimum of the game (reason `decklist_too_small`), or cards
                outside the card format (reason `decklist_out_of_format`)
            UnprocessableException: a card in a section the game has not
            BadGatewayException: the card API could not be asked (reason
                `card_api_unavailable`)
        """
        return self._write_decklist(user, tournament_id, cards=cards, submit=True, tasks=tasks)

    def _write_decklist(
        self,
        user: User,
        tournament_id: int,
        *,
        cards: Optional[list[DecklistCard]],
        submit: bool,
        tasks: Optional[TaskScheduler],
        saved_at: Optional[int] = None,
    ) -> Decklist:
        """Write the decklist under the locks of its tournament and registration.

        The same locks a payment takes, so sending cannot race the start of the
        tournament: a list landing just after the start cancelled and refunded
        the registration would confirm a seat nobody holds any more.

        A send goes to the card APIs before it takes the locks: a slow API
        would otherwise hold every payment of the tournament for as long as it
        takes. The order is the registration, the tournament, the size of the
        Main, the APIs, the locks, the write; the refusals of the locks still
        come first for a tournament that closed or a list already sent.

        Args:
            user (User): logged-in user
            tournament_id (int): tournament id
            cards (Optional[list[DecklistCard]]): new list, None keeps the stored one
            submit (bool): whether this sends the list or only saves a draft
            tasks (Optional[TaskScheduler]): queue for the picture downloads
            saved_at (Optional[int]): browser clock of the draft, None on a send
        Returns:
            Decklist: decklist as stored
        Raises:
            NotFoundException: the registration or the tournament does not exist
            ConflictException: see _require_decklist_open
        """
        own = self._require_own_registration(user=user, tournament_id=tournament_id)
        verified = self._verify_before_locking(own, cards) if submit else None

        try:
            registration = self._repo.lock_for_payment(
                registration_id=own.id, tournament_id=own.tournament_id
            )

            if not registration:
                raise NotFoundException("Registration not found.")

            # Read only now: while the lock is held nothing starts or cancels it.
            tournament = self._tournaments_service.require_tournament(
                tournament_id=own.tournament_id
            )
            reference = now()
            stored = self._repo.get_decklist(registration_id=registration.id) or Decklist(
                registration_id=registration.id
            )

            self._require_decklist_open(tournament, registration, stored, reference)
            cards = self._card_images_service.restore(
                tournament.game, stored.cards if cards is None else cards
            )

            if not submit and registration.status == RegistrationStatus.CONFIRMED:
                raise ConflictException(
                    "This decklist was already sent: send it again to change it.",
                    reason=DECKLIST_ALREADY_SENT_REASON,
                )

            require_game_sections(tournament.game, (card.section for card in cards))

            if submit:
                self._require_main_minimum(tournament, cards)
                cards = self._verified_cards(tournament, cards, verified)

            if not submit and not stored.takes_draft(saved_at, now_ms()):
                logger.info(
                    "Dropping an older draft of registration %s (%s, stored %s).",
                    registration.id,
                    saved_at,
                    stored.client_saved_at,
                )
                return self._card_images_service.localize(tournament.game, stored)

            confirms = submit and registration.status == RegistrationStatus.REQUIRES_DECKLIST
            logger.info(
                "Saving the decklist of registration %s (sent: %s).", registration.id, submit
            )

            saved = self._repo.save_decklist(
                Decklist(
                    registration_id=registration.id,
                    cards=cards,
                    submitted_at=reference if submit else None,
                    updated_at=reference,
                    client_saved_at=saved_at,
                ),
                status=RegistrationStatus.CONFIRMED if confirms else None,
            )

            if confirms:
                self._notify_confirmed(registration=registration, tournament=tournament)

            if tasks is not None:
                # After the response: the save never waits on, nor fails by, a picture.
                tasks.add_task(
                    self._card_images_service.download_missing,
                    tournament.game,
                    [card.api_id for card in saved.cards],
                )

            return self._card_images_service.localize(tournament.game, saved)
        finally:
            # A refusal that wrote nothing still holds the two locks.
            self._repo.release()

    def _verify_before_locking(
        self, own: Registration, cards: Optional[list[DecklistCard]]
    ) -> VerifiedList:
        """Check the list of a send against the format, before any lock is taken.

        The same refusals the write makes, in the same order, on what is read
        now without a lock: they decide again under the locks, so a tournament
        that closes in between still answers its own error. In a request every
        repository shares the connection of the request, so the `release` below
        ends the transaction of all of them (this service's and the tournament's)
        before the card APIs are asked, and nothing waits on a lock or holds a
        snapshot while they answer. Outside a request (a job, a test) the
        tournaments service keeps a connection of its own, idle in a transaction
        until it is closed.

        Args:
            own (Registration): registration of the logged-in user
            cards (Optional[list[DecklistCard]]): the list sent, None for the stored draft
        Returns:
            VerifiedList: the list as the server knows it
        Raises:
            NotFoundException: the tournament does not exist
            ConflictException: see _require_decklist_open; a Main under the
                minimum; cards outside the format
            UnprocessableException: a card in a section the game has not
            BadGatewayException: the card API could not be asked
        """
        try:
            tournament = self._tournaments_service.require_tournament(
                tournament_id=own.tournament_id
            )
            stored = self._repo.get_decklist(registration_id=own.id) or Decklist(
                registration_id=own.id
            )

            self._require_decklist_open(tournament, own, stored, now())
            source = self._card_images_service.restore(
                tournament.game, stored.cards if cards is None else cards
            )
            require_game_sections(tournament.game, (card.section for card in source))
            self._require_main_minimum(tournament, source)
        finally:
            self._repo.release()

        return VerifiedList(
            game=tournament.game,
            card_format=tournament.card_format,
            source=source,
            known=self._decklist_format_service.verify(tournament, source),
        )

    def _verified_cards(
        self,
        tournament: Tournament,
        cards: list[DecklistCard],
        verified: Optional[VerifiedList],
    ) -> list[DecklistCard]:
        """The list to write, as the server knows it.

        Under the locks the list is read again. When it is the one that was
        checked before them, that check stands; when somebody changed the
        draft in between, it is checked again, here, and slowly.

        Args:
            tournament (Tournament): tournament as read under the locks
            cards (list[DecklistCard]): the list about to be written
            verified (Optional[VerifiedList]): the check made before the locks
        Returns:
            list[DecklistCard]: the cards to store
        Raises:
            ConflictException: cards outside the format
            BadGatewayException: the card API could not be asked
        """
        if verified and verified.covers(tournament, cards):
            return verified.known

        return self._decklist_format_service.verify(tournament, cards)

    @staticmethod
    def _require_main_minimum(tournament: Tournament, cards: list[DecklistCard]) -> None:
        """Refuse to send a list whose Main is under the minimum of the game.

        Args:
            tournament (Tournament): tournament of the registration
            cards (list[DecklistCard]): list being sent
        Raises:
            ConflictException: too few copies in the Main (reason
                `decklist_too_small`, details `minimum` and `current`), more than
                the game takes where the size is exact (reason `decklist_too_big`,
                details `maximum` and `current`), or more than the Digi-Egg Deck takes
                (reason `digi_egg_deck_too_big`, details `maximum` and `current`)
        """
        rules = DECK_RULES[tournament.game]
        current = rules.main_size(cards)

        if current < rules.main_minimum:
            raise ConflictException(
                f"The main deck has {current} cards and a {tournament.game.value} "
                f"deck needs at least {rules.main_minimum}.",
                reason=DECKLIST_TOO_SMALL_REASON,
                details={"minimum": rules.main_minimum, "current": current},
            )

        if rules.main_exact and current > rules.main_minimum:
            raise ConflictException(
                f"The main deck has {current} cards and a {tournament.game.value} "
                f"deck takes exactly {rules.main_minimum}.",
                reason=DECKLIST_TOO_BIG_REASON,
                details={"maximum": rules.main_minimum, "current": current},
            )

        for section in rules.send_capped:
            size = rules.section_size(cards, section)
            ceiling = rules.maximum(section)

            if ceiling is not None and size > ceiling:
                raise ConflictException(
                    f"The {section.value} deck has {size} cards and a {tournament.game.value} "
                    f"deck takes at most {ceiling}.",
                    reason=DIGI_EGG_DECK_TOO_BIG_REASON,
                    details={"maximum": ceiling, "current": size},
                )

    @staticmethod
    def _require_decklist_tournament(tournament: Tournament) -> None:
        """Refuse a tournament that asks for no decklist.

        Args:
            tournament (Tournament): tournament of the registration
        Raises:
            ConflictException: the tournament takes no decklist
        """
        if not tournament.requires_decklist:
            raise ConflictException("This tournament does not take a decklist.")

    @staticmethod
    def _require_decklist_open(
        tournament: Tournament,
        registration: Registration,
        decklist: Decklist,
        reference: datetime,
    ) -> None:
        """Refuse a save or a send of a decklist the player cannot work on.

        Args:
            tournament (Tournament): tournament of the registration
            registration (Registration): registration of the logged-in user
            decklist (Decklist): its stored list, empty when there is none
            reference (datetime): reference time of the request
        Raises:
            ConflictException: the tournament takes no decklist; its deadline
                passed, or it is no longer open, which ends the deadline early
                (reason `decklist_closed`); or the registration neither owes a
                list nor is confirmed with one already sent
        """
        RegistrationsService._require_decklist_tournament(tournament)

        if tournament.status != TournamentStatus.OPEN or tournament.decklist_closed(reference):
            raise ConflictException(
                "The decklist deadline of this tournament has passed.",
                reason=DECKLIST_CLOSED_REASON,
            )

        if registration.status == RegistrationStatus.REQUIRES_DECKLIST:
            return

        if registration.status == RegistrationStatus.CONFIRMED and decklist.is_submitted():
            return

        raise ConflictException("This registration does not take a decklist.")

    def list_tournament_registrations(
        self,
        organizer: Organizer,
        tournament_id: int,
        *,
        status: Optional[RegistrationStatus] = None,
    ) -> list[Registration]:
        """List who signed up for a tournament of the logged-in organizer

        Args:
            organizer (Organizer): logged-in organizer
            tournament_id (int): tournament id
            status (Optional[RegistrationStatus]): only registrations in this status
        Returns:
            list[Registration]: registrations with their players, oldest first, each with
                the `total_due` of the tournament
        Raises:
            NotFoundException: the tournament does not exist or belongs to someone else
        """
        tournament = self._tournaments_service.get_my_tournament(
            organizer=organizer, tournament_id=tournament_id
        )
        total = total_due(tournament.entry_fee)

        return [
            registration.model_copy(update={"total_due": total})
            for registration in self._repo.list_by_tournament(
                tournament_id=tournament.id, status=status
            )
        ]

    def update_registration(
        self,
        organizer: Organizer,
        tournament_id: int,
        registration_id: int,
        *,
        status: RegistrationStatus,
        tasks: TaskScheduler,
    ) -> Registration:
        """Check a player in, or remove one, in a tournament of the logged-in organizer

        Removing a player frees the seat, which tells the waitlist the same way
        a player giving up their own seat does.

        Args:
            organizer (Organizer): logged-in organizer
            tournament_id (int): tournament id
            registration_id (int): registration id
            status (RegistrationStatus): checked in to wave the player in, or
                cancelled to take the seat back
            tasks (TaskScheduler): scheduler that mails the waitlist after the response
        Returns:
            Registration: registration as stored
        Raises:
            NotFoundException: the tournament belongs to someone else, or the
                registration does not belong to this tournament
            ConflictException: the status is not one the organizer manages, the
                player is not confirmed yet, the seat was already taken back, or
                the tournament already started, ended or was cancelled and the
                player would be removed
        """
        tournament = self._tournaments_service.get_my_tournament(
            organizer=organizer, tournament_id=tournament_id
        )

        if status not in MANAGEABLE_STATUSES:
            raise ConflictException("An organizer can only check in or remove a player.")

        registration = self._repo.get_by_id(registration_id=registration_id)

        if not registration or registration.tournament_id != tournament.id:
            raise NotFoundException("Registration not found.")

        # Check-in stays out: it is allowed under way and moves no standing or total.
        if status == RegistrationStatus.CANCELLED and tournament.status in _FIELD_SETTLED_STATUSES:
            raise ConflictException(
                "This tournament already started, ended or was cancelled: "
                "a player can no longer be removed."
            )

        if status == RegistrationStatus.CHECKED_IN:
            changed = self._check_in(registration=registration)
        else:
            changed = self._remove(registration=registration, tournament=tournament, tasks=tasks)

        return changed.model_copy(update={"total_due": total_due(tournament.entry_fee)})

    def get_tournament_decklist(
        self, organizer: Organizer, tournament_id: int, registration_id: int
    ) -> Decklist:
        """Read the decklist a player sent, in a tournament of the logged-in organizer

        Args:
            organizer (Organizer): logged-in organizer
            tournament_id (int): tournament id
            registration_id (int): registration id
        Returns:
            Decklist: the list as it was last sent
        Raises:
            NotFoundException: the tournament belongs to someone else, the
                registration is not part of it, its list was not sent or the
                registration is cancelled (reason `decklist_not_sent`)
        """
        tournament = self._tournaments_service.get_my_tournament(
            organizer=organizer, tournament_id=tournament_id
        )
        registration = self._repo.get_by_id(registration_id=registration_id)

        if not registration or registration.tournament_id != tournament.id:
            raise NotFoundException("Registration not found.")

        # A cancelled registration has no list for the organizer, even one sent
        # before it was cancelled: the listing already shows no date for it.
        decklist = (
            None
            if registration.status == RegistrationStatus.CANCELLED
            else self._repo.get_decklist(registration_id=registration.id)
        )

        if not decklist or not decklist.is_submitted():
            raise NotFoundException(
                "No decklist was sent for this registration.",
                reason=DECKLIST_NOT_SENT_REASON,
            )

        return self._card_images_service.localize(tournament.game, decklist)

    def check_in_registrations(
        self,
        organizer: Organizer,
        tournament_id: int,
        *,
        registration_ids: list[int],
    ) -> BatchCheckIn:
        """Check a whole selection of players in, in one transaction

        What the player screen needs before a tournament can be started: with
        only the one-registration route, waving a field of 32 in is 32
        requests, and a start that demands every check-in would be unusable.

        The batch is all-or-nothing, and it refuses a selection holding a
        registration that is not confirmed — somebody who cancelled, or who
        is waiting in the queue. That is a mistake about who is in the
        tournament, and the organizer has to see it: ticking twelve names and
        being told "ten were checked in" leaves them to work out which two
        were not, on the very screen whose point is to be ticked once. The
        alternative, skipping those rows quietly, is the one thing that must
        not happen — a check-in that was asked for and did not happen, with
        nothing in the answer saying so.

        An already checked-in registration is the one exception, and it does
        not fail the batch: it is already in the state the call asks for, so
        there is nothing to refuse. It is reported apart from what changed,
        rather than silently counted as a success. This is deliberately softer
        than the single-registration route, which answers 409 for it: that one
        is a click on one name and "already checked in" is news, while a
        selection of the whole list always holds a few.

        Args:
            organizer (Organizer): logged-in organizer
            tournament_id (int): tournament id
            registration_ids (list[int]): registrations to check in; repeats
                are collapsed
        Returns:
            BatchCheckIn: the registrations this call checked in, and the ones
                that were already checked in
        Raises:
            NotFoundException: the tournament belongs to someone else, or one
                of the registrations is not part of it
            ConflictException: one of the registrations is neither confirmed
                nor already checked in
        """
        tournament = self._tournaments_service.get_my_tournament(
            organizer=organizer, tournament_id=tournament_id
        )

        # Repeats are the same registration named twice by a screen, not two
        # check-ins, and dict.fromkeys drops them keeping the order.
        wanted = list(dict.fromkeys(registration_ids))
        found = self._repo.list_by_ids(
            tournament_id=tournament.id, registration_ids=wanted
        )

        self._require_all_checkable(wanted=wanted, found=found)

        pending = [
            registration.id
            for registration in found
            if registration.status == RegistrationStatus.CONFIRMED
        ]

        logger.info(
            "Checking %s of %s registration(s) of tournament %s in.",
            len(pending),
            len(found),
            tournament.id,
        )

        return BatchCheckIn(
            checked_in=self._repo.check_in_many(
                tournament_id=tournament.id, registration_ids=pending
            ),
            already_checked_in=[
                registration
                for registration in found
                if registration.status == RegistrationStatus.CHECKED_IN
            ],
        )

    @staticmethod
    def _require_all_checkable(
        *, wanted: list[int], found: list[Registration]
    ) -> None:
        """Refuse a selection the batch cannot check in as a whole.

        Args:
            wanted (list[int]): registration ids asked for, without repeats
            found (list[Registration]): the ones that are really part of the
                tournament, oldest sign-up first
        Raises:
            NotFoundException: an id is not a registration of this tournament
            ConflictException: a registration is neither confirmed nor
                already checked in
        """
        known = {registration.id for registration in found}
        missing = [registration_id for registration_id in wanted
                   if registration_id not in known]

        if missing:
            raise NotFoundException(
                "Registration(s) "
                f"{", ".join(str(registration_id) for registration_id in missing)} "
                "are not part of this tournament."
            )

        refused = [
            registration
            for registration in found
            if registration.status
            not in (RegistrationStatus.CONFIRMED, RegistrationStatus.CHECKED_IN)
        ]

        if not refused:
            return

        raise ConflictException(
            f"{len(refused)} of the {len(wanted)} registrations cannot be "
            "checked in: only a confirmed player can be.",
            reason=NOT_CONFIRMED_REASON,
            details={
                "refused": [
                    {
                        "registrationId": registration.id,
                        "playerId": registration.player.id,
                        "playerName": registration.player.name,
                        "status": registration.status.value,
                    }
                    for registration in refused
                ]
            },
        )

    def _check_in(self, registration: Registration) -> Registration:
        """Wave a confirmed player in on the day of the tournament.

        Args:
            registration (Registration): registration of the player
        Returns:
            Registration: registration as stored
        Raises:
            ConflictException: the player is not confirmed
        """
        if registration.status != RegistrationStatus.CONFIRMED:
            raise ConflictException("Only a confirmed player can check in.")

        logger.info("Checking registration %s in.", registration.id)
        return self._repo.update_status(
            registration_id=registration.id, status=RegistrationStatus.CHECKED_IN
        )

    def _remove(
        self, registration: Registration, *, tournament: Tournament, tasks: TaskScheduler
    ) -> Registration:
        """Take the seat of a player back and offer it to the first of the waitlist.

        A seat paid through Mercado Pago is refunded in full once the removal is stored.

        Args:
            registration (Registration): registration of the player
            tournament (Tournament): tournament the seat belongs to
            tasks (TaskScheduler): scheduler that mails the player who gets the offer
                after the response
        Returns:
            Registration: registration as stored
        Raises:
            ConflictException: the registration was already cancelled
        """
        if registration.status == RegistrationStatus.CANCELLED:
            raise ConflictException("This registration was already cancelled.")

        freed_a_seat = registration.occupies_seat(now(), starts_at=tournament.starts_at)

        logger.info("Removing registration %s from tournament %s.", registration.id, tournament.id)
        removed = self._repo.update_status(
            registration_id=registration.id, status=RegistrationStatus.CANCELLED
        )

        if freed_a_seat:
            self._offer_quietly(tournament_id=tournament.id, tasks=tasks)

        self._refund_given_back_seat(
            registration=removed,
            tournament=tournament,
            reason=RefundReason.REMOVED_BY_ORGANIZER,
        )

        return removed

    def _status_for_new_registration(
        self, tournament: Tournament, reference: datetime
    ) -> RegistrationStatus:
        """Decide whether the player gets a seat or a place in the queue.

        A seat of a paid tournament starts awaiting payment. A free one skips
        the payment and lands where a payment would have taken it.

        Args:
            tournament (Tournament): tournament being signed up for
            reference (datetime): reference time of the registration
        Returns:
            RegistrationStatus: awaiting payment, requiring a decklist or
                confirmed while there are seats, waitlisted after that
        Raises:
            ConflictException: the tournament is full and keeps no waitlist, or
                the waitlist reached its own limit
        """
        # A checkout past its deadline keeps its seat until the job asks the gateway
        # whether a payment is alive: a request never does, so the seat is not free.
        occupied = self._repo.count_occupied_seats(
            tournament_id=tournament.id, now=reference
        ) + self._repo.count_overdue_checkouts(tournament_id=tournament.id, now=reference)
        waiting = self._repo.count_waitlisted(tournament_id=tournament.id)

        # A seat free while somebody is queued is already promised to the first
        # of the queue (the offer is on its way), so a newcomer does not take it.
        if occupied < tournament.max_players and not waiting:
            if tournament.entry_fee > 0:
                return RegistrationStatus.AWAITING_PAYMENT

            return self._paid_status(tournament)

        if not tournament.allows_waitlist:
            raise ConflictException(_TOURNAMENT_FULL, reason=TOURNAMENT_FULL_REASON)

        # Half the seats, rounded down: a queue longer than that stops being a
        # queue and starts being a promise the tournament cannot keep.
        waitlist_limit = tournament.max_players // 2

        if waiting >= waitlist_limit:
            raise ConflictException(_WAITLIST_FULL, reason=WAITLIST_FULL_REASON)

        return RegistrationStatus.WAITLISTED

    def advance_waitlists(self) -> Optional[WaitlistRun]:
        """Hand out the free seats and expire the stale offers of every open tournament

        This is what the job of the server runs, once a minute. One run at a
        time: a run that finds the lock taken leaves at once. A tournament that
        fails is logged and does not stop the others; the next run tries again.

        Returns:
            Optional[WaitlistRun]: what the run did, None when another run holds the lock
        Raises:
            RepositoryException: when the database failed before any tournament
        """
        if not self._repo.try_lock_waitlists():
            logger.info("Another waitlist run is going; leaving it to that one.")

            return None

        try:
            tournament_ids = self._repo.list_tournament_ids_with_waitlist(now=now())
            offered = expired = failed = abandoned = 0

            for tournament_id in tournament_ids:
                try:
                    done = self._offer_free_seats(
                        tournament_id=tournament_id, tasks=None, ask_gateway=True
                    )
                except Exception as exc:  # pylint: disable=broad-exception-caught
                    failed += 1
                    logger.error("The waitlist of tournament %s failed: %s", tournament_id, exc)
                    continue

                offered += done.offered
                expired += done.expired
                abandoned += done.abandoned

            return WaitlistRun(
                tournaments=len(tournament_ids),
                offered=offered,
                expired=expired,
                failed=failed,
                abandoned=abandoned,
            )
        finally:
            self._repo.unlock_waitlists()

    def _offer_quietly(self, *, tournament_id: int, tasks: Optional[TaskScheduler]) -> None:
        """Offer the free seats after a write that already worked, without risking the request.

        A failure here is logged: the job runs again in a minute and finds the same seats.
        The gateway is not asked: a checkout past its deadline keeps its seat until the job
        decides, so a request never waits on it nor multiplies calls to it.

        Args:
            tournament_id (int): tournament that may have a free seat
            tasks (Optional[TaskScheduler]): scheduler that mails the players after the response
        """
        try:
            self._offer_free_seats(tournament_id=tournament_id, tasks=tasks, ask_gateway=False)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            logger.error("Could not offer the free seats of tournament %s: %s", tournament_id, exc)

    def _offer_free_seats(
        self, *, tournament_id: int, tasks: Optional[TaskScheduler], ask_gateway: bool
    ) -> WaitlistRun:
        """Give every free seat to the first of the waitlist, and expire the stale offers.

        Everything is decided under the lock of the tournament row, so the job
        and a cancellation happening together never offer more seats than
        exist: whoever comes second counts the seats after the first one wrote.
        The notices leave after the commit, and a failure of them never undoes
        an offer.

        Nothing is offered once the tournament started, was cancelled, closed
        its sign-ups or passed the decklist deadline, nor at night (22:00 to
        08:00): the seat waits and the first pass of the morning offers it. An
        offer that would run into the night is paused until 08:00.

        A seat whose deadline passed with a checkout open is neither taken from its
        player nor counted as free until the gateway says no payment created inside
        the deadline is alive. Only the job asks (`ask_gateway`), before the lock; a
        request keeps every such seat. When the gateway says no, an offer is lost
        and a payment due that was never paid is cancelled for good.

        Args:
            tournament_id (int): tournament whose queue moves
            tasks (Optional[TaskScheduler]): scheduler that mails the players after
                the response, None to mail them right away (the job)
            ask_gateway (bool): True to ask the gateway about the overdue checkouts
                (the job), False to keep them all (a request)
        Returns:
            WaitlistRun: how many offers were made and how many ran out (one tournament)
        Raises:
            NotFoundException: the tournament does not exist
            RepositoryException: when the database failed
        """
        kept = self._ids_kept_by_a_payment(tournament_id, ask_gateway=ask_gateway)

        try:
            self._repo.lock_tournament(tournament_id=tournament_id)
            # Read only now: while the lock is held nothing starts or cancels it.
            tournament = self._tournaments_service.require_tournament(tournament_id=tournament_id)
            reference = now()

            if tournament.status != TournamentStatus.OPEN:
                return WaitlistRun(tournaments=1, offered=0, expired=0, failed=0)

            lost = self._repo.expire_offers(
                tournament_id=tournament.id, now=reference, keep_ids=kept
            )
            abandoned = self._repo.expire_abandoned_checkouts(
                tournament_id=tournament.id, now=reference, keep_ids=kept
            )
            offered = []

            if (
                tournament.accepts_registrations(reference)
                and not tournament.decklist_closed(reference)
                and not in_quiet_hours(reference)
            ):
                held_by_payment = (
                    self._repo.count_overdue_among(ids=kept, now=reference) if kept else 0
                )
                free = (
                    tournament.max_players
                    - self._repo.count_occupied_seats(tournament_id=tournament.id, now=reference)
                    - held_by_payment
                )

                if free > 0:
                    offered = self._repo.offer_seats(
                        tournament_id=tournament.id,
                        seats=free,
                        now=reference,
                        held_until=offer_deadline(reference),
                    )

            self._repo.commit()
        finally:
            # A refusal that wrote nothing still holds the lock.
            self._repo.release()

        if lost or offered or abandoned:
            logger.info(
                "Tournament %s: %s offered, %s expired, %s abandoned.",
                tournament.id,
                len(offered),
                len(lost),
                abandoned,
            )

        for registration in lost:
            self._tell_quietly(
                self._tell_lost_turn, registration=registration, tournament=tournament, tasks=tasks
            )

        for registration in offered:
            self._tell_quietly(
                self._tell_offer, registration=registration, tournament=tournament, tasks=tasks
            )

        return WaitlistRun(
            tournaments=1,
            offered=len(offered),
            expired=len(lost),
            failed=0,
            abandoned=abandoned,
        )

    def _ids_kept_by_a_payment(self, tournament_id: int, *, ask_gateway: bool) -> list[int]:
        """The overdue checkouts of a paid tournament that keep their seat for now.

        Every one still inside `PAYMENT_GRACE` of its deadline is kept, whatever the gateway
        would say; the others are kept when it finds a live payment.

        Asked of the gateway before the lock of the tournament, so no request to
        it ever waits inside a transaction. Without `ask_gateway` every overdue
        checkout is kept, whatever the gateway would say.

        Args:
            tournament_id (int): tournament whose queue moves
            ask_gateway (bool): whether to ask the gateway which ones a live payment holds
        Returns:
            list[int]: ids of the registrations to leave alone, empty for a free
                or not open tournament
        """
        tournament = self._tournaments_service.require_tournament(tournament_id=tournament_id)

        if tournament.status != TournamentStatus.OPEN or tournament.entry_fee == 0:
            return []

        overdue = self._repo.list_overdue_checkouts(tournament_id=tournament_id, now=now())

        reference = now()

        # Inside `PAYMENT_GRACE` the checkout is kept without asking: the gateway may not
        # have indexed a payment made at the last second yet (the job asks once it is over).
        return [
            registration.id
            for registration in overdue
            if not ask_gateway
            or registration.held_until + PAYMENT_GRACE >= reference
            or self._payment_alive(registration, tournament)
        ]

    @staticmethod
    def _tell_quietly(
        tell, *, registration: Registration, tournament: Tournament, tasks: Optional[TaskScheduler]
    ) -> None:
        """Run one of the notices so that nothing in it can fail the caller.

        The offer or the expiry it talks about is already stored.

        Args:
            tell: the notice to send
            registration (Registration): registration being told
            tournament (Tournament): tournament of the registration
            tasks (Optional[TaskScheduler]): scheduler that mails after the response
        """
        try:
            tell(registration=registration, tournament=tournament, tasks=tasks)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            logger.error(
                "Could not tell player %s about the waitlist: %s", registration.player.id, exc
            )

    def _tell_offer(
        self, *, registration: Registration, tournament: Tournament, tasks: Optional[TaskScheduler]
    ) -> None:
        """Tell the player that the seat is theirs: the bell now, the email after the response.

        Args:
            registration (Registration): registration that received the offer
            tournament (Tournament): its tournament
            tasks (Optional[TaskScheduler]): scheduler that mails after the response
        """
        self._notifications_service.notify(
            user_id=registration.player.user_id,
            notification_type=NotificationType.WAITLIST_SEAT_OPEN,
            title="A vaga é sua",
            body=f"A vaga em {tournament.name} é sua por 30 minutos. "
            f"Aceite até {registration.held_until:%H:%M} de {registration.held_until:%d/%m} "
            "ou ela passa para o próximo da fila.",
            # A paid seat is accepted by paying: the bell opens the payment, as the email does.
            link=(
                f"/campeonatos/{tournament.id}/pagamento"
                if tournament.entry_fee > 0
                else f"/campeonatos/{tournament.id}"
            ),
        )
        self._schedule(
            self._send_offer_email, tasks, registration=registration, tournament=tournament
        )

    def _tell_lost_turn(
        self, *, registration: Registration, tournament: Tournament, tasks: Optional[TaskScheduler]
    ) -> None:
        """Tell the player that the 30 minutes ran out and they left the queue.

        Args:
            registration (Registration): registration whose offer ran out
            tournament (Tournament): its tournament
            tasks (Optional[TaskScheduler]): scheduler that mails after the response
        """
        self._notifications_service.notify(
            user_id=registration.player.user_id,
            notification_type=NotificationType.WAITLIST_OFFER_EXPIRED,
            title=f"Você perdeu a vez em {tournament.name}",
            body="O prazo de 30 minutos terminou e sua inscrição saiu da fila. "
            "Se ainda quiser jogar, entre na fila de novo.",
            link=f"/campeonatos/{tournament.id}",
        )
        self._schedule(
            self._send_lost_turn_email, tasks, registration=registration, tournament=tournament
        )

    @staticmethod
    def _schedule(send, tasks: Optional[TaskScheduler], **kwargs) -> None:
        """Queue an email after the response, or send it now when there is no response.

        Args:
            send: the email sender
            tasks (Optional[TaskScheduler]): scheduler of the request, None for the job
            **kwargs: arguments of the sender
        """
        if tasks is None:
            send(**kwargs)
        else:
            tasks.add_task(send, **kwargs)

    def _send_offer_email(self, registration: Registration, tournament: Tournament) -> None:
        """Mail the player that the seat is theirs, as best effort.

        The player already has the notification in the bell, and a mail
        provider outage cannot undo an offer that is already stored.

        Args:
            registration (Registration): registration that received the offer
            tournament (Tournament): its tournament
        """
        self._send_email(
            registration,
            lambda: self._resend_client.send_waitlist_offer_email(
                email=registration.player.email,
                player_name=registration.player.name,
                tournament_name=tournament.name,
                tournament_id=tournament.id,
                held_until=registration.held_until,
                paid=tournament.entry_fee > 0,
            ),
            remember=True,
        )

    def _send_lost_turn_email(self, registration: Registration, tournament: Tournament) -> None:
        """Mail the player that they lost their turn, as best effort.

        Args:
            registration (Registration): registration whose offer ran out
            tournament (Tournament): its tournament
        """
        self._send_email(
            registration,
            lambda: self._resend_client.send_waitlist_expired_email(
                email=registration.player.email,
                player_name=registration.player.name,
                tournament_name=tournament.name,
                tournament_id=tournament.id,
            ),
            remember=False,
        )

    def _send_email(self, registration: Registration, send, *, remember: bool) -> None:
        """Send one email of the waitlist; its failure is only logged.

        Args:
            registration (Registration): registration being told
            send: call that sends the email and answers with the provider id
            remember (bool): whether the provider id is stored on the registration
        """
        if not registration.player.email:
            logger.warning("Player %s has no email on file.", registration.player.id)
            return

        try:
            email_id = send()

            if email_id and remember:
                self._repo.set_waitlist_email_id(
                    registration_id=registration.id, email_id=email_id
                )
        except Exception as exc:  # pylint: disable=broad-exception-caught
            logger.error(
                "Could not email player %s about the waitlist: %s", registration.player.id, exc
            )

    def _notify_quietly(
        self,
        *,
        user_id: int,
        notification_type: NotificationType,
        title: str,
        body: str,
        link: str,
    ) -> None:
        """Put a notification in the bell without risking the request.

        The status change it talks about is already stored, so a failure here
        is logged instead of answered.

        Args:
            user_id (int): user the notification belongs to
            notification_type (NotificationType): what happened
            title (str): headline shown in the bell
            body (str): longer text of the notification
            link (str): path inside the app the bell takes the user to
        """
        try:
            self._notifications_service.notify(
                user_id=user_id,
                notification_type=notification_type,
                title=title,
                body=body,
                link=link,
            )
        except Exception as exc:  # pylint: disable=broad-exception-caught
            logger.error("Could not notify user %s: %s", user_id, exc)

    def _require_own_registration(self, user: User, tournament_id: int) -> Registration:
        """Load the registration of the logged-in user in a tournament.

        Args:
            user (User): logged-in user
            tournament_id (int): tournament id
        Returns:
            Registration: registration of the user
        Raises:
            NotFoundException: the user never signed up for this tournament
        """
        player: Optional[Player] = self._players_repo.get_by_user_id(user_id=user.id)
        registration = (
            self._repo.get_by_player_and_tournament(
                player_id=player.id, tournament_id=tournament_id
            )
            if player
            else None
        )

        if not registration:
            raise NotFoundException("Registration not found.")

        return registration
