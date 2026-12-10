"""The AI agents' proposals in the organization's own database (t_0082). The words and
what they were drawn from (citations, options, the person's request) are sealed with the
organization's field key: they may name a patient's health."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, cast
from uuid import UUID

from sqlalchemy import DateTime, LargeBinary, Text, Uuid, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from connect.ai.agents.domain import (
    AgentKey,
    Option,
    Proposal,
    Status,
    agent_of,
    status_of,
)
from connect.ai.copilot.domain import Citation
from connect.platform.persistence.base import Base
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import FieldCipher, place

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)
_TABLE = "ai_agent_proposals"


class ProposalRow(Base):
    __tablename__ = _TABLE

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    agent: Mapped[str] = mapped_column(Text, nullable=False)
    record_type: Mapped[str] = mapped_column(Text, nullable=False)
    record_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    body_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    details_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    model: Mapped[str] = mapped_column(Text, nullable=False, default="")
    asked_by: Mapped[UUID] = mapped_column(_ID, nullable=False)
    asked_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    decided_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    choice: Mapped[str] = mapped_column(Text, nullable=False, default="")
    outcome_type: Mapped[str] = mapped_column(Text, nullable=False, default="")
    outcome_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    problem: Mapped[str] = mapped_column(Text, nullable=False, default="")


def _details(proposal: Proposal) -> str:
    return json.dumps(
        {
            "citations": [[c.record_type, c.record_id, c.label] for c in proposal.citations],
            "options": [[o.key, o.label, o.detail] for o in proposal.options],
            "instructions": proposal.instructions,
        }
    )


def _of(row: ProposalRow, cipher: FieldCipher) -> Proposal:
    details = cast(
        dict[str, Any],
        json.loads(cipher.open(bytes(row.details_sealed), place(_TABLE, "details", row.id))),
    )
    citations = cast(list[list[str]], details.get("citations") or [])
    options = cast(list[list[str]], details.get("options") or [])
    return Proposal(
        id=row.id,
        tenant_id=row.tenant_id,
        agent=agent_of(row.agent),
        record_type=row.record_type,
        record_id=row.record_id,
        status=status_of(row.status),
        title=row.title,
        body=cipher.open(bytes(row.body_sealed), place(_TABLE, "body", row.id)),
        citations=tuple(Citation(c[0], c[1], c[2]) for c in citations),
        options=tuple(Option(o[0], o[1], o[2]) for o in options),
        instructions=str(details.get("instructions") or ""),
        asked_by=row.asked_by,
        asked_at=row.asked_at,
        model=row.model,
        decided_by=row.decided_by,
        decided_at=row.decided_at,
        choice=row.choice,
        outcome_type=row.outcome_type,
        outcome_id=row.outcome_id,
        problem=row.problem,
    )


def _values(proposal: Proposal, cipher: FieldCipher) -> dict[str, Any]:
    return {
        "tenant_id": proposal.tenant_id,
        "agent": proposal.agent,
        "record_type": proposal.record_type,
        "record_id": proposal.record_id,
        "status": proposal.status,
        "title": proposal.title,
        "body_sealed": cipher.seal(proposal.body, place(_TABLE, "body", proposal.id)),
        "details_sealed": cipher.seal(_details(proposal), place(_TABLE, "details", proposal.id)),
        "model": proposal.model,
        "asked_by": proposal.asked_by,
        "asked_at": proposal.asked_at,
        "decided_by": proposal.decided_by,
        "decided_at": proposal.decided_at,
        "choice": proposal.choice,
        "outcome_type": proposal.outcome_type,
        "outcome_id": proposal.outcome_id,
        "problem": proposal.problem,
    }


class SqlProposalStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, proposal: Proposal) -> None:
        cipher = await field_cipher(self._session)
        self._session.add(ProposalRow(id=proposal.id, **_values(proposal, cipher)))
        await self._session.flush()

    async def save(self, proposal: Proposal) -> None:
        cipher = await field_cipher(self._session)
        await self._session.execute(
            update(ProposalRow)
            .where(ProposalRow.id == proposal.id, ProposalRow.tenant_id == proposal.tenant_id)
            .values(**_values(proposal, cipher))
        )

    async def get(
        self, tenant_id: UUID, proposal_id: UUID, *, lock: bool = False
    ) -> Proposal | None:
        query = (
            select(ProposalRow)
            .where(ProposalRow.id == proposal_id, ProposalRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        if lock:
            query = query.with_for_update()
        row = await self._session.scalar(query)
        return _of(row, await field_cipher(self._session)) if row is not None else None

    async def page(
        self,
        tenant_id: UUID,
        *,
        agents: tuple[AgentKey, ...],
        status: Status | None,
        record_type: str,
        record_id: UUID | None,
        limit: int,
        offset: int,
    ) -> tuple[list[Proposal], int]:
        where: list[Any] = [ProposalRow.tenant_id == tenant_id, ProposalRow.agent.in_(agents)]
        if status is not None:
            where.append(ProposalRow.status == status)
        if record_type:
            where.append(ProposalRow.record_type == record_type)
        if record_id is not None:
            where.append(ProposalRow.record_id == record_id)
        total = await self._session.scalar(
            select(func.count()).select_from(ProposalRow).where(*where)
        )
        rows = list(
            await self._session.scalars(
                select(ProposalRow)
                .where(*where)
                .order_by(ProposalRow.asked_at.desc(), ProposalRow.id)
                .limit(limit)
                .offset(offset)
                .execution_options(populate_existing=True)
            )
        )
        if not rows:
            return [], int(total or 0)
        cipher = await field_cipher(self._session)
        return [_of(row, cipher) for row in rows], int(total or 0)
