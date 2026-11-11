"""
@module: test_organizer_company_controller
"""

from datetime import datetime
from unittest.mock import patch

from api.validation.organizer_auth import get_current_organizer
from application.domain.enums.audit_action import AuditAction
from application.domain.enums.audit_entity import AuditEntity
from application.domain.enums.store_credit_reason import StoreCreditReason
from application.domain.models.address import Address
from application.domain.models.audit import AuditEntry
from application.domain.models.company import Company
from application.domain.models.organizer import Organizer
from application.domain.models.store_credit import PlayerStoreCredit, StoreCreditEntry
from main import app
from utils.exceptions.common_exceptions import (
    ConflictException,
    ExternalServiceException,
    ForbiddenException,
    NotFoundException,
    PayloadTooLargeException,
    StoreCreditException,
    SubscriptionInactiveException,
    UnprocessableException,
    UnsupportedMediaTypeException,
)

from tests.helpers import service_mock
from tests.unit.unit_support import ApiTestCase

ORGANIZER = Organizer(id=7, user_id=1, name="Matheus", email="matheus@example.com")
WHEN = datetime(2026, 3, 1, 19, 30)

CREDITS_URL = "/organizers/me/companies/10/credits"
ENTRIES_URL = "/organizers/me/companies/10/credits/40/entries"
UNDO_ENTRY_URL = ENTRIES_URL + "/500/undo"
AUDIT_URL = "/organizers/me/companies/10/audit"


def _company() -> Company:
    """Build the store of the logged-in organizer."""
    return Company(
        id=10,
        organizer_id=7,
        name="Loja Ferro",
        cnpj="12345678000199",
        address=Address(
            street="Av Ipiranga 100",
            city="Porto Alegre",
            state="RS",
            zip_code="90160091",
        ),
    )


def _entry(**overrides) -> StoreCreditEntry:
    """Build a movement as the service answers it."""
    data = {
        "id": 500,
        "company_id": 10,
        "player_id": 40,
        "amount_cents": -2500,
        "reason": StoreCreditReason.REDEMPTION,
        "note": "Booster de Magic",
        "created_by": 1,
        "created_at": WHEN,
        "created_by_name": "Matheus",
    }
    data.update(overrides)
    return StoreCreditEntry(**data)


class TestOrganizerCompanyCreditsController(ApiTestCase):
    """The counter endpoints: looking credit up and moving it"""

    overrides = {get_current_organizer: lambda: ORGANIZER}

    def test_the_credits_listing_requires_a_token(self):
        """Without the guard the endpoint answers 401"""
        app.dependency_overrides.clear()

        self.assertEqual(self.client.get(CREDITS_URL).status_code, 401)

    @patch("api.controllers.organizer_company_controller.StoreCreditsService")
    def test_get_credits_answers_the_balances_in_camel_case(self, service_class):
        """The front reads camelCase, the domain speaks snake_case"""
        service_mock(
            service_class,
            list_company_balances=[
                PlayerStoreCredit(player_id=40, player_name="Gilson", balance_cents=7500)
            ],
        )

        response = self.client.get(CREDITS_URL)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            [{"playerId": 40, "playerName": "Gilson", "balanceCents": 7500}],
        )

    @patch("api.controllers.organizer_company_controller.StoreCreditsService")
    def test_get_credits_passes_the_search_down(self, service_class):
        """It is the box the organizer types a name into"""
        service = service_mock(service_class, list_company_balances=[])

        self.client.get(CREDITS_URL, params={"search": "gil"})

        self.assertEqual(
            service.list_company_balances.call_args.kwargs,
            {"company_id": 10, "search": "gil"},
        )

    @patch("api.controllers.organizer_company_controller.StoreCreditsService")
    def test_get_credits_without_a_search_sends_none(self, service_class):
        """No box filled in lists every customer of the store"""
        service = service_mock(service_class, list_company_balances=[])

        self.client.get(CREDITS_URL)

        self.assertIsNone(service.list_company_balances.call_args.kwargs["search"])

    @patch("api.controllers.organizer_company_controller.StoreCreditsService")
    def test_get_credits_of_another_organizer_answers_403(self, service_class):
        """The contract of these endpoints asks for a refusal, not a 404"""
        service_mock(service_class, list_company_balances=ForbiddenException("not yours"))

        self.assertEqual(self.client.get(CREDITS_URL).status_code, 403)

    @patch("api.controllers.organizer_company_controller.StoreCreditsService")
    def test_get_entries_adds_who_keyed_the_movement_in(self, service_class):
        """The one field the organizer gets that the player does not"""
        service_mock(service_class, list_company_entries=[_entry()])

        response = self.client.get(ENTRIES_URL)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            [
                {
                    "id": 500,
                    "amountCents": -2500,
                    "reason": "redemption",
                    "note": "Booster de Magic",
                    "createdAt": "2026-03-01T19:30:00",
                    "tournamentId": None,
                    "tournamentName": None,
                    "createdByName": "Matheus",
                    # Answered by the service, which this test mocks: what the
                    # contract promises here is that the field is exposed.
                    "canUndo": False,
                }
            ],
        )

    @patch("api.controllers.organizer_company_controller.StoreCreditsService")
    def test_get_entries_of_an_unknown_player_answers_404(self, service_class):
        """The id came off a list that can go stale while the screen is open"""
        service_mock(service_class, list_company_entries=NotFoundException("Player not found."))

        self.assertEqual(self.client.get(ENTRIES_URL).status_code, 404)

    @patch("api.controllers.organizer_company_controller.StoreCreditsService")
    def test_post_entry_answers_201_with_the_new_balance(self, service_class):
        """The counter redraws both numbers from one answer"""
        service_mock(service_class, add_entry=(_entry(), 7500))

        response = self.client.post(
            ENTRIES_URL,
            json={
                "amountCents": -2500,
                "reason": "redemption",
                "note": "Booster de Magic",
            },
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["balanceCents"], 7500)
        self.assertEqual(response.json()["entry"]["id"], 500)
        self.assertEqual(response.json()["entry"]["createdByName"], "Matheus")

    @patch("api.controllers.organizer_company_controller.StoreCreditsService")
    def test_post_entry_hands_the_body_to_the_service(self, service_class):
        """The controller maps and delegates, it decides nothing"""
        service = service_mock(service_class, add_entry=(_entry(), 7500))

        self.client.post(
            ENTRIES_URL,
            json={"amountCents": 5000, "reason": "manual", "note": "  Troca  "},
        )

        self.assertEqual(
            service.add_entry.call_args.kwargs,
            {
                "company_id": 10,
                "player_id": 40,
                "amount_cents": 5000,
                "reason": StoreCreditReason.MANUAL,
                # Trimmed by the schema: a note of spaces is no note.
                "note": "Troca",
            },
        )

    @patch("api.controllers.organizer_company_controller.StoreCreditsService")
    def test_post_entry_that_would_overdraw_answers_400(self, service_class):
        """And the payload carries the balance that is really available"""
        service_mock(
            service_class,
            add_entry=StoreCreditException(
                "This movement would leave the balance negative.",
                details={"balanceCents": 2000},
            ),
        )

        response = self.client.post(
            ENTRIES_URL, json={"amountCents": -2500, "reason": "redemption"}
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()["resultData"]["details"], {"balanceCents": 2000}
        )

    def test_post_entry_refuses_a_reason_outside_the_enum(self):
        """A typo in the reason is a 422 from the schema, before any service"""
        response = self.client.post(
            ENTRIES_URL, json={"amountCents": -2500, "reason": "whatever"}
        )

        self.assertEqual(response.status_code, 422)

    def test_post_entry_refuses_a_note_longer_than_the_column(self):
        """255 is what the column holds, so the schema says no first"""
        response = self.client.post(
            ENTRIES_URL,
            json={"amountCents": 100, "reason": "manual", "note": "x" * 256},
        )

        self.assertEqual(response.status_code, 422)


class TestOrganizerCompanyImageController(ApiTestCase):
    """Uploading the picture of a store"""

    overrides = {get_current_organizer: lambda: ORGANIZER}

    @patch("api.controllers.organizer_company_controller.CompanyImagesService")
    @patch("api.controllers.organizer_company_controller.CompaniesService")
    def test_put_image_stores_the_file_and_answers_204(
        self, companies_class, images_class
    ):
        """The id comes from the store the guard resolved, not from the name"""
        service_mock(companies_class, require_editable_company=_company())
        images = service_mock(images_class)

        response = self.client.put(
            "/organizers/me/companies/10/image",
            files={"file": ("loja.png", b"\x89PNG\r\n\x1a\n", "image/png")},
        )

        self.assertEqual(response.status_code, 204)
        self.assertEqual(images.save.call_args.kwargs["company_id"], 10)
        self.assertEqual(images.save.call_args.kwargs["content_type"], "image/png")

    @patch("api.controllers.organizer_company_controller.CompanyImagesService")
    @patch("api.controllers.organizer_company_controller.CompaniesService")
    def test_put_image_reads_one_byte_past_the_limit_and_no_more(
        self, companies_class, images_class
    ):
        service_mock(companies_class, require_own_company=_company())
        images = service_mock(images_class)

        self.client.put(
            "/organizers/me/companies/10/image",
            files={"file": ("loja.png", b"\x89PNG" + b"0" * (2 * 1024 * 1024 + 1000), "image/png")},
        )

        self.assertEqual(len(images.save.call_args.kwargs["content"]), 2 * 1024 * 1024 + 1)

    @patch("api.controllers.organizer_company_controller.CompanyImagesService")
    @patch("api.controllers.organizer_company_controller.CompaniesService")
    def test_put_image_of_a_store_that_is_not_mine_answers_404(
        self, companies_class, images_class
    ):
        """This one keeps the 404 the rest of the companies routes answer"""
        service_mock(
            companies_class,
            require_editable_company=NotFoundException("Company not found."),
        )

        response = self.client.put(
            "/organizers/me/companies/10/image",
            files={"file": ("loja.png", b"\x89PNG\r\n\x1a\n", "image/png")},
        )

        self.assertEqual(response.status_code, 404)
        images_class.return_value.save.assert_not_called()

    @patch("api.controllers.organizer_company_controller.CompanyImagesService")
    @patch("api.controllers.organizer_company_controller.CompaniesService")
    def test_put_image_with_an_unusable_plan_answers_403(self, companies_class, images_class):
        """Changing the picture of a store is an edit: it needs a plan that can be used"""
        service_mock(companies_class, require_editable_company=SubscriptionInactiveException())

        response = self.client.put(
            "/organizers/me/companies/10/image",
            files={"file": ("loja.png", b"\x89PNG\r\n\x1a\n", "image/png")},
        )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["resultData"]["reason"], "subscription_inactive")
        images_class.return_value.save.assert_not_called()

    @patch("api.controllers.organizer_company_controller.CompanyImagesService")
    @patch("api.controllers.organizer_company_controller.CompaniesService")
    def test_put_image_answers_each_refusal_of_the_service_with_its_status_and_reason(
        self, companies_class, images_class
    ):
        """The refusal comes from the service: the screen reads the reason, never the text"""
        refusals = [
            (UnsupportedMediaTypeException("x", reason="invalid_format"), 415, "invalid_format"),
            (PayloadTooLargeException("x", reason="too_large"), 413, "too_large"),
            (UnprocessableException("x", reason="unsafe_image"), 422, "unsafe_image"),
            (
                ExternalServiceException("x", reason="moderation_unavailable"),
                503,
                "moderation_unavailable",
            ),
        ]
        service_mock(companies_class, require_editable_company=_company())

        for refusal, status, reason in refusals:
            with self.subTest(reason):
                service_mock(images_class, save=refusal)

                response = self.client.put(
                    "/organizers/me/companies/10/image",
                    files={"file": ("loja.pdf", b"%PDF-1.4", "application/pdf")},
                )

                self.assertEqual(response.status_code, status)
                self.assertEqual(response.json()["resultData"]["reason"], reason)


class TestOrganizerCompanyCreditUndoController(ApiTestCase):
    """The route that takes the newest movement of a balance back"""

    overrides = {get_current_organizer: lambda: ORGANIZER}

    def test_the_undo_requires_a_token(self):
        """Without the guard the endpoint answers 401"""
        app.dependency_overrides.clear()

        self.assertEqual(self.client.post(UNDO_ENTRY_URL).status_code, 401)

    @patch("api.controllers.organizer_company_controller.StoreCreditsService")
    def test_the_undo_answers_the_movement_and_the_new_balance(self, service_class):
        """The same shape as keying one in: both numbers from one instant"""
        service_mock(
            service_class,
            undo_entry=(
                _entry(
                    id=501,
                    amount_cents=2500,
                    reason=StoreCreditReason.ADJUSTMENT,
                    note="Reversal of movement 500, keyed in as redemption.",
                    can_undo=True,
                ),
                7500,
            ),
        )

        response = self.client.post(UNDO_ENTRY_URL)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["balanceCents"], 7500)
        self.assertEqual(response.json()["entry"]["id"], 501)
        self.assertEqual(response.json()["entry"]["reason"], "adjustment")
        self.assertTrue(response.json()["entry"]["canUndo"])

    @patch("api.controllers.organizer_company_controller.StoreCreditsService")
    def test_the_undo_hands_the_whole_path_to_the_service(self, service_class):
        """The controller maps and delegates, it decides nothing"""
        service = service_mock(service_class, undo_entry=(_entry(), 7500))

        self.client.post(UNDO_ENTRY_URL)

        self.assertEqual(
            service.undo_entry.call_args.kwargs,
            {"company_id": 10, "player_id": 40, "entry_id": 500},
        )

    @patch("api.controllers.organizer_company_controller.StoreCreditsService")
    def test_an_unknown_movement_answers_404(self, service_class):
        """The id came off a statement that can go stale on screen"""
        service_mock(
            service_class,
            undo_entry=NotFoundException("Store credit movement not found."),
        )

        self.assertEqual(self.client.post(UNDO_ENTRY_URL).status_code, 404)

    @patch("api.controllers.organizer_company_controller.StoreCreditsService")
    def test_a_movement_that_is_not_the_newest_answers_409(self, service_class):
        """And the reason travels, so the screen writes its own sentence"""
        service_mock(
            service_class,
            undo_entry=ConflictException("Not the last one.", reason="not_the_last_entry"),
        )

        response = self.client.post(UNDO_ENTRY_URL)

        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            response.json()["resultData"]["reason"], "not_the_last_entry"
        )

    @patch("api.controllers.organizer_company_controller.StoreCreditsService")
    def test_a_store_of_another_organizer_answers_403(self, service_class):
        """The same answer the rest of the credit routes give"""
        service_mock(service_class, undo_entry=ForbiddenException("not yours"))

        self.assertEqual(self.client.post(UNDO_ENTRY_URL).status_code, 403)

    @patch("api.controllers.organizer_company_controller.StoreCreditsService")
    def test_an_undo_that_would_overdraw_the_balance_answers_400(self, service_class):
        """The refusal every movement of this table shares"""
        service_mock(
            service_class,
            undo_entry=StoreCreditException("Too much.", details={"balanceCents": 300}),
        )

        response = self.client.post(UNDO_ENTRY_URL)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()["resultData"]["details"], {"balanceCents": 300}
        )


class TestOrganizerCompanyAuditController(ApiTestCase):
    """The history of one store, read from its own screen"""

    overrides = {get_current_organizer: lambda: ORGANIZER}

    def test_the_history_requires_a_token(self):
        """Without the guard the endpoint answers 401"""
        app.dependency_overrides.clear()

        self.assertEqual(self.client.get(AUDIT_URL).status_code, 401)

    @patch("api.controllers.organizer_company_controller.AuditsService")
    def test_the_history_answers_the_contract_in_camel_case(self, service_class):
        """The front reads camelCase, the domain speaks snake_case"""
        service_mock(
            service_class,
            list_company_entries=[
                AuditEntry(
                    id=900,
                    entity=AuditEntity.COMPANY,
                    entity_id=10,
                    user_id=1,
                    action=AuditAction.UPDATED,
                    field="name",
                    old_value="Loja Antiga",
                    new_value="Loja Ferro",
                    created_at=WHEN,
                    user_name="Matheus",
                    can_undo=True,
                )
            ],
        )

        response = self.client.get(AUDIT_URL)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            [
                {
                    "id": 900,
                    "action": "updated",
                    "field": "name",
                    "oldValue": "Loja Antiga",
                    "newValue": "Loja Ferro",
                    "userName": "Matheus",
                    "createdAt": "2026-03-01T19:30:00",
                    "canUndo": True,
                }
            ],
        )

    @patch("api.controllers.organizer_company_controller.AuditsService")
    def test_the_history_is_read_for_the_store_in_the_path(self, service_class):
        """The controller maps and delegates, it decides nothing"""
        service = service_mock(service_class, list_company_entries=[])

        self.client.get(AUDIT_URL)

        self.assertEqual(
            service.list_company_entries.call_args.kwargs, {"company_id": 10}
        )

    @patch("api.controllers.organizer_company_controller.AuditsService")
    def test_the_history_of_somebody_elses_store_answers_404(self, service_class):
        """The ownership rule of the stores screen, not of the credit ones"""
        service_mock(service_class, list_company_entries=NotFoundException("Company not found."))

        self.assertEqual(self.client.get(AUDIT_URL).status_code, 404)
