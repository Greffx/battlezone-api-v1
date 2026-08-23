"""
@module e2e.test_get_status_e2e
"""

from unittest import TestCase

from fastapi.testclient import TestClient

from main import app


class TestGetStatus(TestCase):
    """
    Tests E2E for GetStatus
    """

    def setUp(self):
        self.client = TestClient(app)

    def test_get_status(self):
        """
        Test GetStatus E2E
        """

        response = self.client.get("/status")
        body = response.json()

        self.assertIsNotNone(body)
        self.assertEqual(body, "Ok")

