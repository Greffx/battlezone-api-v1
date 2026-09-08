"""
@module: test_status_controller
"""

from unittest import TestCase

from api.controllers.status_controller import get_status


class TestStatusController(TestCase):
    """
    Test class for StatusController
    """

    def test_get_status_success(self):
        """Test get_status returns success."""

        response = get_status()

        self.assertIsNotNone(response)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.body.decode(), "Ok")
