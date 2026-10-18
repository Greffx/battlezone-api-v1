"""
@module: test_notification_controller
"""

from datetime import datetime
from unittest import TestCase
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from api.validation.user_auth import get_current_user
from application.domain.enums.notification_type import NotificationType
from application.domain.models.notification import Notification
from application.domain.models.user import User
from main import app

LOGGED_USER = User(
    id=1,
    name="Gilson",
    email="gilson@email.com",
    phone="555199999999",
    status=True,
)


def _notification(**overrides) -> Notification:
    """Build the notification the service is expected to answer with."""
    data = {
        "id": 70,
        "user_id": 1,
        "type": NotificationType.WAITLIST_SEAT_OPEN,
        "title": "Abriu uma vaga",
        "body": "Uma vaga abriu em Cup do Bairro.",
        "link": "/tournaments/30",
        "created_at": datetime(2099, 9, 1, 10),
    }
    data.update(overrides)
    return Notification(**data)


class TestNotificationController(TestCase):
    """Test class for the bell of the logged-in user"""

    def setUp(self):
        self.client = TestClient(app)
        app.dependency_overrides[get_current_user] = lambda: LOGGED_USER

    def tearDown(self):
        app.dependency_overrides.clear()

    @patch("api.controllers.notification_controller.NotificationsService")
    def test_every_route_requires_a_token(self, mock_service_cls):
        """Without the Authorization header both routes answer 401"""
        app.dependency_overrides.clear()

        responses = [
            self.client.get("/notifications/me"),
            self.client.post("/notifications/me/read"),
        ]

        self.assertEqual([r.status_code for r in responses], [401] * 2)
        mock_service_cls.assert_not_called()

    @patch("api.controllers.notification_controller.NotificationsService")
    def test_get_my_notifications_success(self, mock_service_cls):
        """GET answers the notifications and the badge in one request"""
        mock_service = MagicMock()
        mock_service.list_my_notifications.return_value = [_notification()]
        mock_service.count_unread.return_value = 1
        mock_service_cls.return_value = mock_service

        response = self.client.get("/notifications/me")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["unreadCount"], 1)
        self.assertEqual(body["items"][0]["id"], 70)
        self.assertEqual(body["items"][0]["type"], "waitlist_seat_open")
        self.assertEqual(body["items"][0]["link"], "/tournaments/30")
        self.assertIsNone(body["items"][0]["readAt"])
        mock_service.list_my_notifications.assert_called_once_with(
            LOGGED_USER, page=1, page_size=20
        )

    @patch("api.controllers.notification_controller.NotificationsService")
    def test_get_my_notifications_forwards_the_page(self, mock_service_cls):
        """The page travels to the service already typed"""
        mock_service = MagicMock()
        mock_service.list_my_notifications.return_value = []
        mock_service.count_unread.return_value = 0
        mock_service_cls.return_value = mock_service

        response = self.client.get("/notifications/me?page=2&pageSize=5")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["items"], [])
        mock_service.list_my_notifications.assert_called_once_with(
            LOGGED_USER, page=2, page_size=5
        )

    def test_get_my_notifications_rejects_an_empty_page(self):
        """Paging starts at one"""
        response = self.client.get("/notifications/me?page=0")

        self.assertEqual(response.status_code, 422)

    @patch("api.controllers.notification_controller.NotificationsService")
    def test_get_my_notifications_already_read(self, mock_service_cls):
        """A read notification carries the moment it was opened"""
        mock_service = MagicMock()
        mock_service.list_my_notifications.return_value = [
            _notification(read_at=datetime(2099, 9, 2, 8))
        ]
        mock_service.count_unread.return_value = 0
        mock_service_cls.return_value = mock_service

        body = self.client.get("/notifications/me").json()

        self.assertEqual(body["unreadCount"], 0)
        self.assertEqual(body["items"][0]["readAt"], "2099-09-02T08:00:00")

    @patch("api.controllers.notification_controller.NotificationsService")
    def test_post_notifications_read_success(self, mock_service_cls):
        """POST answers how many notifications were still unread"""
        mock_service = MagicMock()
        mock_service.mark_all_as_read.return_value = 3
        mock_service_cls.return_value = mock_service

        response = self.client.post("/notifications/me/read")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["markedCount"], 3)
        mock_service.mark_all_as_read.assert_called_once_with(LOGGED_USER)
