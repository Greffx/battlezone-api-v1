"""
@module: organizer_company_controller
"""

from http import HTTPStatus
from typing import Optional

from fastapi import APIRouter, Depends, File, Query, Response, UploadFile

from api.mappers import audit_mapper, payment_account_mapper, store_credit_mapper
from api.schemas.audit_response_schemas import AuditEntryResponse
from api.schemas.payment_account_response_schemas import (
    PaymentAccountConnectResponse,
    PaymentAccountResponse,
)
from api.schemas.store_credit_request_schemas import StoreCreditEntryRequest
from api.schemas.store_credit_response_schemas import (
    OrganizerStoreCreditEntryResponse,
    PlayerStoreCreditResponse,
    StoreCreditEntryCreatedResponse,
)
from api.validation.organizer_auth import get_current_organizer
from application.domain.models.organizer import Organizer
from application.services.audits_service import AuditsService
from application.services.companies_service import CompaniesService
from application.services.company_images_service import CompanyImagesService
from application.services.public_image_storage import MAX_BYTES
from application.services.payment_accounts_service import PaymentAccountsService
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


@organizer_company_controller.post(
    "/{company_id}/credits/{player_id}/entries/{entry_id}/undo",
    response_model=StoreCreditEntryCreatedResponse,
)
def post_company_credit_entry_undo(
    company_id: int,
    player_id: int,
    entry_id: int,
    organizer: Organizer = Depends(get_current_organizer),
) -> StoreCreditEntryCreatedResponse:
    """Take the newest store credit movement of a player back

    The movement is not deleted or edited: the opposite one is keyed in, with
    the reason `adjustment`, a note saying which movement it reverses and the
    organizer who undid it as its author. The statement then reads as what
    really happened.

    Only the newest movement of this player at this store can be taken back,
    and only one the counter keyed in: `canUndo` on the statement says which,
    and the three tournament reasons, written when a tournament starts or
    closes, are never among them.

    Args:
        company_id (int): company of the organizer
        player_id (int): player whose balance moves back
        entry_id (int): movement to take back
        organizer (Organizer): logged-in organizer, resolved by the guard
    Returns:
        StoreCreditEntryCreatedResponse: the opposite movement as stored, and
            the balance it leaves behind
    Raises:
        NotFoundException: 404 when there is no such company, player or
            movement, or the movement belongs to another pair
        ForbiddenException: 403 when the company belongs to another organizer
        ConflictException: 409 when the movement is not the newest one of the
            pair, or when a closing tournament wrote it
        StoreCreditException: 400 when taking it back would leave the balance
            negative
    """
    service = StoreCreditsService()

    entry, balance_cents = service.undo_entry(
        organizer,
        company_id=company_id,
        player_id=player_id,
        entry_id=entry_id,
    )

    return store_credit_mapper.to_entry_created_response(entry, balance_cents)


@organizer_company_controller.get(
    "/{company_id}/audit", response_model=list[AuditEntryResponse]
)
def get_company_audit(
    company_id: int,
    organizer: Organizer = Depends(get_current_organizer),
) -> list[AuditEntryResponse]:
    """Read what was done to one store of the logged-in organizer

    Newest first: the registration of the store, every field that was edited
    with what it read before and after, the deactivation, and the undos. Each
    line says whether it can be undone, which is answered here and not on the
    screen.

    Args:
        company_id (int): company of the organizer
        organizer (Organizer): logged-in organizer, resolved by the guard
    Returns:
        list[AuditEntryResponse]: entries of this store, newest first
    Raises:
        NotFoundException: 404 when the company does not belong to the
            organizer
    """
    service = AuditsService()

    return [
        audit_mapper.to_entry_response(entry)
        for entry in service.list_company_entries(organizer, company_id=company_id)
    ]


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
        SubscriptionInactiveException: 403 when the plan cannot be used
        PayloadTooLargeException: 413 `too_large`
        UnsupportedMediaTypeException: 415 `invalid_format`
        UnprocessableException: 422 `unsafe_image` when the picture looks like adult content
        ExternalServiceException: 503 `moderation_unavailable` when the check is down
    """
    service = CompaniesService()
    company = service.require_editable_company(organizer=organizer, company_id=company_id)

    CompanyImagesService().save(
        company_id=company.id,
        # One byte past the limit is enough to know the file is too large without reading the rest.
        content=file.file.read(MAX_BYTES + 1),
        content_type=file.content_type or "",
    )

    return Response(status_code=HTTPStatus.NO_CONTENT)


@organizer_company_controller.get(
    "/{company_id}/mercado-pago",
    status_code=HTTPStatus.OK,
    response_model=PaymentAccountResponse,
)
def get_company_mercado_pago(
    company_id: int,
    organizer: Organizer = Depends(get_current_organizer),
) -> PaymentAccountResponse:
    """Tell whether a store of the logged-in organizer has Mercado Pago connected

    Args:
        company_id (int): company id
        organizer (Organizer): logged-in organizer, resolved by the guard
    Returns:
        PaymentAccountResponse: connected or not, and since when
    Raises:
        NotFoundException: 404 when the company does not belong to the organizer
    """
    service = PaymentAccountsService()

    return payment_account_mapper.to_response(
        service.get_account(organizer, company_id=company_id)
    )


@organizer_company_controller.post(
    "/{company_id}/mercado-pago/connect",
    status_code=HTTPStatus.OK,
    response_model=PaymentAccountConnectResponse,
)
def post_company_mercado_pago_connect(
    company_id: int,
    organizer: Organizer = Depends(get_current_organizer),
) -> PaymentAccountConnectResponse:
    """Start connecting the Mercado Pago account of a store of the logged-in organizer

    The screen sends the browser to the url it gets back; Mercado Pago then
    returns it to GET /mercadopago/oauth/callback.

    Args:
        company_id (int): company id
        organizer (Organizer): logged-in organizer, resolved by the guard
    Returns:
        PaymentAccountConnectResponse: the Mercado Pago authorization page
    Raises:
        NotFoundException: 404 when the company does not belong to the organizer
    """
    service = PaymentAccountsService()

    return payment_account_mapper.to_connect_response(
        service.authorization_url(organizer, company_id=company_id)
    )
