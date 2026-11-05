"""
@module: test_registrations_decklist
"""

from datetime import datetime, timedelta
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch

from application.domain.enums.card_format import CardFormat
from application.domain.enums.card_game import CardGame
from application.domain.enums.decklist_section import DecklistSection
from application.domain.enums.notification_type import NotificationType
from application.domain.enums.registration_status import RegistrationStatus
from application.domain.enums.tournament_status import TournamentStatus
from application.domain.models.decklist import Decklist, DecklistCard
from application.services.card_images_service import CardImagesService
from application.services.registrations_service import (
    DECKLIST_ALREADY_SENT_REASON,
    DECKLIST_CLOSED_REASON,
    DECKLIST_NOT_SENT_REASON,
    DECKLIST_TOO_SMALL_REASON,
    RegistrationsService,
    VerifiedList,
)
from utils.exceptions.common_exceptions import (
    BadGatewayException,
    ConflictException,
    NotFoundException,
    UnprocessableException,
)

from tests.unit.services.test_registrations_service import (
    ORGANIZER,
    PLAYER,
    TOURNAMENT_ID,
    USER,
    _registration,
    _tournament,
)

STARTS_AT = datetime(2099, 10, 5, 14)
# The last instant the list can still be worked on: ten minutes before the
# start, written out so a change to DECKLIST_LEAD shows up here.
LAST_MINUTE = datetime(2099, 10, 5, 13, 50) - timedelta(seconds=1)
DEADLINE = datetime(2099, 10, 5, 13, 50)
EARLIER = datetime(2099, 10, 1, 12)

CARD = DecklistCard(
    api_id="89631139",
    name="Blue-Eyes White Dragon",
    image_url="https://images.ygoprodeck.com/images/cards/89631139.jpg",
    section=DecklistSection.MAIN,
    # The Yu-Gi-Oh! minimum in one row, so sending it passes the size rule.
    qty=40,
)
SIDE_CARD = DecklistCard(
    api_id="14558127", name="Ash Blossom", image_url="", section=DecklistSection.SIDE, qty=1
)

# Item 26 of the contract, copies in the Main.
MAIN_MINIMUM = {
    CardGame.POKEMON: 60,
    CardGame.YUGIOH: 40,
    CardGame.MAGIC: 60,
    CardGame.LORCANA: 60,
    CardGame.ONE_PIECE: 50,
    CardGame.RIFTBOUND: 40,
    CardGame.DIGIMON: 50,
}
# Item 25 of the contract, written out here so a change to DECK_RULES shows up.
GAME_SECTIONS = {
    CardGame.YUGIOH: ("main", "extra", "side"),
    CardGame.MAGIC: ("main", "side"),
    CardGame.RIFTBOUND: ("main", "side"),
    CardGame.POKEMON: ("main",),
    CardGame.LORCANA: ("main",),
    CardGame.ONE_PIECE: ("main",),
    CardGame.DIGIMON: ("main", "extra"),
}


def _no_stored_pictures(test: TestCase) -> CardImagesService:
    """Card pictures on an empty folder of the test, never the media folder of
    the machine: a server run from this checkout downloads into that one, and a
    stored picture would swap the addresses these tests compare. The catalog answers
    nothing, so no card takes a picture from it (and nothing opens a connection)."""
    folder = TemporaryDirectory()  # pylint: disable=consider-using-with
    test.addCleanup(folder.cleanup)

    catalog = MagicMock()
    catalog.get_many.return_value = {}

    return CardImagesService(media_dir=folder.name, cards_repo=catalog)


@patch("application.services.registrations_service.now", return_value=EARLIER)
class TestRegistrationsDecklist(TestCase):
    """The decklist routes of RegistrationsService"""

    def setUp(self):
        self.repo = MagicMock()
        self.tournaments_service = MagicMock()
        self.players_repo = MagicMock()
        self.notifications_service = MagicMock()

        self.tournaments_service.require_tournament.return_value = _tournament(
            requires_decklist=True, starts_at=STARTS_AT
        )
        self.players_repo.get_by_user_id.return_value = PLAYER
        self._owes_a_list()
        self.repo.lock_for_payment.side_effect = (
            lambda **_: self.repo.get_by_player_and_tournament.return_value
        )
        self.repo.get_decklist.return_value = None
        self.repo.save_decklist.side_effect = lambda decklist, status=None: decklist

        self.format_service = MagicMock()
        self.format_service.verify.side_effect = lambda tournament, cards: cards

        self.sut = RegistrationsService(
            repo=self.repo,
            tournaments_service=self.tournaments_service,
            players_repo=self.players_repo,
            organizers_service=MagicMock(),
            notifications_service=self.notifications_service,
            resend_client=MagicMock(),
            decklist_format_service=self.format_service,
            payment_accounts_service=MagicMock(),
            mercado_pago_client=MagicMock(),
            card_images_service=_no_stored_pictures(self),
        )

    def _owes_a_list(self, status=RegistrationStatus.REQUIRES_DECKLIST):
        """Make the registration of the logged-in player be in this status."""
        self.repo.get_by_player_and_tournament.return_value = _registration(status=status)

    def _sent(self) -> Decklist:
        """A list the player already sent."""
        return Decklist(registration_id=50, cards=[CARD], submitted_at=EARLIER)

    def _every_write(self):
        """Run the save and the send once each, collecting refusals."""
        calls = (
            lambda: self.sut.save_my_decklist(USER, tournament_id=TOURNAMENT_ID, cards=[CARD]),
            lambda: self.sut.submit_my_decklist(USER, tournament_id=TOURNAMENT_ID, cards=[CARD]),
        )
        refusals = []

        for call in calls:
            with self.assertRaises(ConflictException) as refusal:
                call()
            refusals.append(refusal.exception)

        return refusals

    def test_get_without_a_list_answers_an_empty_one(self, unused_now):
        """Nothing saved yet reads as an empty draft of this registration"""
        result = self.sut.get_my_decklist(USER, tournament_id=TOURNAMENT_ID)

        self.assertEqual(result, Decklist(registration_id=50))
        self.repo.get_decklist.assert_called_once_with(registration_id=50)

    def test_get_answers_the_stored_list(self, unused_now):
        """A sent list is read back as it is, from a confirmed registration"""
        self._owes_a_list(RegistrationStatus.CONFIRMED)
        self.repo.get_decklist.return_value = self._sent()

        self.assertEqual(
            self.sut.get_my_decklist(USER, tournament_id=TOURNAMENT_ID), self._sent()
        )

    def test_get_of_somebody_who_never_signed_up(self, unused_now):
        """No registration of this user answers 404, before anything else is read"""
        self.repo.get_by_player_and_tournament.return_value = None

        with self.assertRaises(NotFoundException):
            self.sut.get_my_decklist(USER, tournament_id=TOURNAMENT_ID)

        self.repo.get_decklist.assert_not_called()

    def test_every_call_refuses_a_tournament_without_decklist(self, unused_now):
        """A tournament that does not ask for a list takes none, and nothing is
        written; the read is refused as well"""
        self.tournaments_service.require_tournament.return_value = _tournament(
            requires_decklist=False, starts_at=STARTS_AT
        )

        refusals = self._every_write()

        with self.assertRaises(ConflictException) as read:
            self.sut.get_my_decklist(USER, tournament_id=TOURNAMENT_ID)

        self.assertTrue(
            all("does not take a decklist" in r.error_message for r in [*refusals, read.exception])
        )
        self.repo.save_decklist.assert_not_called()

    def test_get_has_no_deadline(self, now_mock):
        """Past the deadline, in a tournament no longer open, from any status of
        the player's own registration, the list is still read back"""
        now_mock.return_value = DEADLINE
        self.repo.get_decklist.return_value = self._sent()

        for status in (TournamentStatus.OPEN, TournamentStatus.IN_PROGRESS):
            for registration in (RegistrationStatus.CONFIRMED, RegistrationStatus.CHECKED_IN):
                with self.subTest(tournament=status, registration=registration):
                    self.tournaments_service.require_tournament.return_value = _tournament(
                        requires_decklist=True, starts_at=STARTS_AT, status=status
                    )
                    self._owes_a_list(registration)

                    self.assertEqual(
                        self.sut.get_my_decklist(USER, tournament_id=TOURNAMENT_ID),
                        self._sent(),
                    )

        self.repo.lock_for_payment.assert_not_called()

    def test_every_write_refuses_at_the_deadline(self, now_mock):
        """At starts_at - 10 min the list is closed: 409 with its own reason"""
        now_mock.return_value = DEADLINE

        refusals = self._every_write()

        self.assertEqual([r.reason for r in refusals], [DECKLIST_CLOSED_REASON] * 2)
        self.assertTrue(all("deadline" in r.error_message for r in refusals))
        self.repo.save_decklist.assert_not_called()
        self.assertEqual(self.repo.release.call_count, 2)

    def test_the_last_second_before_the_deadline_is_still_open(self, now_mock):
        """One second before starts_at - 10 min the list can still be sent"""
        now_mock.return_value = LAST_MINUTE

        result = self.sut.submit_my_decklist(USER, tournament_id=TOURNAMENT_ID, cards=[CARD])

        self.assertEqual(result.submitted_at, LAST_MINUTE)

    def test_every_write_refuses_a_tournament_no_longer_open(self, unused_now):
        """Starting the tournament ends the deadline early, and a cancelled one
        confirms nobody: both read as closed"""
        for status in (
            TournamentStatus.IN_PROGRESS,
            TournamentStatus.FINISHED,
            TournamentStatus.CANCELLED,
        ):
            with self.subTest(tournament=status):
                self.tournaments_service.require_tournament.return_value = _tournament(
                    requires_decklist=True, starts_at=STARTS_AT, status=status
                )

                refusals = self._every_write()

                self.assertEqual([r.reason for r in refusals], [DECKLIST_CLOSED_REASON] * 2)

        self.repo.save_decklist.assert_not_called()

    def test_every_write_refuses_a_registration_that_owes_no_list(self, unused_now):
        """Waitlisted, held, awaiting payment, checked in or cancelled: no list"""
        for status in (
            RegistrationStatus.WAITLISTED,
            RegistrationStatus.HELD,
            RegistrationStatus.AWAITING_PAYMENT,
            RegistrationStatus.CHECKED_IN,
            RegistrationStatus.CANCELLED,
        ):
            with self.subTest(registration=status):
                self._owes_a_list(status)

                refusals = self._every_write()

                self.assertTrue(
                    all("registration does not take" in r.error_message for r in refusals)
                )

        self.repo.save_decklist.assert_not_called()

    def test_a_confirmed_registration_needs_a_list_already_sent(self, unused_now):
        """Confirmed with only a draft, or with nothing, takes no list"""
        self._owes_a_list(RegistrationStatus.CONFIRMED)

        for stored in (None, Decklist(registration_id=50, cards=[CARD])):
            with self.subTest(stored=stored):
                self.repo.get_decklist.return_value = stored

                self._every_write()

        self.repo.save_decklist.assert_not_called()

    def test_save_writes_a_draft_and_leaves_the_status(self, unused_now):
        """The save stores the cards and neither sends them nor moves the registration"""
        result = self.sut.save_my_decklist(
            USER, tournament_id=TOURNAMENT_ID, cards=[CARD, SIDE_CARD]
        )

        self.repo.save_decklist.assert_called_once_with(
            Decklist(
                registration_id=50,
                cards=[CARD, SIDE_CARD],
                submitted_at=None,
                updated_at=EARLIER,
            ),
            status=None,
        )
        self.assertIsNone(result.submitted_at)
        self.repo.release.assert_called_once()

    def test_submit_confirms_a_registration_that_owes_the_list(self, unused_now):
        """Sending stamps submitted_at and confirms, in the same write"""
        result = self.sut.submit_my_decklist(USER, tournament_id=TOURNAMENT_ID, cards=[CARD])

        self.repo.save_decklist.assert_called_once_with(
            Decklist(
                registration_id=50, cards=[CARD], submitted_at=EARLIER, updated_at=EARLIER
            ),
            status=RegistrationStatus.CONFIRMED,
        )
        self.assertEqual(result.submitted_at, EARLIER)

    def test_submit_again_keeps_the_status(self, now_mock):
        """A confirmed player sends again before the deadline: only the date moves"""
        now_mock.return_value = LAST_MINUTE
        self._owes_a_list(RegistrationStatus.CONFIRMED)
        self.repo.get_decklist.return_value = self._sent()

        self.sut.submit_my_decklist(USER, tournament_id=TOURNAMENT_ID, cards=[CARD, SIDE_CARD])

        written, kwargs = self.repo.save_decklist.call_args
        self.assertEqual(written[0].cards, [CARD, SIDE_CARD])
        self.assertEqual(written[0].submitted_at, LAST_MINUTE)
        self.assertIsNone(kwargs["status"])
        self.notifications_service.notify.assert_not_called()

    def test_save_after_sending_is_refused(self, unused_now):
        """Once sent, a draft cannot swap the list: 409 decklist_already_sent,
        nothing written, the locks freed"""
        self._owes_a_list(RegistrationStatus.CONFIRMED)
        self.repo.get_decklist.return_value = self._sent()

        for cards in ([SIDE_CARD], []):
            with self.subTest(cards=cards):
                with self.assertRaises(ConflictException) as refusal:
                    self.sut.save_my_decklist(USER, tournament_id=TOURNAMENT_ID, cards=cards)

                self.assertEqual(refusal.exception.reason, DECKLIST_ALREADY_SENT_REASON)

        self.repo.save_decklist.assert_not_called()
        self.assertEqual(self.repo.release.call_count, 2)

    def test_save_after_the_deadline_names_the_deadline(self, now_mock):
        """A confirmed player past the deadline is told the deadline, not the send"""
        now_mock.return_value = DEADLINE
        self._owes_a_list(RegistrationStatus.CONFIRMED)
        self.repo.get_decklist.return_value = self._sent()

        with self.assertRaises(ConflictException) as refusal:
            self.sut.save_my_decklist(USER, tournament_id=TOURNAMENT_ID, cards=[CARD])

        self.assertEqual(refusal.exception.reason, DECKLIST_CLOSED_REASON)

    def test_submit_without_cards_sends_the_stored_draft(self, unused_now):
        """No body sends what was saved before"""
        self.repo.get_decklist.return_value = Decklist(registration_id=50, cards=[CARD])

        self.sut.submit_my_decklist(USER, tournament_id=TOURNAMENT_ID)

        self.assertEqual(self.repo.save_decklist.call_args.args[0].cards, [CARD])

    def test_a_send_asks_the_cards_before_the_lock_and_reads_the_tournament_again_under_it(
        self, unused_now
    ):
        """Registration, tournament, minimum, APIs, lock, write: the transaction of
        the first reads ends before the APIs are asked, and the tournament is
        read again under the lock a payment takes, so the send cannot run between
        the start and its refund"""
        order = MagicMock()
        order.attach_mock(self.repo.lock_for_payment, "lock")
        order.attach_mock(self.tournaments_service.require_tournament, "read_tournament")
        order.attach_mock(self.repo.save_decklist, "write")
        order.attach_mock(self.repo.release, "release")
        order.attach_mock(self.format_service.verify, "verify")

        self.sut.submit_my_decklist(USER, tournament_id=TOURNAMENT_ID, cards=[CARD])

        self.assertEqual(
            [call[0] for call in order.mock_calls],
            ["read_tournament", "release", "verify", "lock", "read_tournament", "write", "release"],
        )
        self.assertEqual(
            self.repo.lock_for_payment.call_args.kwargs,
            {"registration_id": 50, "tournament_id": TOURNAMENT_ID},
        )

    def test_submit_after_the_start_won_the_race(self, unused_now):
        """Under the lock the registration reads cancelled by the start: refused"""
        self.repo.lock_for_payment.side_effect = None
        self.repo.lock_for_payment.return_value = _registration(
            status=RegistrationStatus.CANCELLED
        )

        with self.assertRaises(ConflictException):
            self.sut.submit_my_decklist(USER, tournament_id=TOURNAMENT_ID, cards=[CARD])

        self.repo.save_decklist.assert_not_called()
        self.assertEqual(self.repo.release.call_count, 2)

    def test_submit_of_a_registration_gone_under_the_lock(self, unused_now):
        """The row vanished between the two reads: 404, and the locks are freed"""
        self.repo.lock_for_payment.side_effect = None
        self.repo.lock_for_payment.return_value = None

        with self.assertRaises(NotFoundException):
            self.sut.submit_my_decklist(USER, tournament_id=TOURNAMENT_ID, cards=[CARD])

        self.assertEqual(self.repo.release.call_count, 2)

    def test_submit_without_a_main_deck_is_refused(self, unused_now):
        """Nothing, or only a side deck, is the far end of a small Main: 409
        decklist_too_small, nothing written, nobody confirmed or notified"""
        for cards in ([], [SIDE_CARD]):
            with self.subTest(cards=cards):
                with self.assertRaises(ConflictException) as refusal:
                    self.sut.submit_my_decklist(USER, tournament_id=TOURNAMENT_ID, cards=cards)

                self.assertEqual(refusal.exception.reason, DECKLIST_TOO_SMALL_REASON)
                self.assertEqual(refusal.exception.details, {"minimum": 40, "current": 0})

        self.repo.save_decklist.assert_not_called()
        self.notifications_service.notify.assert_not_called()
        self.assertEqual(self.repo.release.call_count, 2)

    def test_submit_checks_the_format_of_the_list_it_sends(self, unused_now):
        """After the minimum, the tournament and the list go to the format check"""
        result = self.sut.submit_my_decklist(USER, tournament_id=TOURNAMENT_ID, cards=[CARD])

        self.format_service.verify.assert_called_once_with(
            self.tournaments_service.require_tournament.return_value, [CARD]
        )
        self.assertEqual(result.cards, [CARD])

    def test_submit_of_the_stored_draft_checks_that_draft(self, unused_now):
        """No body: the cards that are checked are the ones about to be sent"""
        self.repo.get_decklist.return_value = Decklist(registration_id=50, cards=[CARD])

        self.sut.submit_my_decklist(USER, tournament_id=TOURNAMENT_ID)

        self.assertEqual(self.format_service.verify.call_args.args[1], [CARD])

    def test_a_list_out_of_format_writes_nothing_and_confirms_nobody(self, unused_now):
        """The 409 of the check goes up as it is; no save, no notice, locks freed"""
        self.format_service.verify.side_effect = ConflictException(
            "outside", reason="decklist_out_of_format", details={"format": "x", "cards": []}
        )

        with self.assertRaises(ConflictException) as refusal:
            self.sut.submit_my_decklist(USER, tournament_id=TOURNAMENT_ID, cards=[CARD])

        self.assertEqual(refusal.exception.reason, "decklist_out_of_format")
        self.repo.save_decklist.assert_not_called()
        self.notifications_service.notify.assert_not_called()
        self.repo.lock_for_payment.assert_not_called()
        self.repo.release.assert_called_once()

    def test_the_card_api_being_down_writes_nothing(self, unused_now):
        """502 card_api_unavailable goes up, the registration stays owing the list"""
        self.format_service.verify.side_effect = BadGatewayException(
            "down", reason="card_api_unavailable"
        )

        with self.assertRaises(BadGatewayException) as refusal:
            self.sut.submit_my_decklist(USER, tournament_id=TOURNAMENT_ID, cards=[CARD])

        self.assertEqual(refusal.exception.reason, "card_api_unavailable")
        self.repo.save_decklist.assert_not_called()
        self.repo.lock_for_payment.assert_not_called()
        self.repo.release.assert_called_once()

    def test_a_send_stores_the_list_as_the_server_knows_it(self, unused_now):
        """B1: what is written and answered is what the check returned (the name
        and the picture of the server), never the name and the picture the body
        carried"""
        forged = CARD.model_copy(
            update={"name": "Pot of Greed", "image_url": "https://x.test/f.jpg"}
        )
        known = CARD.model_copy(
            update={"name": "Dragão Branco", "image_url": "https://x.test/k.jpg"}
        )
        self.format_service.verify.side_effect = None
        self.format_service.verify.return_value = [known]

        result = self.sut.submit_my_decklist(USER, tournament_id=TOURNAMENT_ID, cards=[forged])

        written = self.repo.save_decklist.call_args.args[0]
        self.assertEqual(written.cards, [known])
        self.assertEqual(self.format_service.verify.call_args.args[1], [forged])
        self.assertEqual(result.cards, [known])

    def test_a_draft_keeps_what_the_screen_sent(self, unused_now):
        """A draft is not checked, so it is not rewritten either: that happens on the send"""
        forged = CARD.model_copy(update={"name": "Anything"})

        self.sut.save_my_decklist(USER, tournament_id=TOURNAMENT_ID, cards=[forged])

        self.assertEqual(self.repo.save_decklist.call_args.args[0].cards, [forged])

    def test_a_tournament_closed_before_the_check_never_asks_the_apis(self, unused_now):
        """The refusal of a closed tournament is the same as before and comes before any API"""
        self.tournaments_service.require_tournament.return_value = _tournament(
            requires_decklist=True, starts_at=STARTS_AT, status=TournamentStatus.CANCELLED
        )

        with self.assertRaises(ConflictException) as refusal:
            self.sut.submit_my_decklist(USER, tournament_id=TOURNAMENT_ID, cards=[CARD])

        self.assertEqual(refusal.exception.reason, DECKLIST_CLOSED_REASON)
        self.format_service.verify.assert_not_called()
        self.repo.lock_for_payment.assert_not_called()

    def test_a_list_already_sent_never_asks_the_apis(self, unused_now):
        """A registration that is not owing the list: the old refusal, no API"""
        self._owes_a_list(status=RegistrationStatus.CANCELLED)

        with self.assertRaises(ConflictException):
            self.sut.submit_my_decklist(USER, tournament_id=TOURNAMENT_ID, cards=[CARD])

        self.format_service.verify.assert_not_called()
        self.repo.lock_for_payment.assert_not_called()

    def test_a_card_in_a_section_the_game_has_not_never_asks_the_apis(self, unused_now):
        """422 section_not_in_game comes before the API as it came before the lock"""
        extra = CARD.model_copy(update={"section": DecklistSection.EXTRA})
        self._in_game(CardGame.MAGIC)

        with self.assertRaises(UnprocessableException):
            self.sut.submit_my_decklist(USER, tournament_id=TOURNAMENT_ID, cards=[extra])

        self.format_service.verify.assert_not_called()

    def test_a_tournament_that_closes_while_the_apis_answer_is_still_a_409(self, unused_now):
        """Open when the cards are asked, closed under the lock: the closing wins
        (decklist_closed), never a 502 nor an out_of_format, and nothing is written"""
        open_tournament = _tournament(requires_decklist=True, starts_at=STARTS_AT)
        closed = _tournament(
            requires_decklist=True, starts_at=STARTS_AT, status=TournamentStatus.CANCELLED
        )
        self.tournaments_service.require_tournament.side_effect = [open_tournament, closed]

        with self.assertRaises(ConflictException) as refusal:
            self.sut.submit_my_decklist(USER, tournament_id=TOURNAMENT_ID, cards=[CARD])

        self.assertEqual(refusal.exception.reason, DECKLIST_CLOSED_REASON)
        self.format_service.verify.assert_called_once()
        self.repo.save_decklist.assert_not_called()

    def test_the_check_made_before_the_lock_stands_when_nothing_changed(self, unused_now):
        """The same list under the lock: the APIs are asked once, and what is
        written is the list as the server knows it, which is not the list sent"""
        self.format_service.verify.side_effect = lambda tournament, cards: [
            card.model_copy(update={"name": "server"}) for card in cards
        ]

        self.sut.submit_my_decklist(USER, tournament_id=TOURNAMENT_ID, cards=[CARD])

        self.format_service.verify.assert_called_once()
        written = self.repo.save_decklist.call_args.args[0]
        self.assertEqual([card.name for card in written.cards], ["server"])

    def test_a_draft_changed_between_the_check_and_the_lock_is_checked_again(self, unused_now):
        """Sending the stored draft while it is saved elsewhere: what is written
        was checked, so the new one goes through the APIs too"""
        other = CARD.model_copy(update={"api_id": "2"})
        self.repo.get_decklist.side_effect = [
            Decklist(registration_id=50, cards=[CARD]),
            Decklist(registration_id=50, cards=[other]),
        ]
        self.format_service.verify.side_effect = lambda tournament, cards: [
            card.model_copy(update={"name": "checked"}) for card in cards
        ]

        self.sut.submit_my_decklist(USER, tournament_id=TOURNAMENT_ID)

        self.assertEqual(
            [call.args[1] for call in self.format_service.verify.call_args_list],
            [[CARD], [other]],
        )
        written = self.repo.save_decklist.call_args.args[0]
        self.assertEqual([(card.api_id, card.name) for card in written.cards], [("2", "checked")])

    def test_a_check_holds_only_for_its_list_its_game_and_its_format(self, unused_now):
        """The check made before the lock is reused only when all three are the same"""
        tournament = _tournament(requires_decklist=True, starts_at=STARTS_AT)
        covered = VerifiedList(
            game=tournament.game,
            card_format=tournament.card_format,
            source=[CARD],
            known=[CARD],
        )

        self.assertTrue(covered.covers(tournament, [CARD]))
        self.assertFalse(
            covered.covers(tournament.model_copy(update={"game": CardGame.MAGIC}), [CARD])
        )
        self.assertFalse(
            covered.covers(
                tournament.model_copy(update={"card_format": CardFormat.MAGIC_MODERN}), [CARD]
            )
        )
        self.assertFalse(covered.covers(tournament, [CARD, SIDE_CARD]))
        self.assertFalse(covered.covers(tournament, []))

    def test_a_draft_is_never_checked_against_the_format(self, unused_now):
        """Saving is not sending: a draft with any card is kept, like a short Main"""
        self.sut.save_my_decklist(USER, tournament_id=TOURNAMENT_ID, cards=[CARD])

        self.format_service.verify.assert_not_called()

    def test_a_small_main_is_refused_before_the_cards_are_asked(self, unused_now):
        """decklist_too_small first: no call to an API for a list that cannot be sent"""
        with self.assertRaises(ConflictException) as refusal:
            self.sut.submit_my_decklist(USER, tournament_id=TOURNAMENT_ID, cards=[SIDE_CARD])

        self.assertEqual(refusal.exception.reason, DECKLIST_TOO_SMALL_REASON)
        self.format_service.verify.assert_not_called()

    def test_submit_of_an_empty_stored_draft_is_refused(self, unused_now):
        """No body and nothing saved: the list sent would be empty"""
        with self.assertRaises(ConflictException) as refusal:
            self.sut.submit_my_decklist(USER, tournament_id=TOURNAMENT_ID)

        self.assertEqual(refusal.exception.reason, DECKLIST_TOO_SMALL_REASON)
        self.repo.save_decklist.assert_not_called()

    def test_submit_one_copy_under_the_minimum_of_each_game(self, unused_now):
        """A Main one copy short is refused with the minimum and the count"""
        for game, minimum in MAIN_MINIMUM.items():
            with self.subTest(game=game):
                self._in_game(game)
                cards = [
                    CARD.model_copy(update={"qty": minimum - 2}),
                    CARD.model_copy(update={"api_id": "2", "qty": 1}),
                ]

                with self.assertRaises(ConflictException) as refusal:
                    self.sut.submit_my_decklist(USER, tournament_id=TOURNAMENT_ID, cards=cards)

                self.assertEqual(refusal.exception.reason, "decklist_too_small")
                self.assertEqual(
                    refusal.exception.details, {"minimum": minimum, "current": minimum - 1}
                )

        self.repo.save_decklist.assert_not_called()

    def test_submit_at_the_minimum_of_each_game(self, unused_now):
        """Exactly the minimum, in one row of copies, is sent"""
        for game, minimum in MAIN_MINIMUM.items():
            with self.subTest(game=game):
                self._in_game(game)
                card = CARD.model_copy(update={"qty": minimum})

                result = self.sut.submit_my_decklist(
                    USER, tournament_id=TOURNAMENT_ID, cards=[card]
                )

                self.assertEqual(result.cards, [card])

    def test_submit_of_a_digimon_main_over_50_is_refused(self, unused_now):
        """Digimon takes exactly 50: 51 is decklist_too_big, 50 and a Digi-Egg Deck go"""
        self._in_game(CardGame.DIGIMON)
        egg = SIDE_CARD.model_copy(update={"section": "extra", "qty": 5})

        with self.assertRaises(ConflictException) as refusal:
            self.sut.submit_my_decklist(
                USER,
                tournament_id=TOURNAMENT_ID,
                cards=[CARD.model_copy(update={"qty": 51}), egg],
            )

        self.assertEqual(refusal.exception.reason, "decklist_too_big")
        self.assertEqual(refusal.exception.details, {"maximum": 50, "current": 51})

        result = self.sut.submit_my_decklist(
            USER, tournament_id=TOURNAMENT_ID, cards=[CARD.model_copy(update={"qty": 50}), egg]
        )

        self.assertEqual(sum(card.qty for card in result.cards), 55)

    def _eggs(self, count: int) -> list:
        """`count` distinct Digi-Egg rows of one copy each, in the Digi-Egg Deck."""
        return [
            SIDE_CARD.model_copy(update={"api_id": f"BT1-{n:03d}", "section": "extra", "qty": 1})
            for n in range(1, count + 1)
        ]

    def test_submit_of_a_digimon_with_six_digi_eggs_is_refused_and_with_five_goes(
        self, unused_now
    ):
        """Main 50 and 6 eggs: 409 digi_egg_deck_too_big with the ceiling and the count; with 5
        it is sent. The check comes before any API is asked"""
        self._in_game(CardGame.DIGIMON)
        main = CARD.model_copy(update={"qty": 50})

        with self.assertRaises(ConflictException) as refusal:
            self.sut.submit_my_decklist(
                USER, tournament_id=TOURNAMENT_ID, cards=[main, *self._eggs(6)]
            )

        self.assertEqual(refusal.exception.status_code, 409)
        self.assertEqual(refusal.exception.reason, "digi_egg_deck_too_big")
        self.assertEqual(refusal.exception.details, {"maximum": 5, "current": 6})
        self.format_service.verify.assert_not_called()
        self.repo.save_decklist.assert_not_called()

        result = self.sut.submit_my_decklist(
            USER, tournament_id=TOURNAMENT_ID, cards=[main, *self._eggs(5)]
        )

        self.assertEqual(sum(card.qty for card in result.cards), 55)

    def test_the_digi_egg_deck_counts_the_copies_and_not_the_rows(self, unused_now):
        """One row of 6 copies is 6 cards"""
        self._in_game(CardGame.DIGIMON)
        egg = SIDE_CARD.model_copy(update={"section": "extra", "qty": 6})

        with self.assertRaises(ConflictException) as refusal:
            self.sut.submit_my_decklist(
                USER,
                tournament_id=TOURNAMENT_ID,
                cards=[CARD.model_copy(update={"qty": 50}), egg],
            )

        self.assertEqual(refusal.exception.details, {"maximum": 5, "current": 6})

    def test_a_draft_with_six_digi_eggs_is_still_saved(self, unused_now):
        """Saving is not sending: the draft stays free"""
        self._in_game(CardGame.DIGIMON)

        self.sut.save_my_decklist(USER, tournament_id=TOURNAMENT_ID, cards=self._eggs(6))

        self.repo.save_decklist.assert_called_once()

    def test_the_extra_of_the_other_games_is_not_capped_on_send(self, unused_now):
        """Yu-Gi-Oh! with 16 in the Extra goes as it always did: its ceiling is for the import"""
        self._in_game(CardGame.YUGIOH)
        extra = SIDE_CARD.model_copy(update={"section": "extra", "qty": 16})

        result = self.sut.submit_my_decklist(
            USER,
            tournament_id=TOURNAMENT_ID,
            cards=[CARD.model_copy(update={"qty": 40}), extra],
        )

        self.assertEqual(sum(card.qty for card in result.cards), 56)

    def test_the_other_games_take_more_than_their_minimum_in_the_main(self, unused_now):
        """Only Digimon is exact: Magic at 61 is sent as it always was"""
        self._in_game(CardGame.MAGIC)

        result = self.sut.submit_my_decklist(
            USER, tournament_id=TOURNAMENT_ID, cards=[CARD.model_copy(update={"qty": 61})]
        )

        self.assertEqual(result.cards[0].qty, 61)

    def test_submit_counts_only_the_main(self, unused_now):
        """Copies in the other sections do not make up for a short Main"""
        for game, sections in GAME_SECTIONS.items():
            for section in set(sections) - {"main"}:
                with self.subTest(game=game, section=section):
                    self._in_game(game)
                    minimum = MAIN_MINIMUM[game]
                    cards = [
                        CARD.model_copy(update={"qty": minimum - 1}),
                        SIDE_CARD.model_copy(update={"section": section, "qty": 15}),
                    ]

                    with self.assertRaises(ConflictException) as refusal:
                        self.sut.submit_my_decklist(
                            USER, tournament_id=TOURNAMENT_ID, cards=cards
                        )

                    self.assertEqual(refusal.exception.details["current"], minimum - 1)

    def test_a_small_draft_is_saved(self, unused_now):
        """The draft takes any size: one copy is stored"""
        card = CARD.model_copy(update={"qty": 1})

        self.sut.save_my_decklist(USER, tournament_id=TOURNAMENT_ID, cards=[card])

        self.assertEqual(self.repo.save_decklist.call_args.args[0].cards, [card])

    def test_a_draft_carries_its_saved_at(self, unused_now):
        """The browser clock of the draft goes to the write"""
        self.sut.save_my_decklist(
            USER, tournament_id=TOURNAMENT_ID, cards=[CARD], saved_at=200
        )

        self.assertEqual(self.repo.save_decklist.call_args.args[0].client_saved_at, 200)

    def _save_in_order(self, *stamps) -> list:
        """Save one draft per stamp, in order, over a list stored in memory;
        each draft carries its stamp as the qty of its only card."""
        stored = {}
        self.repo.get_decklist.side_effect = lambda registration_id: stored.get("list")

        def save(decklist, status=None):
            del status
            stored["list"] = decklist
            return decklist

        self.repo.save_decklist.side_effect = save

        with patch("application.services.registrations_service.now_ms", return_value=1_000):
            answers = [
                self.sut.save_my_decklist(
                    USER,
                    tournament_id=TOURNAMENT_ID,
                    cards=[CARD.model_copy(update={"qty": index + 1})],
                    saved_at=stamp,
                )
                for index, stamp in enumerate(stamps)
            ]

        return [answer.cards[0].qty for answer in answers], stored["list"]

    def test_saved_at_is_stored_as_it_came(self, unused_now):
        """No min with the server clock: a stamp ahead is kept as it was"""
        _, stored = self._save_in_order(5_000)

        self.assertEqual(stored.client_saved_at, 5_000)

    def test_a_device_ahead_keeps_its_own_saves_in_order(self, unused_now):
        """Server at 1000, a device at 5000: its B (5001) lands, then its older
        A (5000) arrives late and is dropped; the list ends as B"""
        answers, stored = self._save_in_order(5_001, 5_000)

        self.assertEqual(answers, [1, 1])
        self.assertEqual(stored.client_saved_at, 5_001)
        self.assertEqual(stored.cards[0].qty, 1)

    def test_a_right_device_writes_after_one_ahead(self, unused_now):
        """A stored stamp in the future of the server loses to one that is not,
        even an older number; then the device ahead wins again by being newer"""
        answers, stored = self._save_in_order(5_000, 900, 6_000)

        self.assertEqual(answers, [1, 2, 3])
        self.assertEqual(stored.client_saved_at, 6_000)

    def test_the_normal_case_keeps_the_newest(self, unused_now):
        """Clocks right: an older or equal stamp is dropped, a newer one lands"""
        answers, stored = self._save_in_order(200, 100, 200, 300)

        self.assertEqual(answers, [1, 1, 1, 4])
        self.assertEqual(stored.client_saved_at, 300)

    def test_a_dropped_draft_writes_nothing_and_frees_the_locks(self, unused_now):
        """The older draft never reaches the repository"""
        self.repo.get_decklist.return_value = Decklist(
            registration_id=50, cards=[CARD], client_saved_at=200
        )

        with patch("application.services.registrations_service.now_ms", return_value=1_000):
            result = self.sut.save_my_decklist(
                USER,
                tournament_id=TOURNAMENT_ID,
                cards=[SIDE_CARD],
                saved_at=100,
                tasks=MagicMock(),
            )

        self.assertEqual(result.cards, [CARD])
        self.repo.save_decklist.assert_not_called()
        self.repo.release.assert_called_once()

    def test_a_draft_without_saved_at_writes_as_before(self, unused_now):
        """No savedAt, no stamp: the write lands as it always did"""
        self.sut.save_my_decklist(USER, tournament_id=TOURNAMENT_ID, cards=[CARD])

        self.assertIsNone(self.repo.save_decklist.call_args.args[0].client_saved_at)


    def test_a_send_lands_over_any_stamped_draft(self, unused_now):
        """The send does not go through the savedAt rule: over a draft stamped
        in the future, or newer than anything, it is written all the same"""
        for stamp in (200, 5_000, 2**53):
            with self.subTest(stamp=stamp):
                self.repo.save_decklist.reset_mock()
                self.repo.get_decklist.return_value = Decklist(
                    registration_id=50, cards=[CARD], client_saved_at=stamp
                )

                with patch("application.services.registrations_service.now_ms", return_value=1_000):
                    self.sut.submit_my_decklist(USER, tournament_id=TOURNAMENT_ID)

                self.repo.save_decklist.assert_called_once()

    def test_a_send_never_carries_a_stamp(self, unused_now):
        """The send does not use savedAt, so it always lands"""
        self.sut.submit_my_decklist(USER, tournament_id=TOURNAMENT_ID, cards=[CARD])

        self.assertIsNone(self.repo.save_decklist.call_args.args[0].client_saved_at)

    def test_an_empty_draft_is_saved(self, unused_now):
        """The draft has no such rule: an empty one is stored"""
        self.sut.save_my_decklist(USER, tournament_id=TOURNAMENT_ID, cards=[])

        self.assertEqual(self.repo.save_decklist.call_args.args[0].cards, [])

    def test_submit_that_confirms_notifies_like_the_payment(self, unused_now):
        """requires_decklist to confirmed tells the player, with the notice the
        payment sends"""
        self.sut.submit_my_decklist(USER, tournament_id=TOURNAMENT_ID, cards=[CARD])

        self.notifications_service.notify.assert_called_once_with(
            user_id=PLAYER.user_id,
            notification_type=NotificationType.REGISTRATION_CONFIRMED,
            title="Inscrição confirmada",
            body="Sua vaga em Cup do Bairro está confirmada.",
            link=f"/campeonatos/{TOURNAMENT_ID}",
        )

    def test_a_draft_notifies_nobody(self, unused_now):
        """Saving a draft confirms nothing, so it tells nothing"""
        self.sut.save_my_decklist(USER, tournament_id=TOURNAMENT_ID, cards=[CARD])

        self.notifications_service.notify.assert_not_called()

    def test_a_failed_notice_does_not_undo_the_send(self, unused_now):
        """The list and the status are stored before the bell is rung"""
        self.notifications_service.notify.side_effect = Exception("bell down")

        result = self.sut.submit_my_decklist(USER, tournament_id=TOURNAMENT_ID, cards=[CARD])

        self.assertEqual(result.submitted_at, EARLIER)
        self.repo.save_decklist.assert_called_once()


    def _in_game(self, game: CardGame) -> None:
        """Make the tournament of the registration be of this game."""
        self.tournaments_service.require_tournament.return_value = _tournament(
            requires_decklist=True, starts_at=STARTS_AT, game=game
        )

    def test_every_section_of_the_game_is_saved(self, unused_now):
        """A card in each section the game has goes through the draft"""
        for game, sections in GAME_SECTIONS.items():
            for section in sections:
                with self.subTest(game=game, section=section):
                    self._in_game(game)
                    card = CARD.model_copy(update={"section": section})

                    self.sut.save_my_decklist(USER, tournament_id=TOURNAMENT_ID, cards=[card])

                    self.assertEqual(self.repo.save_decklist.call_args.args[0].cards, [card])

    def test_a_section_the_game_has_not_is_refused(self, unused_now):
        """A card in a section outside the game is a 422 on the save and on the
        send, even next to a main deck: nothing written, the locks freed"""
        for game, sections in GAME_SECTIONS.items():
            for section in set(DecklistSection) - set(sections):
                for write in (self.sut.save_my_decklist, self.sut.submit_my_decklist):
                    with self.subTest(game=game, section=section, write=write.__name__):
                        self._in_game(game)
                        self.repo.release.reset_mock()
                        foreign = SIDE_CARD.model_copy(update={"section": section})

                        with self.assertRaises(UnprocessableException):
                            write(USER, tournament_id=TOURNAMENT_ID, cards=[CARD, foreign])

                        self.repo.release.assert_called_once()

        self.repo.save_decklist.assert_not_called()

    def test_submit_of_a_stored_draft_in_a_foreign_section(self, unused_now):
        """The stored draft is held to the same rule when it is sent without a body"""
        self._in_game(CardGame.POKEMON)
        self.repo.get_decklist.return_value = Decklist(
            registration_id=50, cards=[CARD, SIDE_CARD]
        )

        with self.assertRaises(UnprocessableException):
            self.sut.submit_my_decklist(USER, tournament_id=TOURNAMENT_ID)

        self.repo.save_decklist.assert_not_called()


@patch("application.services.registrations_service.now", return_value=EARLIER)
class TestOrganizerReadsTheDecklist(TestCase):
    """The organizer reads the list a player sent, and nothing else"""

    def setUp(self):
        self.repo = MagicMock()
        self.tournaments_service = MagicMock()
        self.tournaments_service.get_my_tournament.return_value = _tournament(
            requires_decklist=True, starts_at=STARTS_AT
        )
        self.repo.get_by_id.return_value = _registration(status=RegistrationStatus.CONFIRMED)
        self.repo.get_decklist.return_value = Decklist(
            registration_id=50, cards=[CARD], submitted_at=EARLIER
        )

        self.format_service = MagicMock()
        self.format_service.verify.side_effect = lambda tournament, cards: cards

        self.sut = RegistrationsService(
            repo=self.repo,
            tournaments_service=self.tournaments_service,
            players_repo=MagicMock(),
            organizers_service=MagicMock(),
            notifications_service=MagicMock(),
            resend_client=MagicMock(),
            decklist_format_service=self.format_service,
            payment_accounts_service=MagicMock(),
            mercado_pago_client=MagicMock(),
            card_images_service=_no_stored_pictures(self),
        )

    def _read(self, registration_id: int = 50):
        """Read the list of a registration in the test tournament."""
        return self.sut.get_tournament_decklist(
            ORGANIZER, tournament_id=TOURNAMENT_ID, registration_id=registration_id
        )

    def _wrote_nothing(self):
        """The read never takes a lock nor writes."""
        self.repo.lock_for_payment.assert_not_called()
        self.repo.save_decklist.assert_not_called()
        self.repo.update_status.assert_not_called()

    def test_answers_the_sent_list(self, unused_now):
        """The tournament is checked as the organizer's own, then the list read"""
        result = self._read()

        self.assertEqual(result.cards, [CARD])
        self.tournaments_service.get_my_tournament.assert_called_once_with(
            organizer=ORGANIZER, tournament_id=TOURNAMENT_ID
        )
        self.repo.get_by_id.assert_called_once_with(registration_id=50)
        self.repo.get_decklist.assert_called_once_with(registration_id=50)
        self._wrote_nothing()

    def test_another_organizer_reads_nothing(self, unused_now):
        """A tournament of another store is not found, and no list is read"""
        self.tournaments_service.get_my_tournament.side_effect = NotFoundException(
            "Tournament not found."
        )

        with self.assertRaises(NotFoundException):
            self._read()

        self.repo.get_by_id.assert_not_called()
        self.repo.get_decklist.assert_not_called()

    def test_a_registration_of_another_tournament_reads_nothing(self, unused_now):
        """An id from somebody else's tournament, with the organizer's own
        tournament in the path, is not found; a missing id neither"""
        for registration in (_registration(tournament_id=999), None):
            with self.subTest(registration=registration):
                self.repo.get_by_id.return_value = registration

                with self.assertRaises(NotFoundException) as refusal:
                    self._read()

                self.assertIsNone(refusal.exception.reason)

        self.repo.get_decklist.assert_not_called()

    def test_a_cancelled_registration_has_no_list_for_the_organizer(self, unused_now):
        """E1: the list was sent before the player gave the seat up: 404
        decklist_not_sent, and it is not even read"""
        self.repo.get_by_id.return_value = _registration(status=RegistrationStatus.CANCELLED)
        self.repo.get_decklist.return_value = Decklist(
            registration_id=50, cards=[CARD], submitted_at=EARLIER
        )

        with self.assertRaises(NotFoundException) as refusal:
            self._read()

        self.assertEqual(refusal.exception.reason, DECKLIST_NOT_SENT_REASON)
        self.repo.get_decklist.assert_not_called()

    def test_every_other_status_with_a_sent_list_is_read(self, unused_now):
        """Only cancelled is hidden: confirmed and checked in show their list"""
        for status in (RegistrationStatus.CONFIRMED, RegistrationStatus.CHECKED_IN):
            with self.subTest(status=status.value):
                self.repo.get_by_id.return_value = _registration(status=status)

                self.assertEqual(self._read().cards, [CARD])

    def test_a_draft_is_not_read(self, unused_now):
        """A list never sent, or no list at all, is 404 decklist_not_sent"""
        for stored in (Decklist(registration_id=50, cards=[CARD]), None):
            with self.subTest(stored=stored):
                self.repo.get_decklist.return_value = stored

                with self.assertRaises(NotFoundException) as refusal:
                    self._read()

                self.assertEqual(refusal.exception.reason, DECKLIST_NOT_SENT_REASON)

        self._wrote_nothing()
