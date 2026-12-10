"""An opportunity's details (`crm_opportunities.details`) and a CRM task's details
(`crm_task_details`) in the tenant's database (t_0086)."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.crm.domain.details import (
    OpportunityDetails,
    TaskDetails,
    opportunity_details_of,
)


class SqlDetailStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def opportunity_details(
        self, tenant_id: UUID, opportunity_id: UUID
    ) -> OpportunityDetails:
        found = (
            await self._session.execute(
                text(
                    "SELECT details FROM crm_opportunities WHERE tenant_id = :tenant AND id = :id"
                ),
                {"tenant": tenant_id, "id": opportunity_id},
            )
        ).scalar_one_or_none()
        stored: Any = json.loads(found) if isinstance(found, str) else found
        return opportunity_details_of(stored if isinstance(stored, dict) else None)

    async def save_opportunity_details(
        self, tenant_id: UUID, opportunity_id: UUID, details: OpportunityDetails
    ) -> None:
        await self._session.execute(
            text(
                "UPDATE crm_opportunities SET details = CAST(:details AS jsonb) "
                "WHERE tenant_id = :tenant AND id = :id"
            ),
            {"tenant": tenant_id, "id": opportunity_id, "details": json.dumps(details.stored())},
        )

    async def task_details(self, tenant_id: UUID, task_id: UUID) -> TaskDetails | None:
        row = (
            (
                await self._session.execute(
                    text(
                        "SELECT task_id, tenant_id, account_id, opportunity_id, start_on, "
                        "description, updated_at, updated_by FROM crm_task_details "
                        "WHERE tenant_id = :tenant AND task_id = :task"
                    ),
                    {"tenant": tenant_id, "task": task_id},
                )
            )
            .mappings()
            .first()
        )
        if row is None:
            return None
        return TaskDetails(
            task_id=row["task_id"],
            tenant_id=row["tenant_id"],
            account_id=row["account_id"],
            opportunity_id=row["opportunity_id"],
            start_on=row["start_on"],
            description=row["description"],
            updated_at=row["updated_at"],
            updated_by=row["updated_by"],
        )

    async def save_task_details(self, details: TaskDetails) -> None:
        await self._session.execute(
            text(
                "INSERT INTO crm_task_details (task_id, tenant_id, account_id, opportunity_id, "
                "start_on, description, updated_at, updated_by) VALUES (:task, :tenant, "
                ":account, :opportunity, :start_on, :description, :at, :by) "
                "ON CONFLICT (task_id) DO UPDATE SET opportunity_id = EXCLUDED.opportunity_id, "
                "start_on = EXCLUDED.start_on, description = EXCLUDED.description, "
                "updated_at = EXCLUDED.updated_at, updated_by = EXCLUDED.updated_by "
                "WHERE crm_task_details.tenant_id = EXCLUDED.tenant_id"
            ),
            {
                "task": details.task_id,
                "tenant": details.tenant_id,
                "account": details.account_id,
                "opportunity": details.opportunity_id,
                "start_on": details.start_on,
                "description": details.description,
                "at": details.updated_at,
                "by": details.updated_by,
            },
        )

    async def opportunity_tasks(self, tenant_id: UUID, opportunity_id: UUID) -> list[UUID]:
        result = await self._session.execute(
            text(
                "SELECT task_id FROM crm_task_details "
                "WHERE tenant_id = :tenant AND opportunity_id = :opportunity ORDER BY task_id"
            ),
            {"tenant": tenant_id, "opportunity": opportunity_id},
        )
        return [row[0] for row in result.all()]
