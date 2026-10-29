"""
@module: test_registrations_card_images

How the decklist routes of RegistrationsService use the stored card pictures:
the download after a save, the addresses swapped in the answers, and the
address of the browser never being the one downloaded.
"""

import shutil
from datetime import datetime
from pathlib import Path
from tempfile import mkdtemp
from unittest import TestCase
from unittest.mock import MagicMock, patch

import requests

from application.domain.enums.card_game import CardGame
from application.domain.enums.decklist_section import DecklistSection
from application.domain.enums.registration_status import RegistrationStatus
from application.domain.models.card import Card
from application.domain.models.decklist import Decklist, DecklistCard
from application.services.card_images_service import CardImagesService
from application.services.registrations_service import RegistrationsService
from utils.exceptions.common_exceptions import ConflictException

from tests.unit.services.test_registrations_service import (
    ORGANIZER,
    PLAYER,
    TOURNAMENT_ID,
    USER,
    _registration,
    _tournament,
)

EARLIER = datetime(2099, 10, 1, 12)
STARTS_AT = datetime(2099, 10, 5, 14)
API_URL = "https://images.ygoprodeck.com/images/cards_small/89631139.jpg"
# What a browser could send: the server must never fetch it.
FOREIGN_URL = "https://169.254.169.254/latest/meta-data/x.jpg"

CARD = DecklistCard(
    api_id="89631139",
    name="Blue-Eyes White Dragon",
    image_url=FOREIGN_URL,
    section=DecklistSection.MAIN,
    qty=40,
)


@patch("application.services.registrations_service.now", return_value=EARLIER)
class TestRegistrationsCardImages(TestCase):
    """The card pictures around the decklist writes and reads"""

    def setUp(self):
        self.repo = MagicMock()
        self.tournaments_service = MagicMock()
        self.tournaments_service.require_tournament.return_value = _tournament(
            requires_decklist=True, starts_at=STARTS_AT
        )
        self.tournaments_service.get_my_tournament.return_value = (
            self.tournaments_service.require_tournament.return_value
        )
        players_repo = MagicMock()
        players_repo.get_by_user_id.return_value = PLAYER
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.REQUIRES_DECKLIST
        )
        self.repo.lock_for_payment.side_effect = (
            lambda **_: self.repo.get_by_player_and_tournament.return_value
        )
        self.repo.get_decklist.return_value = None
        self.repo.save_decklist.side_effect = lambda decklist, status=None: decklist

        self.card_images = MagicMock()
        self.card_images.localize.side_effect = lambda game, decklist: decklist.model_copy(
            update={"registration_id": -1}
        )
        self.card_images.restore.side_effect = lambda game, cards: cards
        self.tasks = MagicMock()

        self.format_service = MagicMock()
        self.format_service.verify.side_effect = lambda tournament, cards: cards

        self.sut = RegistrationsService(
            repo=self.repo,
            tournaments_service=self.tournaments_service,
            players_repo=players_repo,
            organizers_service=MagicMock(),
            notifications_service=MagicMock(),
            resend_client=MagicMock(),
            decklist_format_service=self.format_service,
            payment_accounts_service=MagicMock(),
            mercado_pago_client=MagicMock(),
            card_images_service=self.card_images,
        )

    def test_every_write_queues_the_download_of_its_cards(self, unused_now):
        """Save and send queue the download by game and ids only: the address
        the browser sent goes nowhere near it"""
        for write in (self.sut.save_my_decklist, self.sut.submit_my_decklist):
            with self.subTest(write=write.__name__):
                self.tasks.reset_mock()

                write(USER, tournament_id=TOURNAMENT_ID, cards=[CARD], tasks=self.tasks)

                self.tasks.add_task.assert_called_once_with(
                    self.card_images.download_missing, CardGame.YUGIOH, ["89631139"]
                )
                self.assertNotIn(FOREIGN_URL, repr(self.tasks.add_task.call_args))

        self.card_images.download_missing.assert_not_called()

    def test_a_refused_write_queues_nothing(self, unused_now):
        """No save, no download"""
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.CONFIRMED
        )

        with self.assertRaises(ConflictException):
            self.sut.save_my_decklist(
                USER, tournament_id=TOURNAMENT_ID, cards=[CARD], tasks=self.tasks
            )

        self.tasks.add_task.assert_not_called()

    def test_the_write_restores_and_answers_localized(self, unused_now):
        """Our addresses in the body are put back before storing, and the answer
        carries ours again"""
        result = self.sut.save_my_decklist(USER, tournament_id=TOURNAMENT_ID, cards=[CARD])

        self.card_images.restore.assert_called_once_with(CardGame.YUGIOH, [CARD])
        self.assertEqual(result.registration_id, -1)
        self.assertEqual(self.repo.save_decklist.call_args.args[0].registration_id, 50)

    def test_a_send_checks_the_restored_list_once_before_the_lock(self, unused_now):
        """The screen sends our addresses back: the list that is checked is the
        restored one, and the same one is found under the lock, so the APIs are
        asked once"""
        restored = CARD.model_copy(update={"image_url": "https://cards.example/api.jpg"})
        self.card_images.restore.side_effect = lambda game, cards: [restored for _ in cards]

        self.sut.submit_my_decklist(
            USER, tournament_id=TOURNAMENT_ID, cards=[CARD], tasks=self.tasks
        )

        self.format_service.verify.assert_called_once()
        self.assertEqual(self.format_service.verify.call_args.args[1], [restored])

    def test_every_read_answers_localized(self, unused_now):
        """The player and the organizer both read the swapped addresses"""
        self.repo.get_by_id.return_value = _registration(status=RegistrationStatus.CONFIRMED)
        self.repo.get_decklist.return_value = Decklist(
            registration_id=50, cards=[CARD], submitted_at=EARLIER
        )

        mine = self.sut.get_my_decklist(USER, tournament_id=TOURNAMENT_ID)
        theirs = self.sut.get_tournament_decklist(
            ORGANIZER, tournament_id=TOURNAMENT_ID, registration_id=50
        )

        self.assertEqual(mine.registration_id, -1)
        self.assertEqual(theirs.registration_id, -1)

    def test_a_failed_download_does_not_break_the_save(self, unused_now):
        """With the real service and a CDN that is down, the save answers and
        the queued download ends quietly"""
        folder = mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        cards_repo = MagicMock()
        cards_repo.get.return_value = Card(
            game=CardGame.YUGIOH,
            api_id="89631139",
            name="Blue-Eyes White Dragon",
            image_url=API_URL,
            type="Normal Monster",
            set_name="LOB",
        )
        image_client = MagicMock()
        image_client.download.side_effect = requests.ConnectionError("down")
        self.format_service = MagicMock()
        self.format_service.verify.side_effect = lambda tournament, cards: cards
        self.sut = RegistrationsService(
            repo=self.repo,
            tournaments_service=self.tournaments_service,
            players_repo=MagicMock(get_by_user_id=MagicMock(return_value=PLAYER)),
            organizers_service=MagicMock(),
            notifications_service=MagicMock(),
            resend_client=MagicMock(),
            decklist_format_service=self.format_service,
            payment_accounts_service=MagicMock(),
            mercado_pago_client=MagicMock(),
            card_images_service=CardImagesService(
                media_dir=folder, cards_repo=cards_repo, image_client=image_client
            ),
        )

        result = self.sut.save_my_decklist(
            USER, tournament_id=TOURNAMENT_ID, cards=[CARD], tasks=self.tasks
        )
        func, *args = self.tasks.add_task.call_args.args
        func(*args)

        self.assertEqual(result.cards, [CARD])
        image_client.download.assert_called_once_with(API_URL, host="images.ygoprodeck.com")
        self.assertFalse((Path(folder) / "cards").exists())
