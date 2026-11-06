"""
@module: card images service class
"""

import hashlib
import logging
import re
from pathlib import Path
from typing import Optional, TypeVar
from urllib.parse import quote

from application.domain.enums.card_game import CardGame
from application.domain.models.decklist import DecklistCard, StampedCards
from infrastructure.clients.card_image_client import CardImageClient
from infrastructure.repositories.cards_repository import CardsRepository
from utils.config import ApiConfig
from utils.exceptions.common_exceptions import NotFoundException

logger = logging.getLogger(__name__)

# The decklist of a registration or a saved one: localize answers the same kind.
Listed = TypeVar("Listed", bound=StampedCards)

# The one CDN each game's API points its pictures at. Nothing else is ever
# downloaded: not the address a browser sent, not a redirect elsewhere.
ALLOWED_HOSTS = {
    CardGame.MAGIC: "cards.scryfall.io",
    CardGame.YUGIOH: "images.ygoprodeck.com",
    CardGame.POKEMON: "assets.tcgdex.net",
    CardGame.LORCANA: "cards.lorcast.io",
    CardGame.ONE_PIECE: "optcgapi.com",
    CardGame.RIFTBOUND: "cmsassets.rgpub.io",
    CardGame.DIGIMON: "images.digimoncard.io",
}

# The extension comes from the first bytes, never from the address or a
# header: optcgapi serves PNG files labelled image/jpeg, and Lorcast serves
# only AVIF. Each extension is served with its own type.
# shortcut: the small version each API serves is kept as it is; making them all
# 300 px WebP needs Pillow, worth it if the disk gets tight.
MEDIA_TYPES = {
    "jpg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "avif": "image/avif",
}
EXTENSIONS = tuple(MEDIA_TYPES)
# AVIF is an ISO media file: a box of type `ftyp` whose major brand says AVIF,
# a still image (`avif`) or a sequence (`avis`).
_AVIF_BRANDS = (b"avif", b"avis")

_SAFE_NAME = re.compile(r"[A-Za-z0-9_-]+")


def detect_extension(content: bytes) -> Optional[str]:
    """The image type by its magic bytes.

    Args:
        content (bytes): file content
    Returns:
        Optional[str]: jpg, png, webp or avif; None for anything else
    """
    if content.startswith(b"\xff\xd8\xff"):
        return "jpg"

    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"

    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "webp"

    if content[4:8] == b"ftyp" and content[8:12] in _AVIF_BRANDS:
        return "avif"

    return None


def file_stem(api_id: str) -> str:
    """The file name of a card, from its id and never from an address.

    An id made only of letters, digits, `_` and `-` is used as it is;
    anything else becomes its hash, so `../` or a drive letter can never
    reach the path.

    Args:
        api_id (str): id of the card on the API of its game
    Returns:
        str: name of the file, without the extension
    """
    if _SAFE_NAME.fullmatch(api_id):
        return api_id

    return hashlib.sha256(api_id.encode("utf-8")).hexdigest()


def local_url(game: CardGame, api_id: str) -> str:
    """Our own address of the picture of a card, the route that serves it.

    Args:
        game (CardGame): game of the card
        api_id (str): id of the card on the API of its game
    Returns:
        str: path of GET /cards/{game}/{api_id}/image
    """
    return f"/cards/{game.value}/{quote(api_id, safe="")}/image"


class CardImagesService:
    """Card images service class

    The pictures of the cards that went into a deck live on disk, next to the
    tournament art and in the same mould: no column, the file existing is the
    state. They are downloaded after a list is saved, never by the search.

    TODO: trocar o disco local por S3, junto com o TournamentImagesService.
    Trocar de instância perde as imagens; o back baixa de novo quando a carta
    volta a um deck.
    """

    def __init__(
        self,
        media_dir: Optional[str] = None,
        cards_repo: Optional[CardsRepository] = None,
        image_client: Optional[CardImageClient] = None,
    ):
        self._folder = Path(media_dir or ApiConfig.media_dir()) / "cards"
        # Opened only when a card has to be read: most saves never need it,
        # and every repository holds a connection.
        self._cards_repo = cards_repo
        self._image_client = image_client or CardImageClient()

    def stored(self, game: CardGame, api_id: str) -> Optional[Path]:
        """The file of a card, if it was downloaded

        Args:
            game (CardGame): game of the card
            api_id (str): id of the card on the API of its game
        Returns:
            Optional[Path]: the file, None when there is none
        """
        stem = file_stem(api_id)

        for extension in EXTENSIONS:
            candidate = self._folder / game.value / f"{stem}.{extension}"

            if candidate.is_file():
                return candidate

        return None

    def find(self, game: CardGame, api_id: str) -> Path:
        """Locate the picture of a card on disk

        Args:
            game (CardGame): game of the card
            api_id (str): id of the card on the API of its game
        Returns:
            Path: file holding the picture
        Raises:
            NotFoundException: the card has no stored picture
        """
        path = self.stored(game, api_id)

        if not path:
            raise NotFoundException("Card image not found.")

        return path

    def localize(self, game: CardGame, decklist: Listed) -> Listed:
        """The list as answered: our address for every card whose picture is
        stored, the address of the API for the others

        Args:
            game (CardGame): game of the list
            decklist (Listed): list as stored, of a registration or saved
        Returns:
            Listed: copy of the list with the addresses swapped
        """
        return decklist.model_copy(update={"cards": self.localize_cards(game, decklist.cards)})

    def localize_cards(self, game: CardGame, cards: list[DecklistCard]) -> list[DecklistCard]:
        """The cards as answered, see localize

        Args:
            game (CardGame): game of the cards
            cards (list[DecklistCard]): cards as stored
        Returns:
            list[DecklistCard]: copies with our address where the picture is stored
        """
        return [
            card.model_copy(update={"image_url": local_url(game, card.api_id)})
            if self.stored(game, card.api_id)
            else card
            for card in self._with_current_pictures(game, cards)
        ]

    def _with_current_pictures(
        self, game: CardGame, cards: list[DecklistCard]
    ) -> list[DecklistCard]:
        """The cards of a list read, a card saved with no picture taking the one the catalog
        has now, if it has one

        Only the answer: the list stored keeps its empty address. Nothing is asked of the
        database when every card has a picture.

        Args:
            game (CardGame): game of the cards
            cards (list[DecklistCard]): cards as stored
        Returns:
            list[DecklistCard]: copies with the address of the catalog where it was empty
        """
        blank = [card.api_id for card in cards if not card.image_url]

        if not blank:
            return cards

        current = self._repo().get_many(game, blank)

        return [
            card.model_copy(update={"image_url": current[card.api_id].image_url})
            if not card.image_url and card.api_id in current and current[card.api_id].image_url
            else card
            for card in cards
        ]

    def restore(self, game: CardGame, cards: list[DecklistCard]) -> list[DecklistCard]:
        """Put back the address of the API where the screen sent ours

        The screen sends back the list it read, with our addresses in it. The
        list keeps the address of the API, so it still shows where there is
        no stored file — a new instance, for one.

        Args:
            game (CardGame): game of the tournament
            cards (list[DecklistCard]): list as the screen sent it
        Returns:
            list[DecklistCard]: list with the addresses of the API
        """
        restored = []

        for card in cards:
            if card.image_url == local_url(game, card.api_id):
                stored = self._repo().get(game, card.api_id)

                if stored:
                    card = card.model_copy(update={"image_url": stored.image_url})

            restored.append(card)

        return restored

    def download_missing(self, game: CardGame, api_ids: list[str]) -> None:
        """Download the pictures of the cards that have none yet

        Runs after the response. It never raises: a picture that fails stays
        on the address of the API, and the list was already saved.

        Args:
            game (CardGame): game of the tournament
            api_ids (list[str]): cards of the list just saved
        """
        for api_id in dict.fromkeys(api_ids):
            if self.stored(game, api_id):
                continue

            try:
                self._download(game, api_id)
            # Deliberately broad: this runs after the response, where an error
            # has nobody to reach, and one card must not stop the others.
            except Exception as exc:  # pylint: disable=broad-exception-caught
                logger.warning("Card image of %s %s not stored: %s", game, api_id, exc)

    def _download(self, game: CardGame, api_id: str) -> None:
        """Download and store the picture of one card

        Only a card the API brought into the `card` table, by the address the
        API answered, from the host of its game.

        Args:
            game (CardGame): game of the card
            api_id (str): id of the card on the API of its game
        """
        try:
            card = self._repo().get(game, api_id)
        finally:
            # The read ends here: the download below is slow and must not hold ACCESS SHARE on
            # `card` (nor an idle transaction) while it waits for the network.
            self._repo().release()

        if not card:
            logger.info("Card %s %s was never fetched; no image to download.", game, api_id)
            return

        if not card.image_url:
            logger.info("Card %s %s has no picture; nothing to download.", game, api_id)
            return

        content = self._image_client.download(card.image_url, host=ALLOWED_HOSTS[game])
        extension = detect_extension(content)

        if not extension:
            logger.info("Card image of %s %s is not JPEG, PNG, WebP or AVIF.", game, api_id)
            return

        folder = self._folder / game.value
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{file_stem(api_id)}.{extension}").write_bytes(content)

        logger.info("Card image stored for %s %s.", game, api_id)

    def _repo(self) -> CardsRepository:
        """The cards repository, opened on first use."""
        if self._cards_repo is None:
            self._cards_repo = CardsRepository()

        return self._cards_repo
