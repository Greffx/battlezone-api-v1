"""
@module: card clients

The client of the card API of each game, the one table of them.
"""

from application.domain.enums.card_game import CardGame
from infrastructure.clients.digimon_client import DigimonClient
from infrastructure.clients.lorcast_client import LorcastClient
from infrastructure.clients.optcg_client import OptcgClient
from infrastructure.clients.riftcodex_client import RiftcodexClient
from infrastructure.clients.scryfall_client import ScryfallClient
from infrastructure.clients.tcgdex_client import TcgdexClient
from infrastructure.clients.ygoprodeck_client import YgoprodeckClient


def default_clients() -> dict:
    """A client for each of the seven games.

    Returns:
        dict: client by game
    """
    return {
        CardGame.POKEMON: TcgdexClient(),
        CardGame.MAGIC: ScryfallClient(),
        CardGame.YUGIOH: YgoprodeckClient(),
        CardGame.LORCANA: LorcastClient(),
        CardGame.ONE_PIECE: OptcgClient(),
        CardGame.RIFTBOUND: RiftcodexClient(),
        CardGame.DIGIMON: DigimonClient(),
    }
