"""
@module: test_organizer_company_controller
"""

from datetime import datetime
from unittest import TestCase
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from api.validation.organizer_auth import get_current_organizer
from application.domain.enums.store_credit_reason import StoreCreditReason
from application.domain.models.address import Address
from application.domain.models.company import Company
from application.domain.models.organizer import Organizer
from application.domain.models.store_credit import PlayerStoreCredit, StoreCreditEntry
from main import app
from utils.exceptions.common_exceptions import (
    CompanyException,
    ForbiddenException,
    NotFoundException,
    StoreCreditException,
)

ORGANIZER = Organizer(id=7, user_id=1, name="Matheus", email="matheus@example.com")
WHEN = datetime(2026, 3, 1, 19, 30)

CREDITS_URL = "/organizers/me/companies/10/credits"
ENTRIES_URL = "/organizers/me/companies/10/credits/40/entries"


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


class TestOrganizerCompanyCreditsController(TestCase):
    """The counter endpoints: looking credit up and moving it"""

    def setUp(self):
        self.client = TestClient(app)
        app.dependency_overrides[get_current_organizer] = lambda: ORGANIZER

    def tearDown(self):
        app.dependency_overrides.clear()

    def test_the_credits_listing_requires_a_token(self):
        """Without the guard the endpoint answers 401"""
        app.dependency_overrides.clear()

        self.assertEqual(self.client.get(CREDITS_URL).status_code, 401)

    @patch("api.controllers.organizer_company_controller.StoreCreditsService")
    def test_get_credits_answers_the_balances_in_camel_case(self, service_class):
        """The front reads camelCase, the domain speaks snake_case"""
        service = MagicMock()
        service_class.return_value = service
        service.list_company_balances.return_value = [
            PlayerStoreCredit(player_id=40, player_name="Gilson", balance_cents=7500)
        ]

        response = self.client.get(CREDITS_URL)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            [{"playerId": 40, "playerName": "Gilson", "balanceCents": 7500}],
        )

    @patch("api.controllers.organizer_company_controller.StoreCreditsService")
    def test_get_credits_passes_the_search_down(self, service_class):
        """It is the box the organizer types a name into"""
        service = MagicMock()
        service_class.return_value = service
        service.list_company_balances.return_value = []

        self.client.get(CREDITS_URL, params={"search": "gil"})

        self.assertEqual(
            service.list_company_balances.call_args.kwargs,
            {"company_id": 10, "search": "gil"},
        )

    @patch("api.controllers.organizer_company_controller.StoreCreditsService")
    def test_get_credits_without_a_search_sends_none(self, service_class):
        """No box filled in lists every customer of the store"""
        service = MagicMock()
        service_class.return_value = service
        service.list_company_balances.return_value = []

        self.client.get(CREDITS_URL)

        self.assertIsNone(service.list_company_balances.call_args.kwargs["search"])

    @patch("api.controllers.organizer_company_controller.StoreCreditsService")
    def test_get_credits_of_another_organizer_answers_403(self, service_class):
        """The contract of these endpoints asks for a refusal, not a 404"""
        service = MagicMock()
        service_class.return_value = service
        service.list_company_balances.side_effect = ForbiddenException("not yours")

        self.assertEqual(self.client.get(CREDITS_URL).status_code, 403)

    @patch("api.controllers.organizer_company_controller.StoreCreditsService")
    def test_get_entries_adds_who_keyed_the_movement_in(self, service_class):
        """The one field the organizer gets that the player does not"""
        service = MagicMock()
        service_class.return_value = service
        service.list_company_entries.return_value = [_entry()]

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
                }
            ],
        )

    @patch("api.controllers.organizer_company_controller.StoreCreditsService")
    def test_get_entries_of_an_unknown_player_answers_404(self, service_class):
        """The id came off a list that can go stale while the screen is open"""
        service = MagicMock()
        service_class.return_value = service
        service.list_company_entries.side_effect = NotFoundException("Player not found.")

        self.assertEqual(self.client.get(ENTRIES_URL).status_code, 404)

    @patch("api.controllers.organizer_company_controller.StoreCreditsService")
    def test_post_entry_answers_201_with_the_new_balance(self, service_class):
        """The counter redraws both numbers from one answer"""
        service = MagicMock()
        service_class.return_value = service
        service.add_entry.return_value = (_entry(), 7500)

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
        service = MagicMock()
        service_class.return_value = service
        service.add_entry.return_value = (_entry(), 7500)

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
        service = MagicMock()
        service_class.return_value = service
        service.add_entry.side_effect = StoreCreditException(
            "This movement would leave the balance negative.",
            details={"balanceCents": 2000},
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


class TestOrganizerCompanyImageController(TestCase):
    """Uploading the picture of a store"""

    def setUp(self):
        self.client = TestClient(app)
        app.dependency_overrides[get_current_organizer] = lambda: ORGANIZER

    def tearDown(self):
        app.dependency_overrides.clear()

    @patch("api.controllers.organizer_company_controller.CompanyImagesService")
    @patch("api.controllers.organizer_company_controller.CompaniesService")
    def test_put_image_stores_the_file_and_answers_204(
        self, companies_class, images_class
    ):
        """The id comes from the store the guard resolved, not from the name"""
        companies = MagicMock()
        companies_class.return_value = companies
        companies.require_own_company.return_value = _company()
        images = MagicMock()
        images_class.return_value = images

        response = self.client.put(
            "/organizers/me/companies/10/image",
            files={"file": ("loja.png", b"\x89PNG\r\n\x1a\n", "image/png")},
        )

        self.assertEqual(response.status_code, 204)
        self.assertEqual(images.save.call_args.kwargs["company_id"], 10)
        self.assertEqual(images.save.call_args.kwargs["content_type"], "image/png")

    @patch("api.controllers.organizer_company_controller.CompanyImagesService")
    @patch("api.controllers.organizer_company_controller.CompaniesService")
    def test_put_image_of_a_store_that_is_not_mine_answers_404(
        self, companies_class, images_class
    ):
        """This one keeps the 404 the rest of the companies routes answer"""
        companies = MagicMock()
        companies_class.return_value = companies
        companies.require_own_company.side_effect = NotFoundException(
            "Company not found."
        )

        response = self.client.put(
            "/organizers/me/companies/10/image",
            files={"file": ("loja.png", b"\x89PNG\r\n\x1a\n", "image/png")},
        )

        self.assertEqual(response.status_code, 404)
        images_class.return_value.save.assert_not_called()

    @patch("api.controllers.organizer_company_controller.CompanyImagesService")
    @patch("api.controllers.organizer_company_controller.CompaniesService")
    def test_put_image_refuses_a_file_that_is_not_an_image(
        self, companies_class, images_class
    ):
        """The refusal comes from the service and lands as a 400"""
        companies = MagicMock()
        companies_class.return_value = companies
        companies.require_own_company.return_value = _company()
        images = MagicMock()
        images_class.return_value = images
        images.save.side_effect = CompanyException("The picture must be one of jpg.")

        response = self.client.put(
            "/organizers/me/companies/10/image",
            files={"file": ("loja.pdf", b"%PDF-1.4", "application/pdf")},
        )

        self.assertEqual(response.status_code, 400)
