"""
@module: card mapper

Translates the domain card and the import of a list to the response DTOs.
"""

from api.mappers.decklist_mapper import to_card_response
from api.schemas.card_response_schemas import (
    CardImportNotFoundResponse,
    CardImportResponse,
    CardResponse,
)
from application.domain.models.card import Card
from application.domain.models.decklist_import import DecklistImport


def to_response(card: Card) -> CardResponse:
    """Map a domain card to the DTO of the search.

    Args:
        card (Card): card found
    Returns:
        CardResponse: card as the deck builder shows it
    """
    return CardResponse(
        api_id=card.api_id,
        name=card.name,
        image_url=card.image_url,
        type=card.type,
        set_name=card.set_name,
        oracle_name=card.oracle_name,
    )


def to_import_response(result: DecklistImport) -> CardImportResponse:
    """Map what an import found to its DTO.

    Args:
        result (DecklistImport): cards found and lines not found
    Returns:
        CardImportResponse: the cards as a decklist takes them, and each line
            not found with its number and name
    """
    return CardImportResponse(
        cards=[to_card_response(card) for card in result.cards],
        not_found=[
            CardImportNotFoundResponse(line=line.line, name=line.name) for line in result.not_found
        ],
    )
