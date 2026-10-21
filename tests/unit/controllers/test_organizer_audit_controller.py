"""
@module: test_organizer_audit_controller
"""

from datetime import datetime
from unittest import TestCase
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from api.validation.organizer_auth import get_current_organizer
from application.domain.enums.audit_action import AuditAction
from application.domain.enums.audit_entity import AuditEntity
from application.domain.models.audit import AuditEntry
from application.domain.models.organizer import Organizer
from main import app
from utils.exceptions.common_exceptions import (
    ConflictException,
    ForbiddenException,
    NotFoundException,
)

ORGANIZER = Organizer(id=7, user_id=1, name="Matheus", email="matheus@example.com")
WHEN = datetime(2026, 3, 1, 19, 30)

AUDIT_URL = "/organizers/me/audit"
UNDO_URL = "/organizers/me/audit/900/undo"


def _entry(**overrides) -> AuditEntry:
    """Build an entry as the service answers it."""
    data = {
        "id": 900,
        "entity": AuditEntity.COMPANY,
        "entity_id": 10,
        "user_id": 1,
        "action": AuditAction.UPDATED,
        "field": "name",
        "old_value": "Loja Antiga",
        "new_value": "Loja Ferro",
        "created_at": WHEN,
        "user_name": "Matheus",
        "company_name": "Loja Ferro",
        "can_undo": True,
    }
    data.update(overrides)
    return AuditEntry(**data)


class TestOrganizerAuditListing(TestCase):
    """The log of every store of the organizer"""

    def setUp(self):
        self.client = TestClient(app)
        app.dependency_overrides[get_current_organizer] = lambda: ORGANIZER

    def tearDown(self):
        app.dependency_overrides.clear()

    def test_the_listing_requires_a_token(self):
        """Without the guard the endpoint answers 401"""
        app.dependency_overrides.clear()

        self.assertEqual(self.client.get(AUDIT_URL).status_code, 401)

    @patch("api.controllers.organizer_audit_controller.AuditsService")
    def test_the_listing_answers_the_contract_in_camel_case(self, service_class):
        """Every line names its store, which the single-store history does not"""
        service = MagicMock()
        service_class.return_value = service
        service.list_organizer_entries.return_value = [_entry()]

        response = self.client.get(AUDIT_URL)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            [
                {
                    "id": 900,
                    "action": "updated",
                    "field": "name",
                    "oldValue": "Loja Antiga",
                    "newValue": "Loja Ferro",
                    "userName": "Matheus",
                    "createdAt": "2026-03-01T19:30:00",
                    "canUndo": True,
                    "companyId": 10,
                    "companyName": "Loja Ferro",
                }
            ],
        )

    @patch("api.controllers.organizer_audit_controller.AuditsService")
    def test_the_store_of_a_line_is_the_record_the_entry_points_at(self, service_class):
        """`entity_id` is the company id, and the client reads it as one"""
        service = MagicMock()
        service_class.return_value = service
        service.list_organizer_entries.return_value = [_entry(entity_id=11)]

        response = self.client.get(AUDIT_URL)

        self.assertEqual(response.json()[0]["companyId"], 11)

    @patch("api.controllers.organizer_audit_controller.AuditsService")
    def test_a_registration_answers_no_field_and_no_values(self, service_class):
        """It is about the store and not about one of its fields"""
        service = MagicMock()
        service_class.return_value = service
        service.list_organizer_entries.return_value = [
            _entry(
                action=AuditAction.CREATED,
                field=None,
                old_value=None,
                new_value=None,
                can_undo=False,
            )
        ]

        line = self.client.get(AUDIT_URL).json()[0]

        self.assertEqual(line["action"], "created")
        self.assertIsNone(line["field"])
        self.assertIsNone(line["oldValue"])
        self.assertFalse(line["canUndo"])

    @patch("api.controllers.organizer_audit_controller.AuditsService")
    def test_an_organizer_with_no_history_answers_an_empty_list(self, service_class):
        """Which is what the screen prints when there is nothing to show"""
        service = MagicMock()
        service_class.return_value = service
        service.list_organizer_entries.return_value = []

        self.assertEqual(self.client.get(AUDIT_URL).json(), [])


class TestOrganizerAuditUndo(TestCase):
    """The route that undoes the last change of a store"""

    def setUp(self):
        self.client = TestClient(app)
        app.dependency_overrides[get_current_organizer] = lambda: ORGANIZER

    def tearDown(self):
        app.dependency_overrides.clear()

    def test_the_undo_requires_a_token(self):
        """Without the guard the endpoint answers 401"""
        app.dependency_overrides.clear()

        self.assertEqual(self.client.post(UNDO_URL).status_code, 401)

    @patch("api.controllers.organizer_audit_controller.AuditsService")
    def test_the_undo_answers_the_entry_it_wrote(self, service_class):
        """It is the last entry of the store now, and the screen prepends it"""
        service = MagicMock()
        service_class.return_value = service
        service.undo.return_value = _entry(
            id=901,
            action=AuditAction.REVERTED,
            old_value="Loja Ferro",
            new_value="Loja Antiga",
            can_undo=False,
        )

        response = self.client.post(UNDO_URL)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["entry"],
            {
                "id": 901,
                "action": "reverted",
                "field": "name",
                "oldValue": "Loja Ferro",
                "newValue": "Loja Antiga",
                "userName": "Matheus",
                "createdAt": "2026-03-01T19:30:00",
                "canUndo": False,
            },
        )

    @patch("api.controllers.organizer_audit_controller.AuditsService")
    def test_the_undo_hands_the_entry_of_the_path_to_the_service(self, service_class):
        """The controller maps and delegates, it decides nothing"""
        service = MagicMock()
        service_class.return_value = service
        service.undo.return_value = _entry(id=901, action=AuditAction.REVERTED)

        self.client.post(UNDO_URL)

        self.assertEqual(service.undo.call_args.kwargs, {"entry_id": 900})
        self.assertEqual(service.undo.call_args.args, (ORGANIZER,))

    @patch("api.controllers.organizer_audit_controller.AuditsService")
    def test_an_unknown_entry_answers_404(self, service_class):
        """Somebody else's entry reads as missing, which is all they are owed"""
        service = MagicMock()
        service_class.return_value = service
        service.undo.side_effect = NotFoundException("Audit entry not found.")

        self.assertEqual(self.client.post(UNDO_URL).status_code, 404)

    @patch("api.controllers.organizer_audit_controller.AuditsService")
    def test_an_entry_that_cannot_be_undone_answers_409_with_a_reason(
        self, service_class
    ):
        """The screen writes its own sentence from the reason, not the prose"""
        service = MagicMock()
        service_class.return_value = service
        service.undo.side_effect = ConflictException(
            "Not the last one.", reason="not_the_last_entry"
        )

        response = self.client.post(UNDO_URL)

        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            response.json()["resultData"]["reason"], "not_the_last_entry"
        )

    @patch("api.controllers.organizer_audit_controller.AuditsService")
    def test_a_plan_with_no_room_answers_409_and_names_the_plan(self, service_class):
        """Bringing a store back takes a plan slot, and this says which"""
        service = MagicMock()
        service_class.return_value = service
        service.undo.side_effect = ConflictException(
            "The Normal plan allows 1 active company(ies).",
            reason="company_limit_reached",
            details={"planName": "Normal", "companyLimit": 1},
        )

        response = self.client.post(UNDO_URL)

        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            response.json()["resultData"]["reason"], "company_limit_reached"
        )
        self.assertEqual(
            response.json()["resultData"]["details"],
            {"planName": "Normal", "companyLimit": 1},
        )

    @patch("api.controllers.organizer_audit_controller.AuditsService")
    def test_an_inactive_subscription_answers_403(self, service_class):
        """The same answer the stores screen gives for the same reason"""
        service = MagicMock()
        service_class.return_value = service
        service.undo.side_effect = ForbiddenException("The subscriptions is inactive.")

        self.assertEqual(self.client.post(UNDO_URL).status_code, 403)
