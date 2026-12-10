"""Opportunities, their stages and history, task comments, check-ins and map positions in
the tenant's database (t_0082). A task comment's text is sealed like the other free text.
History, comments and check-ins are only added (`crm_kept`)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any, cast
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.crm.application.opportunity_ports import OpportunityQuery
from connect.modules.crm.domain.opportunities import (
    Approval,
    BusinessType,
    CheckIn,
    LeadSource,
    Opportunity,
    OpportunityChange,
    Place,
    Stage,
    StageOutcome,
    TaskComment,
)
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import place as sealed_at

_COMMENTS = "crm_task_comments"
_COLUMNS = (
    "id, tenant_id, account_id, name, stage, created_at, updated_at, owner_user_id, "
    "lead_source, business_type, probability, amount, expected_close, next_step, "
    "competitors, products, approval, submitted_by, submitted_at, decided_by, decided_at, "
    "decision_reason, closed_at, created_by"
)


def _opportunity(row: Mapping[str, Any]) -> Opportunity:
    return Opportunity(
        id=row["id"],
        tenant_id=row["tenant_id"],
        account_id=row["account_id"],
        name=row["name"],
        stage=row["stage"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        owner_user_id=row["owner_user_id"],
        lead_source=cast(LeadSource, row["lead_source"]),
        business_type=cast(BusinessType, row["business_type"]),
        probability=row["probability"],
        amount=Decimal(row["amount"]),
        expected_close=row["expected_close"],
        next_step=row["next_step"],
        competitors=tuple(row["competitors"] or ()),
        products=tuple(row["products"] or ()),
        approval=cast(Approval, row["approval"]),
        submitted_by=row["submitted_by"],
        submitted_at=row["submitted_at"],
        decided_by=row["decided_by"],
        decided_at=row["decided_at"],
        decision_reason=row["decision_reason"],
        closed_at=row["closed_at"],
        created_by=row["created_by"],
    )


def _values(opportunity: Opportunity) -> dict[str, Any]:
    return {
        "id": opportunity.id,
        "tenant_id": opportunity.tenant_id,
        "account_id": opportunity.account_id,
        "name": opportunity.name,
        "stage": opportunity.stage,
        "created_at": opportunity.created_at,
        "updated_at": opportunity.updated_at,
        "owner_user_id": opportunity.owner_user_id,
        "lead_source": opportunity.lead_source,
        "business_type": opportunity.business_type,
        "probability": opportunity.probability,
        "amount": opportunity.amount,
        "expected_close": opportunity.expected_close,
        "next_step": opportunity.next_step,
        "competitors": list(opportunity.competitors),
        "products": list(opportunity.products),
        "approval": opportunity.approval,
        "submitted_by": opportunity.submitted_by,
        "submitted_at": opportunity.submitted_at,
        "decided_by": opportunity.decided_by,
        "decided_at": opportunity.decided_at,
        "decision_reason": opportunity.decision_reason,
        "closed_at": opportunity.closed_at,
        "created_by": opportunity.created_by,
    }


class SqlOpportunityStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _rows(self, sql: str, **params: Any) -> list[Mapping[str, Any]]:
        result = await self._session.execute(text(sql), params)
        return [dict(row) for row in result.mappings().all()]

    # ---- stages -----------------------------------------------------------------------

    async def stages(self, tenant_id: UUID) -> tuple[Stage, ...]:
        rows = await self._rows(
            "SELECT key, label, outcome, probability, position FROM crm_opportunity_stages "
            "WHERE tenant_id = :tenant ORDER BY position, key",
            tenant=tenant_id,
        )
        return tuple(
            Stage(
                key=row["key"],
                label=row["label"],
                outcome=cast(StageOutcome, row["outcome"]),
                probability=row["probability"],
                position=row["position"],
            )
            for row in rows
        )

    async def save_stages(self, tenant_id: UUID, stages: Sequence[Stage]) -> None:
        await self._session.execute(
            text("DELETE FROM crm_opportunity_stages WHERE tenant_id = :tenant"),
            {"tenant": tenant_id},
        )
        for stage in stages:
            await self._session.execute(
                text(
                    "INSERT INTO crm_opportunity_stages "
                    "(tenant_id, key, label, outcome, probability, position) "
                    "VALUES (:tenant, :key, :label, :outcome, :probability, :position)"
                ),
                {
                    "tenant": tenant_id,
                    "key": stage.key,
                    "label": stage.label,
                    "outcome": stage.outcome,
                    "probability": stage.probability,
                    "position": stage.position,
                },
            )

    # ---- opportunities ----------------------------------------------------------------

    async def opportunities(
        self, tenant_id: UUID, query: OpportunityQuery
    ) -> tuple[list[Opportunity], int]:
        where = ["tenant_id = :tenant"]
        params: dict[str, Any] = {"tenant": tenant_id}
        if query.account_id is not None:
            where.append("account_id = :account")
            params["account"] = query.account_id
        if query.stage:
            where.append("stage = :stage")
            params["stage"] = query.stage
        if query.approval is not None:
            where.append("approval = :approval")
            params["approval"] = query.approval
        if query.open_only:
            where.append("closed_at IS NULL")
        if query.owners is not None:
            where.append("owner_user_id = ANY(:owners)")
            params["owners"] = list(query.owners)
        if query.q:
            where.append("(name ILIKE :q OR next_step ILIKE :q)")
            params["q"] = f"%{query.q}%"
        clause = " AND ".join(where)
        total = (
            await self._session.execute(
                text(f"SELECT count(*) FROM crm_opportunities WHERE {clause}"), params
            )
        ).scalar_one()
        rows = await self._rows(
            f"SELECT {_COLUMNS} FROM crm_opportunities WHERE {clause} "
            "ORDER BY updated_at DESC, id LIMIT :limit OFFSET :offset",
            **params,
            limit=query.limit,
            offset=query.offset,
        )
        return [_opportunity(row) for row in rows], int(total)

    async def get(self, tenant_id: UUID, opportunity_id: UUID) -> Opportunity | None:
        rows = await self._rows(
            f"SELECT {_COLUMNS} FROM crm_opportunities WHERE tenant_id = :tenant AND id = :id",
            tenant=tenant_id,
            id=opportunity_id,
        )
        return _opportunity(rows[0]) if rows else None

    async def lock(self, tenant_id: UUID, opportunity_id: UUID) -> Opportunity | None:
        rows = await self._rows(
            f"SELECT {_COLUMNS} FROM crm_opportunities WHERE tenant_id = :tenant AND id = :id "
            "FOR UPDATE",
            tenant=tenant_id,
            id=opportunity_id,
        )
        return _opportunity(rows[0]) if rows else None

    async def add(self, opportunity: Opportunity) -> None:
        values = _values(opportunity)
        names = ", ".join(values)
        marks = ", ".join(f":{name}" for name in values)
        await self._session.execute(
            text(f"INSERT INTO crm_opportunities ({names}) VALUES ({marks})"), values
        )

    async def save(self, opportunity: Opportunity) -> None:
        values = _values(opportunity)
        sets = ", ".join(
            f"{name} = :{name}" for name in values if name not in ("id", "tenant_id", "created_at")
        )
        await self._session.execute(
            text(f"UPDATE crm_opportunities SET {sets} WHERE tenant_id = :tenant_id AND id = :id"),
            values,
        )

    async def add_change(self, change: OpportunityChange) -> None:
        await self._session.execute(
            text(
                "INSERT INTO crm_opportunity_changes (id, tenant_id, opportunity_id, at, by, "
                "action, fields, from_stage, to_stage, reason) VALUES (:id, :tenant, :opp, :at, "
                ":by, :action, :fields, :from_stage, :to_stage, :reason)"
            ),
            {
                "id": change.id,
                "tenant": change.tenant_id,
                "opp": change.opportunity_id,
                "at": change.at,
                "by": change.by,
                "action": change.action,
                "fields": list(change.fields),
                "from_stage": change.from_stage,
                "to_stage": change.to_stage,
                "reason": change.reason,
            },
        )

    async def changes(self, tenant_id: UUID, opportunity_id: UUID) -> list[OpportunityChange]:
        rows = await self._rows(
            "SELECT id, tenant_id, opportunity_id, at, by, action, fields, from_stage, "
            "to_stage, reason FROM crm_opportunity_changes WHERE tenant_id = :tenant AND "
            "opportunity_id = :opp ORDER BY at DESC, id",
            tenant=tenant_id,
            opp=opportunity_id,
        )
        return [
            OpportunityChange(
                id=row["id"],
                tenant_id=row["tenant_id"],
                opportunity_id=row["opportunity_id"],
                at=row["at"],
                by=row["by"],
                action=row["action"],
                fields=tuple(row["fields"] or ()),
                from_stage=row["from_stage"],
                to_stage=row["to_stage"],
                reason=row["reason"],
            )
            for row in rows
        ]

    # ---- task comments ----------------------------------------------------------------

    async def add_comment(self, comment: TaskComment) -> None:
        cipher = await field_cipher(self._session)
        await self._session.execute(
            text(
                "INSERT INTO crm_task_comments (id, tenant_id, task_id, account_id, text_sealed, "
                "by, at) VALUES (:id, :tenant, :task, :account, :sealed, :by, :at)"
            ),
            {
                "id": comment.id,
                "tenant": comment.tenant_id,
                "task": comment.task_id,
                "account": comment.account_id,
                "sealed": cipher.seal(comment.text, sealed_at(_COMMENTS, "text", comment.id)),
                "by": comment.by,
                "at": comment.at,
            },
        )

    async def comments(self, tenant_id: UUID, task_id: UUID) -> list[TaskComment]:
        cipher = await field_cipher(self._session)
        rows = await self._rows(
            "SELECT id, tenant_id, task_id, account_id, text_sealed, by, at FROM "
            "crm_task_comments WHERE tenant_id = :tenant AND task_id = :task ORDER BY at, id",
            tenant=tenant_id,
            task=task_id,
        )
        return [
            TaskComment(
                id=row["id"],
                tenant_id=row["tenant_id"],
                task_id=row["task_id"],
                account_id=row["account_id"],
                text=cipher.open(
                    bytes(row["text_sealed"]), sealed_at(_COMMENTS, "text", row["id"])
                ),
                by=row["by"],
                at=row["at"],
            )
            for row in rows
        ]

    # ---- check-ins and the map --------------------------------------------------------

    async def add_check_in(self, check_in: CheckIn) -> None:
        await self._session.execute(
            text(
                "INSERT INTO crm_check_ins (id, tenant_id, plan_id, stop_id, latitude, longitude, "
                "accuracy_m, at, by) VALUES (:id, :tenant, :plan, :stop, :lat, :lon, :acc, :at, "
                ":by)"
            ),
            {
                "id": check_in.id,
                "tenant": check_in.tenant_id,
                "plan": check_in.plan_id,
                "stop": check_in.stop_id,
                "lat": check_in.latitude,
                "lon": check_in.longitude,
                "acc": check_in.accuracy_m,
                "at": check_in.at,
                "by": check_in.by,
            },
        )

    async def check_ins(self, tenant_id: UUID, plan_id: UUID) -> list[CheckIn]:
        rows = await self._rows(
            "SELECT id, tenant_id, plan_id, stop_id, latitude, longitude, accuracy_m, at, by "
            "FROM crm_check_ins WHERE tenant_id = :tenant AND plan_id = :plan ORDER BY at, id",
            tenant=tenant_id,
            plan=plan_id,
        )
        return [
            CheckIn(
                id=row["id"],
                tenant_id=row["tenant_id"],
                plan_id=row["plan_id"],
                stop_id=row["stop_id"],
                latitude=row["latitude"],
                longitude=row["longitude"],
                accuracy_m=row["accuracy_m"],
                at=row["at"],
                by=row["by"],
            )
            for row in rows
        ]

    async def place(self, tenant_id: UUID, account_id: UUID) -> Place | None:
        found = await self.places(tenant_id, [account_id])
        return found[0] if found else None

    async def save_place(self, place: Place) -> None:
        await self._session.execute(
            text(
                "INSERT INTO crm_account_places (tenant_id, account_id, latitude, longitude, "
                "label, at) VALUES (:tenant, :account, :lat, :lon, :label, :at) ON CONFLICT "
                "(tenant_id, account_id) DO UPDATE SET latitude = EXCLUDED.latitude, "
                "longitude = EXCLUDED.longitude, label = EXCLUDED.label, at = EXCLUDED.at"
            ),
            {
                "tenant": place.tenant_id,
                "account": place.account_id,
                "lat": place.latitude,
                "lon": place.longitude,
                "label": place.label,
                "at": place.at,
            },
        )

    async def places(self, tenant_id: UUID, account_ids: Sequence[UUID]) -> list[Place]:
        if not account_ids:
            return []
        rows = await self._rows(
            "SELECT tenant_id, account_id, latitude, longitude, label, at FROM "
            "crm_account_places WHERE tenant_id = :tenant AND account_id = ANY(:ids)",
            tenant=tenant_id,
            ids=list(account_ids),
        )
        return [
            Place(
                tenant_id=row["tenant_id"],
                account_id=row["account_id"],
                latitude=row["latitude"],
                longitude=row["longitude"],
                label=row["label"],
                at=row["at"],
            )
            for row in rows
        ]
