"""An opportunity's and a CRM task's plain stored details (the old forms' extra fields).

Every call goes through the opportunity or the account's task the person may see, so team
scope (C9) holds as on the rest of the CRM. A task's opportunity must be one of the same
account's.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from typing import Protocol
from uuid import UUID

from connect.modules.crm.application.opportunities import CrmOpportunities
from connect.modules.crm.application.service import CrmService
from connect.modules.crm.domain.details import (
    OpportunityDetails,
    TaskDetails,
    clean_opportunity_details,
    clean_task_details,
)
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow


class DetailStore(Protocol):
    async def opportunity_details(
        self, tenant_id: UUID, opportunity_id: UUID
    ) -> OpportunityDetails: ...

    async def save_opportunity_details(
        self, tenant_id: UUID, opportunity_id: UUID, details: OpportunityDetails
    ) -> None: ...

    async def task_details(self, tenant_id: UUID, task_id: UUID) -> TaskDetails | None: ...

    async def save_task_details(self, details: TaskDetails) -> None: ...

    async def opportunity_tasks(self, tenant_id: UUID, opportunity_id: UUID) -> list[UUID]: ...


class CrmDetails:
    def __init__(
        self,
        store: DetailStore,
        crm: CrmService,
        opportunities: CrmOpportunities,
        *,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._store = store
        self._crm = crm
        self._opportunities = opportunities
        self._now = now

    # ---- opportunity -------------------------------------------------------------------

    async def opportunity_details(
        self, tenant_id: UUID, opportunity_id: UUID
    ) -> OpportunityDetails:
        await self._opportunities.opportunity(tenant_id, opportunity_id)
        return await self._store.opportunity_details(tenant_id, opportunity_id)

    async def save_opportunity_details(
        self, tenant_id: UUID, opportunity_id: UUID, form: OpportunityDetails
    ) -> OpportunityDetails:
        found = await self._opportunities.opportunity(tenant_id, opportunity_id)
        if found.closed_at is not None:
            raise ConflictError("the opportunity is closed; open it again first")
        cleaned = clean_opportunity_details(form)
        await self._store.save_opportunity_details(tenant_id, opportunity_id, cleaned)
        return cleaned

    async def opportunity_tasks(self, tenant_id: UUID, opportunity_id: UUID) -> list[UUID]:
        """The CRM tasks said to be for the opportunity."""
        await self._opportunities.opportunity(tenant_id, opportunity_id)
        return await self._store.opportunity_tasks(tenant_id, opportunity_id)

    # ---- task --------------------------------------------------------------------------

    async def _task(self, tenant_id: UUID, by: UUID, account_id: UUID, task_id: UUID) -> None:
        tasks = await self._crm.tasks(tenant_id, by, account_id)
        if all(task.id != task_id for task in tasks):
            raise NotFoundError("that task is not on this account")

    async def task_details(
        self, tenant_id: UUID, by: UUID, account_id: UUID, task_id: UUID
    ) -> TaskDetails:
        await self._task(tenant_id, by, account_id, task_id)
        found = await self._store.task_details(tenant_id, task_id)
        return found or TaskDetails(task_id=task_id, tenant_id=tenant_id, account_id=account_id)

    async def save_task_details(self, tenant_id: UUID, by: UUID, form: TaskDetails) -> TaskDetails:
        await self._task(tenant_id, by, form.account_id, form.task_id)
        if form.opportunity_id is not None:
            opportunity = await self._opportunities.opportunity(tenant_id, form.opportunity_id)
            if opportunity.account_id != form.account_id:
                raise ValidationError("choose one of this referral source's opportunities")
        cleaned = replace(
            clean_task_details(form), tenant_id=tenant_id, updated_at=self._now(), updated_by=by
        )
        await self._store.save_task_details(cleaned)
        return cleaned
