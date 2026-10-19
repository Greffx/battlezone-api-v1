"""
@module: test_organizer_auth_dependency
"""
from unittest import TestCase
from unittest.mock import MagicMock, patch

from api.validation.organizer_auth import get_current_organizer
from application.domain.models.organizer import Organizer
from application.domain.models.user import User
from utils.exceptions.common_exceptions import ForbiddenException

USER = User(id=1, name="Matheus", email="matheus@example.com", phone="5551999999999",
            status=True)
ORGANIZER = Organizer(id=7, user_id=1, name="Loja Ferro", email="matheus@example.com")


class TestOrganizerAuthDependency(TestCase):
    """Test the guard of the organizer-only endpoints"""

    def setUp(self):
        self.service = MagicMock()
        self.service_patch = patch(
            "api.validation.organizer_auth.OrganizersService", return_value=self.service
        )
        self.service_patch.start()

    def tearDown(self):
        self.service_patch.stop()

    def test_organizer_is_resolved(self):
        """A logged-in organizer gets its profile"""
        self.service.require_profile.return_value = ORGANIZER

        result = get_current_organizer(user=USER)

        self.assertEqual(result, ORGANIZER)
        self.service.require_profile.assert_called_once_with(user=USER)

    def test_plain_player_is_refused(self):
        """A logged-in user without an organizer profile gets 403"""
        self.service.require_profile.side_effect = ForbiddenException(
            "This account is not an organizer."
        )

        with self.assertRaises(ForbiddenException):
            get_current_organizer(user=USER)
