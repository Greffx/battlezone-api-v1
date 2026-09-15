"""
@module: plan service class
"""

import logging
from typing import Optional

from application.domain.models.plan import Plan
from infrastructure.repositories.plans_repository import PlansRepository
from utils.exceptions.common_exceptions import ConflictException, NotFoundException

logger = logging.getLogger(__name__)


class PlansService:
    """Plan service class"""

    def __init__(self, repo: Optional[PlansRepository] = None):
        self._repo = repo or PlansRepository()

    def list_active(self) -> list[Plan]:
        """List the plans an organizer can choose today

        Returns:
            list[Plan]: active plans, cheapest first
        """
        return self._repo.list_active()

    def get_available(self, plan_id: int) -> Plan:
        """Get a plan that can be chosen right now

        Args:
            plan_id (int): plan id
        Returns:
            Plan: the plan
        Raises:
            NotFoundException: no plan has that id
            ConflictException: the plan exists but is no longer offered
        """
        plan = self._repo.get_by_id(plan_id=plan_id)

        if not plan:
            raise NotFoundException("Plan not found.")

        if not plan.active:
            raise ConflictException("This plan is no longer available.")

        return plan

    def get_default(self) -> Plan:
        """Get the plan used when an organizer does not choose one

        Returns:
            Plan: the cheapest active plan
        Raises:
            NotFoundException: no plan is active
        """
        plan = self._repo.get_default()

        if not plan:
            logger.error("No active plan is available to assign.")
            raise NotFoundException("No active plan is available.")

        return plan
