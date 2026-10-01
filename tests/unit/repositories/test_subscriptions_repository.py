"""
@module: test_subscriptions_repository
"""

from unittest import TestCase
from unittest.mock import MagicMock

import pytest

from application.domain.enums.subscription_status import SubscriptionStatus
from application.domain.models.organizer import Organizer
from application.domain.models.plan import Plan
from application.domain.models.subscription import Subscription
from infrastructure.repositories.subscriptions_repository import (
    SubscriptionsRepository,
)
from utils.exceptions.common_exceptions import RepositoryException


@pytest.mark.usefixtures(
    "user",
    "plan",
    "organizer",
    "subscription",
    "subscription_with_joins"
)
class TestSubscriptionsRepository(TestCase):
    """Tests for SubscriptionsRepository"""

    def setUp(self):
        self._conn_mock = MagicMock()
        self._cursor_mock = MagicMock()

        self._conn_mock.cursor.return_value.__enter__.return_value = (
            self._cursor_mock
        )

        self.sut = SubscriptionsRepository(
            connection=self._conn_mock
        )

        self.plan = Plan(**self.plan)
        self.organizer = Organizer(**self.organizer)

        subscription_data = self.subscription.copy()

        subscription_data["status"] = SubscriptionStatus(subscription_data["status"])

        self.subscription = Subscription(
            **subscription_data,
            organizer=self.organizer,
            plan=self.plan,
        )

    def test_create_subscription_success(self):
        """Test creating a subscriptions.json"""

        self._cursor_mock.fetchone.return_value = (
            self.subscription_with_joins
        )

        result = self.sut.create(self.subscription)

        self.assertIsNotNone(result)

        self.assertEqual(self._cursor_mock.execute.call_count, 2)
        self._conn_mock.commit.assert_called_once()

    def test_create_subscription_exception(self):
        """Test exception while creating subscriptions.json"""

        self._cursor_mock.execute.side_effect = Exception(
            "DB error"
        )

        with self.assertRaises(RepositoryException):
            self.sut.create(self.subscription)

    def test_get_by_id_success(self):
        """Test get_by_id returns subscriptions.json"""

        self._cursor_mock.fetchone.return_value = (
            self.subscription_with_joins
        )

        result = self.sut.get_by_id(1)

        self.assertIsNotNone(result)

        self._cursor_mock.execute.assert_called_once()

    def test_get_by_id_not_found(self):
        """Test get_by_id returns None"""

        self._cursor_mock.fetchone.return_value = None

        result = self.sut.get_by_id(999)

        self.assertIsNone(result)

    def test_get_by_id_exception(self):
        """Test get_by_id exception"""

        self._cursor_mock.execute.side_effect = Exception(
            "DB error"
        )

        with self.assertRaises(RepositoryException):
            self.sut.get_by_id(1)

    def test_get_by_organizer_id_success(self):
        """Test finding a subscriptions.json by organizer"""

        self._cursor_mock.fetchone.return_value = (
            self.subscription_with_joins
        )

        result = self.sut.get_by_organizer_id(
            self.organizer.id
        )

        self.assertIsNotNone(result)

        self._cursor_mock.execute.assert_called_once()

    def test_get_by_organizer_id_not_found(self):
        """Test no subscriptions.json found for organizer"""

        self._cursor_mock.fetchone.return_value = None

        result = self.sut.get_by_organizer_id(
            self.organizer.id
        )

        self.assertIsNone(result)

    def test_get_by_organizer_id_exception(self):
        """Test organizer lookup exception"""

        self._cursor_mock.execute.side_effect = Exception(
            "DB error"
        )

        with self.assertRaises(RepositoryException):
            self.sut.get_by_organizer_id(
                self.organizer.id
            )

    def test_update_subscription_success(self):
        """Test updating a subscription"""

        self._cursor_mock.fetchone.return_value = self.subscription_with_joins

        result = self.sut.update(self.subscription)

        self.assertIsNotNone(result)

        self.assertEqual(
            self._cursor_mock.execute.call_count,
            2,
        )

        self._conn_mock.commit.assert_called_once()

    def test_update_subscription_exception(self):
        """Test update exception"""

        self._cursor_mock.execute.side_effect = Exception(
            "DB error"
        )

        with self.assertRaises(RepositoryException):
            self.sut.update(self.subscription)
