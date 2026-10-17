"""
@module: test_address_controller
"""

from unittest import TestCase
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from api.validation.user_auth import get_current_user
from application.domain.models.address import Address
from application.domain.models.user import User
from main import app
from utils.exceptions.common_exceptions import (
    ExternalServiceException,
    NotFoundException,
)

LOGGED_USER = User(
    id=1,
    name="Matheus",
    email="matheus@example.com",
    phone="5551999999999",
    status=True,
)

ADDRESS = Address(
    street="Avenida Ipiranga",
    city="Porto Alegre",
    state="RS",
    zip_code="90160091",
)


class TestAddressController(TestCase):
    """Test class for the addresses controller"""

    def setUp(self):
        self.client = TestClient(app)
        app.dependency_overrides[get_current_user] = lambda: LOGGED_USER

    def tearDown(self):
        app.dependency_overrides.clear()

    @patch("api.controllers.address_controller.AddressesService")
    def test_get_address_by_zip_code(self, mock_service_cls):
        """A known zip code answers camel cased, with no id"""
        mock_service = MagicMock()
        mock_service.find_by_zip_code.return_value = ADDRESS
        mock_service_cls.return_value = mock_service

        response = self.client.get("/addresses/90160-091")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "street": "Avenida Ipiranga",
                "city": "Porto Alegre",
                "state": "RS",
                "zipCode": "90160091",
            },
        )

    @patch("api.controllers.address_controller.AddressesService")
    def test_get_address_of_unknown_zip_code(self, mock_service_cls):
        """An unknown zip code answers 404"""
        mock_service = MagicMock()
        mock_service.find_by_zip_code.side_effect = NotFoundException(
            "Zip code not found."
        )
        mock_service_cls.return_value = mock_service

        self.assertEqual(self.client.get("/addresses/99999999").status_code, 404)

    @patch("api.controllers.address_controller.AddressesService")
    def test_get_address_when_directory_is_down(self, mock_service_cls):
        """A directory outage answers 503 so the form can fall back to typing"""
        mock_service = MagicMock()
        mock_service.find_by_zip_code.side_effect = ExternalServiceException(
            "The zip code service is unavailable. Fill the address manually."
        )
        mock_service_cls.return_value = mock_service

        self.assertEqual(self.client.get("/addresses/90160091").status_code, 503)

    def test_zip_code_lookup_requires_login(self):
        """Without a token the route answers 401, not the address"""
        app.dependency_overrides.clear()

        self.assertEqual(self.client.get("/addresses/90160091").status_code, 401)
