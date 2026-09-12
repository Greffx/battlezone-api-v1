"""
@module: test_organizer_controller
"""
from unittest import TestCase
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from api.dependencies.auth import get_current_user
from application.domain.enums.planos import Plano
from application.domain.models.organizer import Organizer
from application.domain.models.user import User
from main import app
from utils.exceptions.common_exceptions import ConflictException, ForbiddenException

LOGGED_USER = User(
    id=1,
    name="Matheus",
    email="matheus@example.com",
    phone="5551999999999",
    status=True,
)


def _organizer(plan: Plano = Plano.NORMAL) -> Organizer:
    """Build the organizer the service is expected to answer with."""
    return Organizer(
        id=7,
        user_id=1,
        name="Loja Ferro",
        email="contato@lojaferro.com.br",
        phone="5551999999999",
        plan=plan,
    )


class TestOrganizerController(TestCase):
    """Test class for the organizers controller"""

    def setUp(self):
        self.client = TestClient(app)
        app.dependency_overrides[get_current_user] = lambda: LOGGED_USER

    def tearDown(self):
        app.dependency_overrides.clear()

    def test_post_organizer_requires_a_token(self):
        """Without the Authorization header the endpoint answers 401"""
        app.dependency_overrides.clear()

        response = self.client.post("/organizers", json={})

        self.assertEqual(response.status_code, 401)

    @patch("api.controllers.organizer_controller.OrganizersService")
    def test_post_organizer_success(self, mock_service_cls):
        """POST /organizers answers 201 and reports the company limit of the plan"""
        mock_service = MagicMock()
        mock_service.create_profile.return_value = _organizer()
        mock_service_cls.return_value = mock_service

        response = self.client.post("/organizers", json={"name": "Loja Ferro"})

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["plan"], "normal")
        self.assertEqual(response.json()["companyLimit"], 1)

    @patch("api.controllers.organizer_controller.OrganizersService")
    def test_post_organizer_twice(self, mock_service_cls):
        """A second profile for the same user answers 409"""
        mock_service = MagicMock()
        mock_service.create_profile.side_effect = ConflictException(
            "This user already has an organizer profile."
        )
        mock_service_cls.return_value = mock_service

        response = self.client.post("/organizers", json={})

        self.assertEqual(response.status_code, 409)

    @patch("api.controllers.organizer_controller.OrganizersService")
    def test_get_me_when_not_an_organizer(self, mock_service_cls):
        """A plain player asking for the organizer profile answers 403"""
        mock_service = MagicMock()
        mock_service.require_profile.side_effect = ForbiddenException(
            "This account is not an organizer."
        )
        mock_service_cls.return_value = mock_service

        response = self.client.get("/organizers/me")

        self.assertEqual(response.status_code, 403)

    @patch("api.controllers.organizer_controller.OrganizersService")
    def test_put_plan_reports_the_new_limit(self, mock_service_cls):
        """Upgrading to diamante answers an unlimited company limit"""
        mock_service = MagicMock()
        mock_service.change_plan.return_value = _organizer(plan=Plano.DIAMANTE)
        mock_service_cls.return_value = mock_service

        response = self.client.put("/organizers/me/plan", json={"plan": "diamante"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["plan"], "diamante")
        self.assertIsNone(response.json()["companyLimit"])

    def test_put_plan_rejects_unknown_plan(self):
        """A plan outside the catalogue never reaches the service"""
        response = self.client.put("/organizers/me/plan", json={"plan": "platina"})

        self.assertEqual(response.status_code, 422)
