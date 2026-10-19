"""
@module: test_notifications_service
"""

from datetime import timedelta
from unittest import TestCase
from unittest.mock import MagicMock

from application.domain.enums.notification_type import NotificationType
from application.domain.models.notification import Notification
from application.domain.models.user import User
from application.services.notifications_service import NotificationsService
from utils.datetime_utils import now

USER = User(id=1, name="Gilson", email="gilson@email.com", phone="555199999999", status=True)


def _notification(**overrides) -> Notification:
    """Build a notification of the logged-in user."""
    data = {
        "id": 70,
        "user_id": USER.id,
        "type": NotificationType.WAITLIST_SEAT_OPEN,
        "title": "Abriu uma vaga",
        "body": "Uma vaga abriu em Cup do Bairro.",
        "link": "/tournaments/30",
    }
    data.update(overrides)
    return Notification(**data)


class TestNotificationsService(TestCase):
    """Test NotificationsService class"""

    def setUp(self):
        self.repo = MagicMock()
        self.repo.list_by_user.return_value = [_notification()]
        self.repo.count_unread.return_value = 1
        self.repo.mark_all_as_read.return_value = 3
        self.repo.create.side_effect = lambda notification: notification

        self.sut = NotificationsService(repo=self.repo)

    def test_list_my_notifications_turns_the_page_into_limit_and_offset(self):
        """The page of the bell becomes a window over the rows"""
        result = self.sut.list_my_notifications(USER, page=3, page_size=10)

        self.assertEqual(len(result), 1)
        self.repo.list_by_user.assert_called_once_with(user_id=1, limit=10, offset=20)

    def test_list_my_notifications_first_page(self):
        """The first page starts at the beginning"""
        self.sut.list_my_notifications(USER)

        self.repo.list_by_user.assert_called_once_with(user_id=1, limit=20, offset=0)

    def test_count_unread(self):
        """The badge comes from the repository, for the logged-in user only"""
        self.assertEqual(self.sut.count_unread(USER), 1)
        self.repo.count_unread.assert_called_once_with(user_id=1)

    def test_mark_all_as_read_uses_the_platform_clock(self):
        """Reading the bell is stamped with the wall clock of the platform"""
        result = self.sut.mark_all_as_read(USER)

        self.assertEqual(result, 3)
        read_at = self.repo.mark_all_as_read.call_args.kwargs["read_at"]
        # now() is naive on purpose, so it compares with the TIMESTAMP columns,
        # and it is the wall clock of the platform, not of the machine.
        self.assertIsNone(read_at.tzinfo)
        self.assertLess(abs(read_at - now()), timedelta(seconds=5))

    def test_notify_builds_the_notification(self):
        """What happened travels as the enum, with the link the bell opens"""
        result = self.sut.notify(
            user_id=1,
            notification_type=NotificationType.WAITLIST_SEAT_OPEN,
            title="Abriu uma vaga",
            body="Uma vaga abriu em Cup do Bairro.",
            link="/tournaments/30",
        )

        self.assertEqual(result.type, NotificationType.WAITLIST_SEAT_OPEN)
        self.assertEqual(result.user_id, 1)
        self.assertEqual(result.link, "/tournaments/30")
        self.assertFalse(result.is_read())
        self.repo.create.assert_called_once()

    def test_notify_without_body_or_link(self):
        """A headline alone is enough to put something in the bell"""
        result = self.sut.notify(
            user_id=1,
            notification_type=NotificationType.TOURNAMENT_CANCELLED,
            title="Torneio cancelado",
        )

        self.assertIsNone(result.body)
        self.assertIsNone(result.link)
