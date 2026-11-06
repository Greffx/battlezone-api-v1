"""
@module: test_card_images_service
"""

import hashlib
import shutil
from pathlib import Path
from tempfile import mkdtemp
from unittest import TestCase
from unittest.mock import MagicMock, patch

import requests

from application.domain.enums.card_game import CardGame
from application.domain.enums.decklist_section import DecklistSection
from application.domain.models.card import Card
from application.domain.models.decklist import Decklist, DecklistCard
from application.services.card_images_service import (
    ALLOWED_HOSTS,
    CardImagesService,
    detect_extension,
    file_stem,
    local_url,
)
from infrastructure.clients.card_image_client import CardImageClient, CardImageRefused
from utils.exceptions.common_exceptions import NotFoundException, RepositoryException

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 64
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
WEBP = b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"0" * 64
# The first bytes of the Lorcast small picture fetched on 23/10/2026.
AVIF = b"\x00\x00\x00\x1cftypavif\x00\x00\x00\x00" + b"0" * 64
AVIF_SEQUENCE = b"\x00\x00\x00\x20ftypavis\x00\x00\x00\x00" + b"0" * 64
API_URL = "https://images.ygoprodeck.com/images/cards_small/46986414.jpg"


def _card(api_id: str = "46986414", image_url: str = API_URL) -> Card:
    """A Yu-Gi-Oh! card as the card table holds it."""
    return Card(
        game=CardGame.YUGIOH,
        api_id=api_id,
        name="Dark Magician",
        image_url=image_url,
        type="Normal Monster",
        set_name="LOB",
    )


def _deck_card(api_id: str = "46986414", image_url: str = API_URL) -> DecklistCard:
    """A card of a decklist, as the screen sent it."""
    return DecklistCard(
        api_id=api_id,
        name="Dark Magician",
        image_url=image_url,
        section=DecklistSection.MAIN,
        qty=3,
    )


class TestHelpers(TestCase):
    """detect_extension, file_stem and local_url"""

    def test_detect_extension(self):
        """JPEG, PNG and WebP by their first bytes; anything else is None"""
        self.assertEqual(detect_extension(JPEG), "jpg")
        self.assertEqual(detect_extension(PNG), "png")
        self.assertEqual(detect_extension(WEBP), "webp")
        self.assertEqual(detect_extension(AVIF), "avif")
        self.assertEqual(detect_extension(AVIF_SEQUENCE), "avif")
        self.assertIsNone(detect_extension(b"GIF89a"))
        self.assertIsNone(detect_extension(b"<svg onload=alert(1)>"))
        self.assertIsNone(detect_extension(b"RIFF\x00\x00\x00\x00WAVE"))
        self.assertIsNone(detect_extension(b""))

    def test_detect_extension_of_other_iso_media(self):
        """An ftyp box of another brand (HEIC, MP4) is not AVIF, and neither is
        the brand outside the box"""
        self.assertIsNone(detect_extension(b"\x00\x00\x00\x18ftypheic" + b"0" * 16))
        self.assertIsNone(detect_extension(b"\x00\x00\x00\x18ftypmp42" + b"0" * 16))
        self.assertIsNone(detect_extension(b"\x00\x00\x00\x18moovavif" + b"0" * 16))
        self.assertIsNone(detect_extension(b"ftypavif" + b"0" * 16))

    def test_file_stem_keeps_a_safe_id(self):
        """Letters, digits, _ and - are used as they are"""
        for api_id in ("46986414", "OP01-024_p1", "crd_a6f3", "swsh3-136"):
            with self.subTest(api_id=api_id):
                self.assertEqual(file_stem(api_id), api_id)

    def test_file_stem_hashes_anything_else(self):
        """A path, a dot, a space or an accent becomes the hash of the id"""
        for api_id in ("../../etc/passwd", "a/b", "..", "C:\\x", "a.jpg", "a b", "pé", ""):
            with self.subTest(api_id=api_id):
                self.assertEqual(
                    file_stem(api_id), hashlib.sha256(api_id.encode("utf-8")).hexdigest()
                )

    def test_local_url(self):
        """The route of the picture, with the id escaped"""
        self.assertEqual(local_url(CardGame.YUGIOH, "46986414"), "/cards/yugioh/46986414/image")
        self.assertEqual(local_url(CardGame.MAGIC, "a/b c"), "/cards/magic/a%2Fb%20c/image")


class TestCardImagesService(TestCase):
    """Test CardImagesService class"""

    def setUp(self):
        self._folder = mkdtemp()
        self.addCleanup(shutil.rmtree, self._folder)
        self.cards = Path(self._folder) / "cards"
        self.cards_repo = MagicMock()
        self.cards_repo.get.return_value = _card()
        self.image_client = MagicMock()
        self.image_client.download.return_value = JPEG
        self.sut = CardImagesService(
            media_dir=self._folder,
            cards_repo=self.cards_repo,
            image_client=self.image_client,
        )

    def _store(self, api_id: str = "46986414", extension: str = "jpg") -> Path:
        """Put a picture on disk as if it had been downloaded."""
        path = self.cards / "yugioh" / f"{file_stem(api_id)}.{extension}"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(JPEG)
        return path

    def test_download_uses_the_address_of_the_card_table(self):
        """The address comes from the card the API brought, from the host of
        the game, and the file is named after the id with the detected type"""
        self.sut.download_missing(CardGame.YUGIOH, ["46986414"])

        self.cards_repo.get.assert_called_once_with(CardGame.YUGIOH, "46986414")
        self.image_client.download.assert_called_once_with(
            API_URL, host="images.ygoprodeck.com"
        )
        self.assertEqual((self.cards / "yugioh" / "46986414.jpg").read_bytes(), JPEG)

    def test_a_card_that_fails_to_read_does_not_stop_the_next_ones(self):
        """A read error is logged and the loop goes on to the following card"""
        self.cards_repo.get.side_effect = [RepositoryException("boom"), _card("2")]

        with self.assertLogs("application.services.card_images_service", "WARNING"):
            self.sut.download_missing(CardGame.YUGIOH, ["1", "2"])

        self.assertEqual(self.cards_repo.get.call_count, 2)
        self.image_client.download.assert_called_once()

    def test_the_read_ends_before_the_download_starts(self):
        """The transaction of the read is over when the slow download begins, failing or not"""
        order = []
        self.cards_repo.get.side_effect = lambda *_: order.append("get") or _card()
        self.cards_repo.release.side_effect = lambda: order.append("release")
        self.image_client.download.side_effect = lambda *_, **__: order.append("download") or JPEG

        self.sut.download_missing(CardGame.YUGIOH, ["46986414"])

        self.assertEqual(order, ["get", "release", "download"])

        order.clear()
        self.cards_repo.get.side_effect = RepositoryException("boom")
        self.sut.download_missing(CardGame.YUGIOH, ["7"])

        self.cards_repo.release.assert_called()

    def test_download_names_the_file_by_the_bytes(self):
        """A PNG labelled as a .jpg is stored as .png"""
        self.image_client.download.return_value = PNG

        self.sut.download_missing(CardGame.YUGIOH, ["46986414"])

        self.assertTrue((self.cards / "yugioh" / "46986414.png").is_file())
        self.assertFalse((self.cards / "yugioh" / "46986414.jpg").exists())

    def test_download_of_a_card_never_fetched(self):
        """A card missing from the card table is never downloaded: there is no
        address the server trusts for it"""
        self.cards_repo.get.return_value = None

        self.sut.download_missing(CardGame.YUGIOH, ["46986414"])

        self.image_client.download.assert_not_called()
        self.assertFalse(self.cards.exists())

    @patch("infrastructure.clients.card_image_client.requests.get")
    def test_download_of_a_card_with_no_picture_asks_nothing(self, mock_get):
        """The catalog keeps cards with an empty address: nothing is requested (with the
        real client), nothing is stored, and nothing is logged as a failure"""
        self.cards_repo.get.return_value = _card("1", image_url="")
        sut = CardImagesService(media_dir=self._folder, cards_repo=self.cards_repo)

        with self.assertLogs("application.services.card_images_service", "INFO") as logs:
            sut.download_missing(CardGame.YUGIOH, ["1"])

        mock_get.assert_not_called()
        self.assertFalse((self.cards / "yugioh" / "1.jpg").exists())
        self.assertTrue(any("has no picture" in line for line in logs.output))
        self.assertFalse(any("WARNING" in line for line in logs.output))

    @patch("infrastructure.clients.card_image_client.requests.get")
    def test_download_refuses_a_host_the_game_does_not_use(self, mock_get):
        """A card table address on another host is never fetched, with the real client"""
        self.cards_repo.get.return_value = _card(image_url="https://evil.example/a.jpg")
        sut = CardImagesService(
            media_dir=self._folder,
            cards_repo=self.cards_repo,
            image_client=CardImageClient(),
        )

        sut.download_missing(CardGame.YUGIOH, ["46986414"])

        mock_get.assert_not_called()
        self.assertFalse(self.cards.exists())

    def test_every_game_has_its_host(self):
        """The hosts of item 29, one per game"""
        self.assertEqual(
            ALLOWED_HOSTS,
            {
                CardGame.MAGIC: "cards.scryfall.io",
                CardGame.YUGIOH: "images.ygoprodeck.com",
                CardGame.POKEMON: "assets.tcgdex.net",
                CardGame.LORCANA: "cards.lorcast.io",
                CardGame.ONE_PIECE: "optcgapi.com",
                CardGame.RIFTBOUND: "cmsassets.rgpub.io",
                CardGame.DIGIMON: "images.digimoncard.io",
            },
        )

    def test_download_stores_an_avif(self):
        """The Lorcana picture, AVIF, is stored as .avif"""
        self.image_client.download.return_value = AVIF

        self.sut.download_missing(CardGame.YUGIOH, ["46986414"])

        self.assertEqual((self.cards / "yugioh" / "46986414.avif").read_bytes(), AVIF)
        self.assertEqual(self.sut.find(CardGame.YUGIOH, "46986414").suffix, ".avif")

    def test_download_discards_what_is_not_an_image(self):
        """A body that is not JPEG, PNG or WebP is not stored"""
        self.image_client.download.return_value = b"<html>not an image</html>"

        self.sut.download_missing(CardGame.YUGIOH, ["46986414"])

        self.assertIsNone(self.sut.stored(CardGame.YUGIOH, "46986414"))

    def test_download_skips_a_card_already_stored(self):
        """A card with a file is neither read nor downloaded again"""
        self._store()

        self.sut.download_missing(CardGame.YUGIOH, ["46986414", "46986414"])

        self.cards_repo.get.assert_not_called()
        self.image_client.download.assert_not_called()

    def test_download_never_raises_and_goes_on(self):
        """A failure, a refusal or a database error on one card does not stop
        the next one, and nothing reaches the caller"""
        self.image_client.download.side_effect = [
            requests.ConnectionError("down"),
            CardImageRefused("too big"),
            JPEG,
        ]

        self.sut.download_missing(CardGame.YUGIOH, ["1", "2", "3"])

        self.assertIsNone(self.sut.stored(CardGame.YUGIOH, "1"))
        self.assertIsNone(self.sut.stored(CardGame.YUGIOH, "2"))
        self.assertIsNotNone(self.sut.stored(CardGame.YUGIOH, "3"))

        self.cards_repo.get.side_effect = Exception("database down")
        self.sut.download_missing(CardGame.YUGIOH, ["4"])

    def test_download_keeps_a_traversal_id_inside_the_folder(self):
        """An id with ../ lands, hashed, in the folder of its game"""
        api_id = "../../../outside"

        self.sut.download_missing(CardGame.YUGIOH, [api_id])

        stored = self.sut.stored(CardGame.YUGIOH, api_id)
        self.assertEqual(stored.parent, self.cards / "yugioh")
        self.assertEqual(stored.name, f"{hashlib.sha256(api_id.encode()).hexdigest()}.jpg")
        self.assertEqual(
            [path for path in Path(self._folder).rglob("*") if path.is_file()], [stored]
        )

    def test_find(self):
        """The stored file, in whichever format it came"""
        path = self._store(extension="webp")

        self.assertEqual(self.sut.find(CardGame.YUGIOH, "46986414"), path)

    def test_find_without_a_file(self):
        """No picture answers 404; the same id in another game is another file"""
        self._store()

        with self.assertRaises(NotFoundException):
            self.sut.find(CardGame.MAGIC, "46986414")

    def test_localize_swaps_only_what_is_stored(self):
        """Our address where the file exists, the address of the API elsewhere"""
        self._store("1")
        decklist = Decklist(registration_id=50, cards=[_deck_card("1"), _deck_card("2")])

        result = self.sut.localize(CardGame.YUGIOH, decklist)

        self.assertEqual(
            [card.image_url for card in result.cards], ["/cards/yugioh/1/image", API_URL]
        )
        self.assertEqual(decklist.cards[0].image_url, API_URL)

    def test_a_card_saved_with_no_picture_takes_the_one_the_catalog_has_now(self):
        """Only in the answer: the list stored keeps its empty address. The card the catalog
        has no picture of either, or has not at all, stays empty; the others are not asked"""
        self.cards_repo.get_many.return_value = {
            "1": _card("1", image_url="https://images.ygoprodeck.com/new/1.jpg"),
            "2": _card("2", image_url=""),
        }
        decklist = Decklist(
            registration_id=50,
            cards=[_deck_card("1", ""), _deck_card("2", ""), _deck_card("3", ""), _deck_card("4")],
        )

        result = self.sut.localize(CardGame.YUGIOH, decklist)

        self.assertEqual(
            [card.image_url for card in result.cards],
            ["https://images.ygoprodeck.com/new/1.jpg", "", "", API_URL],
        )
        self.cards_repo.get_many.assert_called_once_with(CardGame.YUGIOH, ["1", "2", "3"])
        self.assertEqual([card.image_url for card in decklist.cards], ["", "", "", API_URL])

    def test_a_card_that_has_a_picture_keeps_it_even_when_the_same_card_is_blank_elsewhere(self):
        """The same card in the main deck (with its picture) and in the side (blank): only the
        blank one takes the catalog's"""
        self.cards_repo.get_many.return_value = {
            "1": _card("1", image_url="https://images.ygoprodeck.com/new/1.jpg")
        }

        result = self.sut.localize_cards(
            CardGame.YUGIOH, [_deck_card("1"), _deck_card("1", "")]
        )

        self.assertEqual(
            [card.image_url for card in result],
            [API_URL, "https://images.ygoprodeck.com/new/1.jpg"],
        )

    def test_a_list_with_every_picture_asks_the_database_nothing(self):
        """No query, no connection opened for a read that has nothing to fill"""
        self.sut.localize(CardGame.YUGIOH, Decklist(registration_id=50, cards=[_deck_card("1")]))

        self.cards_repo.get_many.assert_not_called()

    def test_the_picture_of_the_catalog_gives_way_to_the_stored_file(self):
        """Our address wins where the file exists, as for any card"""
        self._store("1")
        self.cards_repo.get_many.return_value = {"1": _card("1")}

        result = self.sut.localize_cards(CardGame.YUGIOH, [_deck_card("1", "")])

        self.assertEqual([card.image_url for card in result], ["/cards/yugioh/1/image"])

    def test_restore_puts_the_address_of_the_api_back(self):
        """Our address sent back by the screen is stored as the API one"""
        cards = [_deck_card("46986414", "/cards/yugioh/46986414/image"), _deck_card("2")]

        result = self.sut.restore(CardGame.YUGIOH, cards)

        self.assertEqual([card.image_url for card in result], [API_URL, API_URL])
        self.cards_repo.get.assert_called_once_with(CardGame.YUGIOH, "46986414")

    def test_restore_without_our_address_reads_nothing(self):
        """A list with only API addresses never opens the card table"""
        cards = [_deck_card("1")]

        self.assertEqual(self.sut.restore(CardGame.YUGIOH, cards), cards)
        self.cards_repo.get.assert_not_called()
