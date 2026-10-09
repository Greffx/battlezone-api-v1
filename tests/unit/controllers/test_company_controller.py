"""
@module: test_company_controller
"""
from unittest import TestCase
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from api.validation.user_auth import get_current_user
from application.domain.models.address import Address
from application.domain.models.company import Company
from application.domain.models.user import User
from main import app
from utils.exceptions.common_exceptions import NotFoundException, PlanLimitException, \
    ConflictException

LOGGED_USER = User(
    id=1,
    name="Matheus",
    email="matheus@example.com",
    phone="5551999999999",
    status=True,
)

PAYLOAD = {
    "name": "Loja Ferro",
    "cnpj": "12.345.678/0001-99",
    "email": "contato@lojaferro.com.br",
    "address": {
        "street": "Av Ipiranga 100",
        "city": "Porto Alegre",
        "state": "rs",
        "zipCode": "90160-091",
    },
}


def _company(**overrides) -> Company:
    """Build the company the service is expected to answer with."""
    data = {
        "id": 10,
        "organizer_id": 7,
        "name": "Loja Ferro",
        "cnpj": "12345678000199",
        "is_headquarters": True,
        "active": True,
        "address": Address(
            street="Av Ipiranga 100", city="Porto Alegre", state="RS", zip_code="90160091"
        ),
    }
    data.update(overrides)
    return Company(**data)


class TestCompanyController(TestCase):
    """Test class for the companies controller"""

    def setUp(self):
        self.client = TestClient(app)
        app.dependency_overrides[get_current_user] = lambda: LOGGED_USER

    def tearDown(self):
        app.dependency_overrides.clear()

    def test_post_company_requires_a_token(self):
        """Without the Authorization header the endpoint answers 401"""
        app.dependency_overrides.clear()

        response = self.client.post("/companies", json=PAYLOAD)

        self.assertEqual(response.status_code, 401)

    @patch("api.controllers.company_controller.CompaniesService")
    def test_post_company_success(self, mock_service_cls):
        """POST /companies answers 201 and normalizes cnpj, zip code and state"""
        mock_service = MagicMock()
        mock_service.create_company.return_value = _company()
        mock_service_cls.return_value = mock_service

        response = self.client.post("/companies", json=PAYLOAD)

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["cnpj"], "12345678000199")
        self.assertTrue(response.json()["isHeadquarters"])
        self.assertEqual(response.json()["address"]["zipCode"], "90160091")

        kwargs = mock_service.create_company.call_args.kwargs
        self.assertEqual(kwargs["cnpj"], "12345678000199")
        self.assertEqual(kwargs["address"].state, "RS")
        self.assertEqual(kwargs["address"].zip_code, "90160091")

    def test_post_company_rejects_invalid_cnpj(self):
        """A cnpj without 14 digits never reaches the service"""
        response = self.client.post("/companies", json={**PAYLOAD, "cnpj": "123456"})

        self.assertEqual(response.status_code, 422)

    @patch("api.controllers.company_controller.CompaniesService")
    def test_post_company_over_plan_limit(self, mock_service_cls):
        """The plan limit surfaces as 403 with the reason in the body"""
        mock_service = MagicMock()
        mock_service.create_company.side_effect = PlanLimitException(
            "The normal plan allows 1 active company(ies)."
        )
        mock_service_cls.return_value = mock_service

        response = self.client.post("/companies", json=PAYLOAD)

        self.assertEqual(response.status_code, 403)
        self.assertIn("normal plan", response.json()["resultData"]["description"])

    @patch("api.controllers.company_controller.CompaniesService")
    def test_get_companies_success(self, mock_service_cls):
        """GET /companies answers the list of the logged organizer"""
        mock_service = MagicMock()
        mock_service.list_companies.return_value = [_company(), _company(id=11)]
        mock_service_cls.return_value = mock_service

        response = self.client.get("/companies")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()), 2)

    @patch("api.controllers.company_controller.CompaniesService")
    def test_get_company_of_another_organizer(self, mock_service_cls):
        """A company of someone else answers 404"""
        mock_service = MagicMock()
        mock_service.get_company.side_effect = NotFoundException("Company not found.")
        mock_service_cls.return_value = mock_service

        response = self.client.get("/companies/999")

        self.assertEqual(response.status_code, 404)

    @patch("api.controllers.company_controller.CompaniesService")
    def test_put_company_success(self, mock_service_cls):
        """PUT /companies/{id} forwards only the fields that were sent"""
        mock_service = MagicMock()
        mock_service.update_company.return_value = _company(name="Loja Ferro Centro")
        mock_service_cls.return_value = mock_service

        response = self.client.put("/companies/10", json={"name": "Loja Ferro Centro"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["name"], "Loja Ferro Centro")

        kwargs = mock_service.update_company.call_args.kwargs
        self.assertEqual(kwargs["name"], "Loja Ferro Centro")
        self.assertIsNone(kwargs["address"])

    @patch("api.controllers.company_controller.CompaniesService")
    def test_delete_company_success(self, mock_service_cls):
        """DELETE /companies/{id} answers 204 and deactivates the record"""
        mock_service = MagicMock()
        mock_service.deactivate_company.return_value = None
        mock_service_cls.return_value = mock_service

        response = self.client.delete("/companies/10")

        self.assertEqual(response.status_code, 204)
        mock_service.deactivate_company.assert_called_once_with(user=LOGGED_USER, company_id=10)

    @patch("api.controllers.company_controller.CompaniesService")
    def test_patch_company_success(self, mock_service_cls):
        """PATCH /companies/{id} answers 204 and activates the record"""

        mock_service = MagicMock()
        mock_service.activate_company.return_value = None
        mock_service_cls.return_value = mock_service

        response = self.client.patch("/companies/10")

        self.assertEqual(response.status_code, 204)

        mock_service.activate_company.assert_called_once_with(
            user=LOGGED_USER,
            company_id=10,
        )

    @patch("api.controllers.company_controller.CompaniesService")
    def test_patch_company_not_found(self, mock_service_cls):
        """Activating an unknown company answers 404"""

        mock_service = MagicMock()
        mock_service.activate_company.side_effect = NotFoundException(
            "Company not found."
        )
        mock_service_cls.return_value = mock_service

        response = self.client.patch("/companies/999")

        self.assertEqual(response.status_code, 404)

    @patch("api.controllers.company_controller.CompaniesService")
    def test_patch_company_conflict(self, mock_service_cls):
        """Business rule conflicts answer 409"""

        mock_service = MagicMock()
        mock_service.activate_company.side_effect = ConflictException(
            "Cannot activate company."
        )
        mock_service_cls.return_value = mock_service

        response = self.client.patch("/companies/10")

        self.assertEqual(response.status_code, 409)
