"""Stage rules, their history, the stage messages and an instance's problems, in the
tenant's database (t_0082). The database refuses a second rule with one name for a stage,
a message status it does not know, and any change to a problem or a history line."""

from __future__ import annotations

import builtins
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.workflows.domain.messages import (
    MessageStatus,
    Problem,
    RuleLine,
    StageMessage,
    StageRule,
    channel_of,
    problem_kind_of,
    rule_action_of,
    status_of,
)
from connect.modules.workflows.infrastructure.models import (
    InstanceProblemRow,
    StageMessageRow,
    StageRuleHistoryRow,
    StageRuleRow,
)


def _rule(row: StageRuleRow) -> StageRule:
    return StageRule(
        id=row.id,
        tenant_id=row.tenant_id,
        record_type=row.record_type,
        stage=row.stage,
        channel=channel_of(row.channel),
        name=row.name,
        body=row.body,
        send_automatically=row.send_automatically,
        active=row.active,
        created_at=row.created_at,
        created_by=row.created_by,
        updated_at=row.updated_at,
        updated_by=row.updated_by,
        automatic_by=row.automatic_by,
    )


def _rule_values(rule: StageRule) -> dict[str, Any]:
    return {
        "tenant_id": rule.tenant_id,
        "record_type": rule.record_type,
        "stage": rule.stage,
        "channel": rule.channel,
        "name": rule.name,
        "body": rule.body,
        "send_automatically": rule.send_automatically,
        "active": rule.active,
        "automatic_by": rule.automatic_by,
        "created_at": rule.created_at,
        "created_by": rule.created_by,
        "updated_at": rule.updated_at,
        "updated_by": rule.updated_by,
    }


def _message(row: StageMessageRow) -> StageMessage:
    return StageMessage(
        id=row.id,
        tenant_id=row.tenant_id,
        rule_id=row.rule_id,
        instance_id=row.instance_id,
        record_type=row.record_type,
        record_id=row.record_id,
        from_stage=row.from_stage,
        to_stage=row.to_stage,
        channel=channel_of(row.channel),
        body=row.body,
        status=status_of(row.status),
        automatic=row.automatic,
        prepared_at=row.prepared_at,
        decided_by=row.decided_by,
        decided_at=row.decided_at,
        sent_at=row.sent_at,
        problem=row.problem,
        message_id=row.message_id,
    )


def _message_values(message: StageMessage) -> dict[str, Any]:
    return {
        "tenant_id": message.tenant_id,
        "rule_id": message.rule_id,
        "instance_id": message.instance_id,
        "record_type": message.record_type,
        "record_id": message.record_id,
        "from_stage": message.from_stage,
        "to_stage": message.to_stage,
        "channel": message.channel,
        "body": message.body,
        "status": message.status,
        "automatic": message.automatic,
        "prepared_at": message.prepared_at,
        "decided_by": message.decided_by,
        "decided_at": message.decided_at,
        "sent_at": message.sent_at,
        "problem": message.problem,
        "message_id": message.message_id,
    }


class SqlStageMessageStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def rule(self, tenant_id: UUID, rule_id: UUID) -> StageRule | None:
        row = await self._session.scalar(
            select(StageRuleRow)
            .where(StageRuleRow.id == rule_id, StageRuleRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return _rule(row) if row is not None else None

    async def rules(self, tenant_id: UUID, record_type: str) -> builtins.list[StageRule]:
        where: list[Any] = [StageRuleRow.tenant_id == tenant_id]
        if record_type:
            where.append(StageRuleRow.record_type == record_type)
        rows = await self._session.scalars(
            select(StageRuleRow)
            .where(*where)
            .order_by(StageRuleRow.record_type, StageRuleRow.stage, StageRuleRow.name)
            .execution_options(populate_existing=True)
        )
        return [_rule(row) for row in rows]

    async def rules_for(
        self, tenant_id: UUID, record_type: str, stage: str
    ) -> builtins.list[StageRule]:
        rows = await self._session.scalars(
            select(StageRuleRow)
            .where(
                StageRuleRow.tenant_id == tenant_id,
                StageRuleRow.record_type == record_type,
                StageRuleRow.stage == stage,
                StageRuleRow.active.is_(True),
            )
            .order_by(StageRuleRow.name)
            .execution_options(populate_existing=True)
        )
        return [_rule(row) for row in rows]

    async def add_rule(self, rule: StageRule) -> None:
        self._session.add(StageRuleRow(id=rule.id, **_rule_values(rule)))
        await self._session.flush()

    async def save_rule(self, rule: StageRule) -> None:
        await self._session.execute(
            update(StageRuleRow)
            .where(StageRuleRow.id == rule.id, StageRuleRow.tenant_id == rule.tenant_id)
            .values(**_rule_values(rule))
        )

    async def add_rule_line(self, line: RuleLine) -> None:
        self._session.add(
            StageRuleHistoryRow(
                id=line.id,
                tenant_id=line.tenant_id,
                rule_id=line.rule_id,
                at=line.at,
                action=line.action,
                by_user=line.by_user,
                note=line.note,
            )
        )
        await self._session.flush()

    async def rule_lines(self, tenant_id: UUID, rule_id: UUID) -> builtins.list[RuleLine]:
        rows = await self._session.scalars(
            select(StageRuleHistoryRow)
            .where(
                StageRuleHistoryRow.tenant_id == tenant_id,
                StageRuleHistoryRow.rule_id == rule_id,
            )
            .order_by(StageRuleHistoryRow.at, StageRuleHistoryRow.seq)
        )
        return [
            RuleLine(
                id=row.id,
                tenant_id=row.tenant_id,
                rule_id=row.rule_id,
                at=row.at,
                action=rule_action_of(row.action),
                by_user=row.by_user,
                note=row.note,
            )
            for row in rows
        ]

    async def add_message(self, message: StageMessage) -> None:
        self._session.add(StageMessageRow(id=message.id, **_message_values(message)))
        await self._session.flush()

    async def save_message(self, message: StageMessage) -> None:
        await self._session.execute(
            update(StageMessageRow)
            .where(StageMessageRow.id == message.id, StageMessageRow.tenant_id == message.tenant_id)
            .values(**_message_values(message))
        )

    async def message(
        self, tenant_id: UUID, message_id: UUID, *, lock: bool = False
    ) -> StageMessage | None:
        query = (
            select(StageMessageRow)
            .where(StageMessageRow.id == message_id, StageMessageRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        if lock:
            query = query.with_for_update()
        row = await self._session.scalar(query)
        return _message(row) if row is not None else None

    async def messages(
        self,
        tenant_id: UUID,
        *,
        status: MessageStatus | None,
        record_type: str,
        instance_id: UUID | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[StageMessage], int]:
        where: list[Any] = [StageMessageRow.tenant_id == tenant_id]
        if status is not None:
            where.append(StageMessageRow.status == status)
        if record_type:
            where.append(StageMessageRow.record_type == record_type)
        if instance_id is not None:
            where.append(StageMessageRow.instance_id == instance_id)
        total = await self._session.scalar(
            select(func.count()).select_from(StageMessageRow).where(*where)
        )
        rows = await self._session.scalars(
            select(StageMessageRow)
            .where(*where)
            .order_by(StageMessageRow.prepared_at.desc(), StageMessageRow.id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return [_message(row) for row in rows], int(total or 0)

    async def queued(self, tenant_id: UUID, limit: int) -> builtins.list[StageMessage]:
        rows = await self._session.scalars(
            select(StageMessageRow)
            .where(StageMessageRow.tenant_id == tenant_id, StageMessageRow.status == "queued")
            .order_by(StageMessageRow.prepared_at, StageMessageRow.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )
        return [_message(row) for row in rows]

    async def add_problem(self, problem: Problem) -> None:
        self._session.add(
            InstanceProblemRow(
                id=problem.id,
                tenant_id=problem.tenant_id,
                instance_id=problem.instance_id,
                at=problem.at,
                kind=problem.kind,
                detail=problem.detail,
            )
        )
        await self._session.flush()

    async def problems(self, tenant_id: UUID, instance_id: UUID) -> builtins.list[Problem]:
        rows = await self._session.scalars(
            select(InstanceProblemRow)
            .where(
                InstanceProblemRow.tenant_id == tenant_id,
                InstanceProblemRow.instance_id == instance_id,
            )
            .order_by(InstanceProblemRow.at.desc(), InstanceProblemRow.seq.desc())
            .limit(200)
        )
        return [
            Problem(
                id=row.id,
                tenant_id=row.tenant_id,
                instance_id=row.instance_id,
                at=row.at,
                kind=problem_kind_of(row.kind),
                detail=row.detail,
            )
            for row in rows
        ]
