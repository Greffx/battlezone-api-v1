"""
@module: test_store_credits_service
"""

from datetime import datetime
from unittest import TestCase
from unittest.mock import MagicMock

from application.domain.enums.store_credit_reason import StoreCreditReason
from application.domain.models.address import Address
from application.domain.models.company import Company
from application.domain.models.organizer import Organizer
from application.domain.models.player import Player
from application.domain.models.store_credit import (
    PlayerStoreCredit,
    StoreCreditBalance,
    StoreCreditEntry,
)
from application.domain.models.user import User
from application.services.store_credits_service import StoreCreditsService
from utils.exceptions.common_exceptions import (
    ConflictException,
    ForbiddenException,
    NotFoundException,
    StoreCreditException,
)

ORGANIZER_ID = 7
OTHER_ORGANIZER_ID = 99
ORGANIZER = Organizer(
    id=ORGANIZER_ID, user_id=1, name="Matheus", email="matheus@example.com"
)
LOGGED_USER = User(
    id=2, name="Gilson", email="gilson@example.com", phone="5551999999999", status=True
)
PLAYER = Player(id=40, user_id=2, name="Gilson", email="gilson@example.com")
WHEN = datetime(2026, 3, 1, 19, 30)
ADDRESS = Address(
    street="Av Ipiranga 100", city="Porto Alegre", state="RS", zip_code="90160091"
)


def _company(**overrides) -> Company:
    """Build a store owned by the logged-in organizer."""
    data = {
        "id": 10,
        "organizer_id": ORGANIZER_ID,
        "name": "Loja Ferro",
        "cnpj": "12345678000199",
        "active": True,
        "address": ADDRESS,
    }
    data.update(overrides)
    return Company(**data)


def _entry(**overrides) -> StoreCreditEntry:
    """Build a movement as the repository answers it."""
    data = {
        "id": 500,
        "company_id": 10,
        "player_id": 40,
        "amount_cents": -2500,
        "reason": StoreCreditReason.REDEMPTION,
        "note": "Booster de Magic",
        "created_by": 1,
        "created_at": WHEN,
    }
    data.update(overrides)
    return StoreCreditEntry(**data)


class _StoreCreditsServiceTestCase(TestCase):
    """The service with its three repositories and the pictures mocked.

    A store that exists and a player that exists, because that is the state
    every one of these suites starts from; a suite that is about one of them
    being missing says so itself.
    """

    def setUp(self):
        self.repo = MagicMock()
        self.companies_repo = MagicMock()
        self.players_repo = MagicMock()
        self.images_service = MagicMock()

        self.companies_repo.get_by_id.return_value = _company()
        self.players_repo.get_by_id.return_value = PLAYER
        self.players_repo.get_by_id_any_state.return_value = PLAYER

        self.sut = StoreCreditsService(
            repo=self.repo,
            companies_repo=self.companies_repo,
            players_repo=self.players_repo,
            images_service=self.images_service,
        )


class TestPlayerStoreCredit(_StoreCreditsServiceTestCase):
    """The wallet and the statement, as the player reads them"""

    def setUp(self):
        super().setUp()
        self.players_repo.get_by_user_id.return_value = PLAYER
        self.images_service.exists.return_value = False

    def test_the_wallet_is_read_for_the_player_behind_the_account(self):
        """The token names a user; the credit belongs to their player row"""
        self.repo.list_balances_by_player.return_value = []

        self.sut.list_my_balances(LOGGED_USER)

        self.assertEqual(
            self.repo.list_balances_by_player.call_args.kwargs, {"player_id": 40}
        )

    def test_the_wallet_says_which_stores_have_a_picture(self):
        """Otherwise the screen finds out with one failed request per store"""
        self.images_service.exists.side_effect = lambda company_id: company_id == 10
        self.repo.list_balances_by_player.return_value = [
            StoreCreditBalance(company=_company(), balance_cents=7500),
            StoreCreditBalance(
                company=_company(id=11, name="Loja Centro"), balance_cents=500
            ),
        ]

        result = self.sut.list_my_balances(LOGGED_USER)

        self.assertEqual([balance.has_image for balance in result], [True, False])

    def test_an_account_with_no_player_profile_has_no_wallet(self):
        """An organizer holds no credit: only a player can"""
        self.players_repo.get_by_user_id.return_value = None

        with self.assertRaises(NotFoundException):
            self.sut.list_my_balances(LOGGED_USER)

    def test_the_statement_is_read_by_store_and_player(self):
        """The key of every read is the pair, never the organizer"""
        self.repo.list_entries.return_value = [_entry()]

        result = self.sut.list_my_entries(LOGGED_USER, company_id=10)

        self.assertEqual(len(result), 1)
        self.assertEqual(
            self.repo.list_entries.call_args.kwargs,
            {"company_id": 10, "player_id": 40},
        )

    def test_a_store_the_player_never_visited_answers_an_empty_statement(self):
        """There is nothing private about a balance of nothing"""
        self.repo.list_entries.return_value = []

        self.assertEqual(self.sut.list_my_entries(LOGGED_USER, company_id=99), [])

    def test_the_statement_needs_a_player_profile_too(self):
        """Same account rule as the wallet, answered the same way"""
        self.players_repo.get_by_user_id.return_value = None

        with self.assertRaises(NotFoundException):
            self.sut.list_my_entries(LOGGED_USER, company_id=10)


class TestOrganizerStoreCredit(_StoreCreditsServiceTestCase):
    """The counter: who holds credit here, and what moved it"""

    def test_the_search_term_travels_to_the_repository(self):
        """Matching on a piece of the name is what the counter types"""
        self.repo.search_balances_by_company.return_value = []

        self.sut.list_company_balances(ORGANIZER, company_id=10, search="gil")

        self.assertEqual(
            self.repo.search_balances_by_company.call_args.kwargs,
            {"company_id": 10, "term": "gil"},
        )

    def test_a_balance_of_zero_is_part_of_the_answer(self):
        """"Nothing left" is the answer the counter needs to hear"""
        self.repo.search_balances_by_company.return_value = [
            PlayerStoreCredit(player_id=40, player_name="Gilson", balance_cents=0)
        ]

        result = self.sut.list_company_balances(ORGANIZER, company_id=10)

        self.assertEqual(result[0].balance_cents, 0)

    def test_another_organizers_store_is_refused(self):
        """403, which is what the contract of these endpoints asks for"""
        self.companies_repo.get_by_id.return_value = _company(
            organizer_id=OTHER_ORGANIZER_ID
        )

        with self.assertRaises(ForbiddenException):
            self.sut.list_company_balances(ORGANIZER, company_id=10)

    def test_a_store_that_does_not_exist_is_a_404(self):
        """Nothing was refused: there is nothing there to refuse"""
        self.companies_repo.get_by_id.return_value = None

        with self.assertRaises(NotFoundException):
            self.sut.list_company_balances(ORGANIZER, company_id=10)

    def test_the_statement_behind_the_counter_is_read_by_store_and_player(self):
        """The same rows the player sees, read by the same key"""
        self.repo.list_entries.return_value = [_entry()]

        self.sut.list_company_entries(ORGANIZER, company_id=10, player_id=40)

        self.assertEqual(
            self.repo.list_entries.call_args.kwargs,
            {"company_id": 10, "player_id": 40},
        )

    def test_the_statement_of_a_player_who_does_not_exist_is_a_404(self):
        """The organizer picked the id off a list that can go stale"""
        self.players_repo.get_by_id.return_value = None
        self.players_repo.get_by_id_any_state.return_value = None

        with self.assertRaises(NotFoundException):
            self.sut.list_company_entries(ORGANIZER, company_id=10, player_id=404)

    def test_the_statement_of_a_player_who_deleted_the_account_still_opens(self):
        """The store owes the balance, so the organizer can read it: the public reader
        answers nothing for the deleted, the one for the organizer does"""
        self.players_repo.get_by_id.return_value = None
        self.repo.list_entries.return_value = [_entry()]

        entries = self.sut.list_company_entries(ORGANIZER, company_id=10, player_id=40)

        self.assertEqual(len(entries), 1)
        self.players_repo.get_by_id_any_state.assert_called_once_with(player_id=40)

    def test_the_statement_of_another_organizers_store_is_refused(self):
        """Ownership is checked before anything is read"""
        self.companies_repo.get_by_id.return_value = _company(
            organizer_id=OTHER_ORGANIZER_ID
        )

        with self.assertRaises(ForbiddenException):
            self.sut.list_company_entries(ORGANIZER, company_id=10, player_id=40)


class TestAddStoreCreditEntry(_StoreCreditsServiceTestCase):
    """Keying a movement in, which is the only way credit is ever spent"""

    def setUp(self):
        super().setUp()
        self.repo.get_balance.return_value = 10000
        self.repo.add_entry.side_effect = lambda entry: entry.model_copy(
            update={"id": 500, "created_at": WHEN}
        )

    def _add(self, **overrides):
        """Record a movement, a redemption of 25 reais by default."""
        data = {
            "company_id": 10,
            "player_id": 40,
            "amount_cents": -2500,
            "reason": StoreCreditReason.REDEMPTION,
            "note": "Booster de Magic",
        }
        data.update(overrides)
        return self.sut.add_entry(ORGANIZER, **data)

    def _written(self) -> StoreCreditEntry:
        """The movement the service handed to the repository."""
        return self.repo.add_entry.call_args.args[0]

    def test_the_movement_is_written_with_the_store_and_the_author(self):
        """The credit is the store's, and somebody keyed this one in"""
        self._add()

        written = self._written()

        self.assertEqual(written.company_id, 10)
        self.assertEqual(written.player_id, 40)
        self.assertEqual(written.amount_cents, -2500)
        self.assertEqual(written.reason, StoreCreditReason.REDEMPTION)
        self.assertEqual(written.note, "Booster de Magic")
        self.assertEqual(written.created_by, ORGANIZER.user_id)
        self.assertIsNone(written.tournament_id)

    def test_the_balance_after_the_movement_comes_back_with_it(self):
        """The counter redraws both numbers from the same instant"""
        self.repo.get_balance.side_effect = [10000, 7500]

        entry, balance = self._add()

        self.assertEqual(entry.id, 500)
        self.assertEqual(balance, 7500)

    def test_a_movement_that_would_overdraw_the_balance_is_refused(self):
        """A negative balance would be the shop asking a player for money"""
        self.repo.get_balance.return_value = 2000

        with self.assertRaises(StoreCreditException) as refusal:
            self._add(amount_cents=-2500)

        self.assertIn("2000", str(refusal.exception))
        self.repo.add_entry.assert_not_called()

    def test_the_refusal_carries_the_available_balance_in_details(self):
        """The screen writes its own sentence in Portuguese from the number"""
        self.repo.get_balance.return_value = 2000

        with self.assertRaises(StoreCreditException) as refusal:
            self._add(amount_cents=-2500)

        self.assertEqual(refusal.exception.details, {"balanceCents": 2000})

    def test_spending_the_balance_down_to_exactly_zero_is_allowed(self):
        """Zero is not negative: the player spent everything they had"""
        self.repo.get_balance.side_effect = [2500, 0]

        _, balance = self._add(amount_cents=-2500)

        self.assertEqual(balance, 0)
        self.repo.add_entry.assert_called_once()

    def test_a_movement_refused_by_the_guard_answers_the_same_400(self):
        """Another sale landed in between, and the statement caught it"""
        self.repo.add_entry.side_effect = None
        self.repo.add_entry.return_value = None
        self.repo.get_balance.side_effect = [10000, 1000]

        with self.assertRaises(StoreCreditException) as refusal:
            self._add(amount_cents=-2500)

        self.assertEqual(refusal.exception.details, {"balanceCents": 1000})

    def test_a_tournament_reason_cannot_arrive_from_the_counter(self):
        """Only the close of a tournament writes those, and it writes once"""
        for reason in (
            StoreCreditReason.TOURNAMENT_CASHBACK,
            StoreCreditReason.TOURNAMENT_PRIZE,
            StoreCreditReason.DECKLIST_REFUND,
        ):
            with self.subTest(reason=reason):
                with self.assertRaises(StoreCreditException):
                    self._add(amount_cents=1000, reason=reason, note="qualquer")

        self.repo.add_entry.assert_not_called()

    def test_a_manual_grant_without_a_note_is_refused(self):
        """Credit appearing for no stated reason is what nobody can audit"""
        with self.assertRaises(StoreCreditException):
            self._add(amount_cents=1000, reason=StoreCreditReason.MANUAL, note=None)

    def test_a_blank_note_is_no_note_at_all(self):
        """Spaces are not an explanation"""
        with self.assertRaises(StoreCreditException):
            self._add(
                amount_cents=1000, reason=StoreCreditReason.ADJUSTMENT, note="   "
            )

    def test_an_adjustment_without_a_note_is_refused(self):
        """A correction that does not say what it corrects is noise"""
        with self.assertRaises(StoreCreditException):
            self._add(
                amount_cents=-100, reason=StoreCreditReason.ADJUSTMENT, note=None
            )

    def test_a_redemption_needs_no_note(self):
        """The player walked out with something: that is the explanation"""
        self._add(note=None)

        self.assertIsNone(self._written().note)

    def test_a_movement_of_zero_cents_is_refused(self):
        """It would be a row in the statement that moves nothing"""
        with self.assertRaises(StoreCreditException):
            self._add(amount_cents=0)

    def test_crediting_at_another_organizers_store_is_refused(self):
        """Ownership is checked before the balance is even read"""
        self.companies_repo.get_by_id.return_value = _company(
            organizer_id=OTHER_ORGANIZER_ID
        )

        with self.assertRaises(ForbiddenException):
            self._add()

        self.repo.get_balance.assert_not_called()

    def test_crediting_a_player_who_does_not_exist_is_a_404(self):
        """Better than a foreign key violation coming back as a 500"""
        self.players_repo.get_by_id.return_value = None
        self.players_repo.get_by_id_any_state.return_value = None

        with self.assertRaises(NotFoundException):
            self._add()

    def test_a_player_who_deleted_the_account_is_never_credited_again(self):
        """Giving credit to somebody who left would grow a debt nobody can collect"""
        self.players_repo.get_by_id.return_value = None

        for reason in (StoreCreditReason.MANUAL, StoreCreditReason.ADJUSTMENT):
            with self.subTest(reason=reason):
                with self.assertRaises(NotFoundException):
                    self._add(amount_cents=5000, reason=reason, note="Troca avulsa")

        self.repo.add_entry.assert_not_called()

    def test_credit_can_be_taken_from_a_player_who_deleted_the_account(self):
        """The way an organizer settles a balance the store refunded offline"""
        self.players_repo.get_by_id.return_value = None
        self.repo.get_balance.return_value = 7500

        self._add(amount_cents=-7500, reason=StoreCreditReason.ADJUSTMENT, note="Reembolso")

        self.assertEqual(self._written().amount_cents, -7500)

    def test_a_manual_grant_is_written_whole(self):
        """The ordinary way an organizer hands credit over the counter"""
        self._add(
            amount_cents=5000,
            reason=StoreCreditReason.MANUAL,
            note="Troca de carta avulsa",
        )

        written = self._written()

        self.assertEqual(written.amount_cents, 5000)
        self.assertEqual(written.reason, StoreCreditReason.MANUAL)
        self.assertEqual(written.note, "Troca de carta avulsa")


class TestStoreCreditCanUndo(_StoreCreditsServiceTestCase):
    """Which movement the counter is offered the undo arrow on"""

    def _statement(self, *entries) -> list:
        """Read the statement the counter sees, with the flag filled in."""
        self.repo.list_entries.return_value = list(entries)

        return self.sut.list_company_entries(ORGANIZER, company_id=10, player_id=40)

    def test_only_the_newest_movement_of_the_pair_can_be_undone(self):
        """Taking an older one back would leave the ones after it dangling"""
        result = self._statement(_entry(id=501), _entry(id=500))

        self.assertEqual([entry.can_undo for entry in result], [True, False])

    def test_the_newest_is_the_highest_id_and_not_the_first_row(self):
        """The order of the statement is presentation; the rule is the id"""
        result = self._statement(_entry(id=500), _entry(id=501))

        self.assertEqual([entry.can_undo for entry in result], [False, True])

    def test_a_cashback_is_never_undoable_even_as_the_newest(self):
        """The close of a tournament wrote it, and it is part of its story"""
        result = self._statement(
            _entry(id=501, reason=StoreCreditReason.TOURNAMENT_CASHBACK, note=None)
        )

        self.assertFalse(result[0].can_undo)

    def test_a_tournament_prize_is_never_undoable_either(self):
        """Same writer, same reason to leave it alone"""
        result = self._statement(
            _entry(id=501, reason=StoreCreditReason.TOURNAMENT_PRIZE, note=None)
        )

        self.assertFalse(result[0].can_undo)

    def test_everything_the_counter_keyed_in_is_undoable(self):
        """What the counter wrote, the counter may take back"""
        for reason in (
            StoreCreditReason.MANUAL,
            StoreCreditReason.REDEMPTION,
            StoreCreditReason.ADJUSTMENT,
        ):
            with self.subTest(reason=reason):
                result = self._statement(_entry(id=501, reason=reason))

                self.assertTrue(result[0].can_undo)

    def test_an_empty_statement_has_nothing_to_undo(self):
        """No movement, no newest movement"""
        self.assertEqual(self._statement(), [])

    def test_a_movement_just_keyed_in_can_be_taken_straight_back(self):
        """It is the newest of the pair, which is what the screen just drew"""
        self.repo.get_balance.return_value = 5000
        self.repo.add_entry.return_value = _entry(id=501)

        entry, _ = self.sut.add_entry(
            ORGANIZER,
            company_id=10,
            player_id=40,
            amount_cents=-2500,
            reason=StoreCreditReason.REDEMPTION,
            note="Booster",
        )

        self.assertTrue(entry.can_undo)


class TestStoreCreditUndo(_StoreCreditsServiceTestCase):
    """Taking the newest movement of a balance back"""

    def setUp(self):
        super().setUp()
        self.repo.get_entry.return_value = _entry(id=500, amount_cents=-2500)
        self.repo.get_last_entry_id.return_value = 500
        self.repo.add_reversal.return_value = _entry(
            id=501, amount_cents=2500, reason=StoreCreditReason.ADJUSTMENT
        )
        self.repo.get_balance.return_value = 7500

    def _undo(self):
        """Take the movement this suite drives back."""
        return self.sut.undo_entry(
            ORGANIZER, company_id=10, player_id=40, entry_id=500
        )

    def test_a_movement_of_a_player_who_deleted_the_account_can_still_be_undone(self):
        """The undo reaches the same player the statement reached"""
        self.players_repo.get_by_id.return_value = None

        self._undo()

        self.repo.add_reversal.assert_called_once()

    def test_the_undo_writes_the_opposite_amount(self):
        """Nothing is deleted: the balance moves back by a movement"""
        self._undo()

        written = self.repo.add_reversal.call_args.args[0]

        self.assertEqual(written.amount_cents, 2500)
        self.assertEqual(written.company_id, 10)
        self.assertEqual(written.player_id, 40)

    def test_the_undo_is_an_adjustment_with_a_note_of_its_own(self):
        """A correction in either direction, and the note says what it is"""
        self._undo()

        written = self.repo.add_reversal.call_args.args[0]

        self.assertEqual(written.reason, StoreCreditReason.ADJUSTMENT)
        self.assertIn("500", written.note)
        self.assertIn("redemption", written.note)

    def test_the_undo_is_signed_by_whoever_undid_it(self):
        """Behind the counter the question is who did this"""
        self._undo()

        self.assertEqual(
            self.repo.add_reversal.call_args.args[0].created_by, ORGANIZER.user_id
        )

    def test_the_undo_names_the_movement_it_is_undoing_to_the_write(self):
        """The write re-checks it inside the lock, which is the real guard"""
        self._undo()

        self.assertEqual(self.repo.add_reversal.call_args.kwargs, {"undone_id": 500})

    def test_the_undo_answers_the_movement_and_the_new_balance(self):
        """The counter redraws both numbers from one answer"""
        entry, balance = self._undo()

        self.assertEqual(entry.id, 501)
        self.assertEqual(balance, 7500)

    def test_the_undo_can_itself_be_undone(self):
        """It is an adjustment the counter wrote, so it reverses in turn"""
        entry, _ = self._undo()

        self.assertTrue(entry.can_undo)

    def test_a_movement_that_does_not_exist_answers_404(self):
        """Nothing to take back"""
        self.repo.get_entry.return_value = None

        with self.assertRaises(NotFoundException):
            self._undo()

        self.repo.add_reversal.assert_not_called()

    def test_a_movement_of_another_store_answers_404(self):
        """The pair in the path is checked and not trusted"""
        self.repo.get_entry.return_value = _entry(id=500, company_id=11)

        with self.assertRaises(NotFoundException):
            self._undo()

        self.repo.add_reversal.assert_not_called()

    def test_a_movement_of_another_player_answers_404(self):
        """A balance belongs to one player at one store"""
        self.repo.get_entry.return_value = _entry(id=500, player_id=41)

        with self.assertRaises(NotFoundException):
            self._undo()

        self.repo.add_reversal.assert_not_called()

    def test_a_store_of_another_organizer_is_refused(self):
        """Nobody takes back somebody else's credit"""
        self.companies_repo.get_by_id.return_value = _company(
            organizer_id=OTHER_ORGANIZER_ID
        )

        with self.assertRaises(ForbiddenException):
            self._undo()

        self.repo.add_reversal.assert_not_called()

    def test_a_cashback_cannot_be_undone(self):
        """The close of a tournament wrote it, and it says so in the refusal"""
        self.repo.get_entry.return_value = _entry(
            id=500, reason=StoreCreditReason.TOURNAMENT_CASHBACK, note=None
        )

        with self.assertRaises(ConflictException) as refused:
            self._undo()

        self.assertEqual(refused.exception.reason, "reason_not_undoable")
        self.repo.add_reversal.assert_not_called()

    def test_a_movement_that_is_not_the_newest_answers_409(self):
        """A sale was rung up after the screen was drawn"""
        self.repo.get_last_entry_id.return_value = 501

        with self.assertRaises(ConflictException) as refused:
            self._undo()

        self.assertEqual(refused.exception.reason, "not_the_last_entry")
        self.repo.add_reversal.assert_not_called()

    def test_a_movement_overtaken_between_the_check_and_the_write_answers_409(self):
        """The lock refused it, and the refusal is read back from the table"""
        self.repo.add_reversal.return_value = None
        self.repo.get_last_entry_id.side_effect = [500, 502]

        with self.assertRaises(ConflictException) as refused:
            self._undo()

        self.assertEqual(refused.exception.reason, "not_the_last_entry")

    def test_an_undo_that_would_overdraw_the_balance_is_refused(self):
        """The statement is the authority on that, whatever was read before"""
        self.repo.add_reversal.return_value = None
        self.repo.get_last_entry_id.side_effect = [500, 500]
        self.repo.get_balance.return_value = 300

        with self.assertRaises(StoreCreditException) as refused:
            self._undo()

        self.assertEqual(refused.exception.details, {"balanceCents": 300})
