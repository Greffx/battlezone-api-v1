"""
@module: saved decklist mapper

Translates the saved decklists between the request and response DTOs and the domain models.
"""

from typing import Optional

from api.mappers.decklist_mapper import to_card_response
from api.schemas.saved_decklist_request_schemas import SavedDecklistUpdateRequest
from api.schemas.saved_decklist_response_schemas import (
    SavedDecklistResponse,
    SavedDecklistSummaryResponse,
)
from application.domain.models.decklist import DecklistCard
from application.domain.models.saved_decklist import SavedDecklist, SavedDecklistSummary


def to_cards(request: SavedDecklistUpdateRequest) -> Optional[list[DecklistCard]]:
    """Map the cards of a save to the domain.

    Args:
        request (SavedDecklistUpdateRequest): body of the save
    Returns:
        Optional[list[DecklistCard]]: cards of the list, None when the save
            carries no cards
    """
    if request.cards is None:
        return None

    return [DecklistCard(**card.model_dump()) for card in request.cards]


def to_response(decklist: SavedDecklist) -> SavedDecklistResponse:
    """Map a decklist to the player DTO.

    Args:
        decklist (SavedDecklist): decklist of the player
    Returns:
        SavedDecklistResponse: decklist with its cards
    """
    return SavedDecklistResponse(
        id=decklist.id,
        name=decklist.name,
        game=decklist.game.value,
        cards=[to_card_response(card) for card in decklist.cards],
        updated_at=decklist.updated_at,
    )


def to_summary_response(summary: SavedDecklistSummary) -> SavedDecklistSummaryResponse:
    """Map the summary of a decklist to the DTO of the list.

    Args:
        summary (SavedDecklistSummary): summary of a decklist
    Returns:
        SavedDecklistSummaryResponse: one item of the list
    """
    return SavedDecklistSummaryResponse(
        id=summary.id,
        name=summary.name,
        game=summary.game.value,
        main_count=summary.main_count,
        extra_count=summary.extra_count,
        side_count=summary.side_count,
        cover=summary.cover,
        updated_at=summary.updated_at,
    )
