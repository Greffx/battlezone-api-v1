"""
@module: organizer_company_controller
"""

from http import HTTPStatus
from typing import Optional

from fastapi import APIRouter, Depends, File, Query, Response, UploadFile

from api.mappers import store_credit_mapper
from api.schemas.store_credit_request_schemas import StoreCreditEntryRequest
from api.schemas.store_credit_response_schemas import (
    OrganizerStoreCreditEntryResponse,
    PlayerStoreCreditResponse,
    StoreCreditEntryCreatedResponse,
)
from api.validation.organizer_auth import get_current_organizer
from application.domain.models.organizer import Organizer
from application.services.companies_service import CompaniesService
from application.services.company_images_service import CompanyImagesService
from application.services.store_credits_service import StoreCreditsService

organizer_company_controller = APIRouter(
    prefix="/organizers/me/companies",
    tags=["organizer companies"],
    dependencies=[Depends(get_current_organizer)],
)


@organizer_company_controller.get(
    "/{company_id}/credits", response_model=list[PlayerStoreCreditResponse]
)
def get_company_credits(
    company_id: int,
    search: Optional[str] = Query(default=None),
    organizer: Organizer = Depends(get_current_organizer),
) -> list[PlayerStoreCreditResponse]:
    """List who holds store credit at a company of the logged-in organizer

    This is the box at the counter: the organizer types a piece of the name of
    whoever is standing in front of them, case does not matter, and gets the
    balances back. Without a search it lists every customer the store has ever
    credited.

    A balance of zero is listed, unlike in the wallet of the player: "there is
    nothing left" is the answer the counter needs, and hiding the row would
    make it look like the name was typed wrong.

    Args:
        company_id (int): company of the organizer
        search (Optional[str]): piece of a player name
        organizer (Organizer): logged-in organizer, resolved by the guard
    Returns:
        list[PlayerStoreCreditResponse]: balances, by player name
    Raises:
        NotFoundException: 404 when there is no such company
        ForbiddenException: 403 when the company belongs to another organizer
    """
    service = StoreCreditsService()

    balances = service.list_company_balances(
        organizer, company_id=company_id, search=search
    )

    return [
        store_credit_mapper.to_player_credit_response(balance) for balance in balances
    ]


@organizer_company_controller.get(
    "/{company_id}/credits/{player_id}/entries",
    response_model=list[OrganizerStoreCreditEntryResponse],
)
def get_company_credit_entries(
    company_id: int,
    player_id: int,
    organizer: Organizer = Depends(get_current_organizer),
) -> list[OrganizerStoreCreditEntryResponse]:
    """Read the statement of one player at a company of the logged-in organizer

    The same movements the player sees, newest first, plus the name of
    whoever keyed each one in. Null for the ones nobody keyed in: those were
    written by the transaction that closed a tournament.

    Args:
        company_id (int): company of the organizer
        player_id (int): player whose statement to read
        organizer (Organizer): logged-in organizer, resolved by the guard
    Returns:
        list[OrganizerStoreCreditEntryResponse]: movements, newest first
    Raises:
        NotFoundException: 404 when there is no such company or player
        ForbiddenException: 403 when the company belongs to another organizer
    """
    service = StoreCreditsService()

    entries = service.list_company_entries(
        organizer, company_id=company_id, player_id=player_id
    )

    return [store_credit_mapper.to_organizer_entry_response(entry) for entry in entries]


@organizer_company_controller.post(
    "/{company_id}/credits/{player_id}/entries",
    status_code=HTTPStatus.CREATED,
    response_model=StoreCreditEntryCreatedResponse,
)
def post_company_credit_entry(
    company_id: int,
    player_id: int,
    request: StoreCreditEntryRequest,
    organizer: Organizer = Depends(get_current_organizer),
) -> StoreCreditEntryCreatedResponse:
    """Record a store credit movement at the counter of the logged-in organizer

    The only way credit is ever spent: `amountCents` is signed, so a
    redemption is negative and a grant is positive, and the balance it leaves
    behind comes back with it so the screen is redrawn from one instant.

    `reason` may only be `manual`, `redemption` or `adjustment`. The two
    tournament reasons are written by the transaction that closes a
    tournament, and accepting one here would let the same tournament credit a
    player twice.

    Args:
        company_id (int): company of the organizer
        player_id (int): player whose balance moves
        request (StoreCreditEntryRequest): amount, reason and note
        organizer (Organizer): logged-in organizer, resolved by the guard
    Returns:
        StoreCreditEntryCreatedResponse: movement as stored and the new balance
    Raises:
        NotFoundException: 404 when there is no such company or player
        ForbiddenException: 403 when the company belongs to another organizer
        StoreCreditException: 400 when the reason is one only the system
            writes, the amount is zero, the note is missing for a reason that
            requires one, or the movement would take the balance below zero
    """
    service = StoreCreditsService()

    entry, balance_cents = service.add_entry(
        organizer,
        company_id=company_id,
        player_id=player_id,
        amount_cents=request.amount_cents,
        reason=request.reason,
        note=request.note,
    )

    return store_credit_mapper.to_entry_created_response(entry, balance_cents)


@organizer_company_controller.put(
    "/{company_id}/image", status_code=HTTPStatus.NO_CONTENT
)
def put_company_image(
    company_id: int,
    file: UploadFile = File(...),
    organizer: Organizer = Depends(get_current_organizer),
) -> Response:
    """Replace the picture of a company of the logged-in organizer

    The file goes to disk named after the company, in a folder of its own next
    to the tournament art, so nothing about it is stored in the database.

    Args:
        company_id (int): company id
        file (UploadFile): jpeg, png or webp, up to 2 MB
        organizer (Organizer): logged-in organizer, resolved by the guard
    Returns:
        Response: empty 204 response
    Raises:
        NotFoundException: 404 when the company does not belong to the organizer
        CompanyException: 400 when the file is not an accepted image
    """
    service = CompaniesService()
    company = service.require_own_company(organizer=organizer, company_id=company_id)

    CompanyImagesService().save(
        company_id=company.id,
        content=file.file.read(),
        content_type=file.content_type or "",
    )

    return Response(status_code=HTTPStatus.NO_CONTENT)
