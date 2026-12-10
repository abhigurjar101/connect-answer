"""Intake's browser agents and their runs on the tenant's database (t_0053).

An agent's definition is business data about a website and is kept plain. What a run read
into named outputs may be patient data, so it is sealed with the organization's data key,
like every other patient value Intake keeps. The run's plain columns hold no page text and
no inputs.
"""

from __future__ import annotations

import builtins
import json
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID

from sqlalchemy import Boolean, DateTime, Integer, LargeBinary, Text, Uuid, delete, select
from sqlalchemy.dialects.postgresql import JSONB, distinct_on
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from connect.modules.intake.domain.browser_agents import (
    AGENT_STATUSES,
    PURPOSES,
    TARGET_SYSTEMS,
    AgentRun,
    AgentStatus,
    AgentVersion,
    Purpose,
    RunOutcome,
    RunOutputs,
    RunSettings,
    TargetSystem,
    Trigger,
    agent_json,
    steps_of,
)
from connect.platform.persistence.base import Base
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import place

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class IntakeBrowserAgentRow(Base):
    __tablename__ = "intake_browser_agents"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    agent_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    system: Mapped[str] = mapped_column(Text, nullable=False)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
    writes_data: Mapped[bool] = mapped_column(Boolean, nullable=False)
    placeholder: Mapped[bool] = mapped_column(Boolean, nullable=False)
    template: Mapped[str] = mapped_column(Text, nullable=False)
    definition: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    approved_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class IntakeBrowserRunRow(Base):
    __tablename__ = "intake_browser_runs"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    agent_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    agent_name: Mapped[str] = mapped_column(Text, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    trigger: Mapped[str] = mapped_column(Text, nullable=False)
    case_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    user_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    started_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    outcome: Mapped[str] = mapped_column(Text, nullable=False)
    failed_step: Mapped[str] = mapped_column(Text, nullable=False)
    failed_key: Mapped[str] = mapped_column(Text, nullable=False)
    problem: Mapped[str] = mapped_column(Text, nullable=False)
    screenshots: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    steps_done: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    outputs_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)


class IntakeBrowserSettingsRow(Base):
    __tablename__ = "intake_browser_settings"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    retention_days: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


def _pick[T: str](value: str, options: tuple[T, ...], default: T) -> T:
    return next((option for option in options if option == value), default)


def _strings(raw: object) -> tuple[str, ...]:
    if not isinstance(raw, list):
        return ()
    return tuple(str(item) for item in cast(list[object], raw))


def _version(row: IntakeBrowserAgentRow) -> AgentVersion:
    body: Mapping[str, Any] = row.definition
    page_map_raw = body.get("page_map")
    page_map = (
        {str(k): str(v) for k, v in cast(Mapping[object, object], page_map_raw).items()}
        if isinstance(page_map_raw, dict)
        else {}
    )
    status: AgentStatus = _pick(row.status, AGENT_STATUSES, "draft")
    system: TargetSystem = _pick(row.system, TARGET_SYSTEMS, "other")
    purpose: Purpose = _pick(row.purpose, PURPOSES, "custom")
    return AgentVersion(
        id=row.id,
        tenant_id=row.tenant_id,
        agent_id=row.agent_id,
        version=row.version,
        name=row.name,
        system=system,
        purpose=purpose,
        allowed_hosts=_strings(body.get("allowed_hosts")),
        start_url=str(body.get("start_url") or ""),
        page_map=page_map,
        sign_in=steps_of(body.get("sign_in"), "the sign-in steps"),
        steps=steps_of(body.get("steps"), "the task steps"),
        row_steps=steps_of(body.get("row_steps"), "the row steps"),
        inputs=_strings(body.get("inputs")),
        status=status,
        enabled=row.enabled,
        placeholder=row.placeholder,
        description=str(body.get("description") or ""),
        template=row.template,
        created_by=row.created_by,
        created_at=row.created_at,
        approved_by=row.approved_by,
        approved_at=row.approved_at,
        updated_at=row.updated_at,
    )


_TRIGGERS: tuple[Trigger, ...] = ("case_step", "person", "test", "login_test")
_OUTCOMES: tuple[RunOutcome, ...] = ("done", "failed", "not_connected", "unknown")


def _run(row: IntakeBrowserRunRow) -> AgentRun:
    return AgentRun(
        id=row.id,
        tenant_id=row.tenant_id,
        agent_id=row.agent_id,
        agent_name=row.agent_name,
        version=row.version,
        trigger=_pick(row.trigger, _TRIGGERS, "person"),
        started_at=row.started_at,
        duration_ms=row.duration_ms,
        outcome=_pick(row.outcome, _OUTCOMES, "failed"),
        failed_step=row.failed_step,
        failed_key=row.failed_key,
        problem=row.problem,
        case_id=row.case_id,
        user_id=row.user_id,
        screenshots=_strings(row.screenshots),
        steps_done=_strings(row.steps_done),
    )


class SqlBrowserAgents:
    """`BrowserAgentStore` on the tenant's session. The caller commits."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def agent_versions(
        self, tenant_id: UUID, agent_id: UUID | None = None
    ) -> builtins.list[AgentVersion]:
        query = select(IntakeBrowserAgentRow).where(IntakeBrowserAgentRow.tenant_id == tenant_id)
        if agent_id is not None:
            query = query.where(IntakeBrowserAgentRow.agent_id == agent_id)
        rows = await self._session.scalars(
            query.order_by(IntakeBrowserAgentRow.agent_id, IntakeBrowserAgentRow.version)
        )
        return [_version(row) for row in rows]

    async def save_agent_version(self, version: AgentVersion) -> None:
        now = version.updated_at or version.created_at
        assert now is not None
        row = await self._session.get(IntakeBrowserAgentRow, version.id)
        if row is None:
            row = IntakeBrowserAgentRow(id=version.id)
            self._session.add(row)
        row.tenant_id = version.tenant_id
        row.agent_id = version.agent_id
        row.version = version.version
        row.name = version.name
        row.system = version.system
        row.purpose = version.purpose
        row.status = version.status
        row.enabled = version.enabled
        row.writes_data = version.writes_data
        row.placeholder = version.placeholder
        row.template = version.template
        row.definition = agent_json(version)
        row.created_by = version.created_by
        row.created_at = version.created_at or now
        row.approved_by = version.approved_by
        row.approved_at = version.approved_at
        row.updated_at = now
        # One at a time, in the order given: retiring the old approved version reaches the
        # database before the new one is approved (one approved version per agent).
        await self._session.flush()

    async def add_agent_run(self, run: AgentRun, outputs: RunOutputs) -> None:
        sealed: bytes | None = None
        if outputs.values or outputs.rows:
            cipher = await field_cipher(self._session)
            sealed = cipher.seal(
                json.dumps(
                    {
                        "values": dict(outputs.values),
                        "rows": [dict(row) for row in outputs.rows],
                    }
                ),
                place("intake_browser_runs", "outputs", run.id),
            )
        self._session.add(
            IntakeBrowserRunRow(
                id=run.id,
                tenant_id=run.tenant_id,
                agent_id=run.agent_id,
                agent_name=run.agent_name,
                version=run.version,
                trigger=run.trigger,
                case_id=run.case_id,
                user_id=run.user_id,
                started_at=run.started_at,
                duration_ms=run.duration_ms,
                outcome=run.outcome,
                failed_step=run.failed_step,
                failed_key=run.failed_key,
                problem=run.problem,
                screenshots=list(run.screenshots),
                steps_done=list(run.steps_done),
                outputs_sealed=sealed,
            )
        )
        await self._session.flush()

    async def agent_runs(
        self, tenant_id: UUID, agent_id: UUID, *, limit: int
    ) -> builtins.list[AgentRun]:
        rows = await self._session.scalars(
            select(IntakeBrowserRunRow)
            .where(
                IntakeBrowserRunRow.tenant_id == tenant_id,
                IntakeBrowserRunRow.agent_id == agent_id,
            )
            .order_by(IntakeBrowserRunRow.started_at.desc())
            .limit(limit)
        )
        return [_run(row) for row in rows]

    async def last_agent_runs(self, tenant_id: UUID) -> dict[UUID, AgentRun]:
        rows = await self._session.scalars(
            select(IntakeBrowserRunRow)
            .ext(distinct_on(IntakeBrowserRunRow.agent_id))
            .where(IntakeBrowserRunRow.tenant_id == tenant_id)
            .order_by(IntakeBrowserRunRow.agent_id, IntakeBrowserRunRow.started_at.desc())
        )
        return {row.agent_id: _run(row) for row in rows}

    async def agent_run(self, tenant_id: UUID, run_id: UUID) -> AgentRun | None:
        row = await self._session.get(IntakeBrowserRunRow, run_id)
        return _run(row) if row is not None and row.tenant_id == tenant_id else None

    async def agent_run_outputs(self, tenant_id: UUID, run_id: UUID) -> RunOutputs | None:
        row = await self._session.get(IntakeBrowserRunRow, run_id)
        if row is None or row.tenant_id != tenant_id:
            return None
        if row.outputs_sealed is None:
            return RunOutputs()
        cipher = await field_cipher(self._session)
        found = json.loads(
            cipher.open(row.outputs_sealed, place("intake_browser_runs", "outputs", row.id))
        )
        data = cast(dict[str, Any], found) if isinstance(found, dict) else {}
        values_raw = data.get("values")
        rows_raw = data.get("rows")
        values = (
            {str(k): str(v) for k, v in cast(dict[object, object], values_raw).items()}
            if isinstance(values_raw, dict)
            else {}
        )
        rows: builtins.list[dict[str, str]] = []
        if isinstance(rows_raw, list):
            for item in cast(builtins.list[object], rows_raw):
                if isinstance(item, dict):
                    rows.append(
                        {str(k): str(v) for k, v in cast(dict[object, object], item).items()}
                    )
        return RunOutputs(values=values, rows=tuple(rows))

    async def run_settings(self, tenant_id: UUID) -> RunSettings:
        row = await self._session.get(IntakeBrowserSettingsRow, tenant_id)
        return RunSettings(row.retention_days) if row is not None else RunSettings()

    async def save_run_settings(self, tenant_id: UUID, settings: RunSettings, by: UUID) -> None:
        row = await self._session.get(IntakeBrowserSettingsRow, tenant_id)
        if row is None:
            row = IntakeBrowserSettingsRow(tenant_id=tenant_id)
            self._session.add(row)
        row.retention_days = settings.retention_days
        row.updated_by = by
        row.updated_at = datetime.now(UTC)
        await self._session.flush()

    async def drop_runs_before(
        self, tenant_id: UUID, before: datetime
    ) -> tuple[int, builtins.list[str]]:
        rows = (
            await self._session.scalars(
                select(IntakeBrowserRunRow).where(
                    IntakeBrowserRunRow.tenant_id == tenant_id,
                    IntakeBrowserRunRow.started_at < before,
                )
            )
        ).all()
        keys = [key for row in rows for key in _strings(row.screenshots)]
        await self._session.execute(
            delete(IntakeBrowserRunRow).where(
                IntakeBrowserRunRow.tenant_id == tenant_id,
                IntakeBrowserRunRow.started_at < before,
            )
        )
        return len(rows), keys
