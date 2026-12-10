"""Claim line narratives and modifier proposals in the tenant's database (t_0097).

An order's recorded facts and every narrative are sealed, bound to their row: they may hold
clinical facts (insulin treatment) and the patient's equipment serial. Modifiers, reasons and
statuses are plain codes and words with no patient detail.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime
from typing import Any, cast
from uuid import UUID

from sqlalchemy import ARRAY, DateTime, Integer, LargeBinary, Text, Uuid, delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from connect.modules.billing.application.coding import (
    CodingSettings,
    DecidedHow,
    LineNarrative,
    Proposal,
    ProposalKind,
    ProposalStatus,
)
from connect.modules.billing.domain.coding import CodingFacts, Mode, facts_from
from connect.platform.persistence.base import Base
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import FieldCipher, place

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class CodingSettingsRow(Base):
    __tablename__ = "billing_coding_settings"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    mode: Mapped[str] = mapped_column(Text, nullable=False, default="off")
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class CodingFactsRow(Base):
    __tablename__ = "billing_coding_facts"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    order_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    facts_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class CodingProposalRow(Base):
    __tablename__ = "billing_coding_proposals"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    claim_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    claim_line_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    modifier: Mapped[str] = mapped_column(Text, nullable=False, default="")
    narrative_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source: Mapped[str] = mapped_column(Text, nullable=False, default="")
    rule_set_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    rule_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    template_key: Mapped[str] = mapped_column(Text, nullable=False, default="")
    missing: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    conflict: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(Text, nullable=False, default="open")
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    decided_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    decided_how: Mapped[str] = mapped_column(Text, nullable=False, default="")
    dismiss_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")


class LineNarrativeRow(Base):
    __tablename__ = "billing_claim_line_narratives"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    claim_line_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    claim_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    narrative_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    proposal_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    set_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    set_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    set_how: Mapped[str] = mapped_column(Text, nullable=False, default="person")


def _facts_where(order_id: UUID) -> bytes:
    return place("billing_coding_facts", "facts_sealed", order_id)


def _proposal_where(proposal_id: UUID) -> bytes:
    return place("billing_coding_proposals", "narrative_sealed", proposal_id)


def _line_where(line_id: UUID) -> bytes:
    return place("billing_claim_line_narratives", "narrative_sealed", line_id)


class SqlCodingStore:
    """`CodingStore`."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._cipher: FieldCipher | None = None

    async def _key(self) -> FieldCipher:
        if self._cipher is None:
            self._cipher = await field_cipher(self._session)
        return self._cipher

    async def settings(self, tenant_id: UUID) -> CodingSettings | None:
        row = await self._session.get(CodingSettingsRow, tenant_id)
        if row is None:
            return None
        return CodingSettings(row.tenant_id, cast(Mode, row.mode), row.updated_at, row.updated_by)

    async def save_settings(self, settings: CodingSettings) -> None:
        values = {
            "tenant_id": settings.tenant_id,
            "mode": settings.mode,
            "updated_at": settings.updated_at,
            "updated_by": settings.updated_by,
        }
        await self._session.execute(
            insert(CodingSettingsRow)
            .values(**values)
            .on_conflict_do_update(index_elements=["tenant_id"], set_=values)
        )

    async def facts(self, tenant_id: UUID, order_id: UUID) -> CodingFacts | None:
        row = await self._session.get(CodingFactsRow, (tenant_id, order_id))
        if row is None:
            return None
        data = cast(
            dict[str, Any],
            json.loads((await self._key()).open(bytes(row.facts_sealed), _facts_where(order_id))),
        )
        return replace(
            facts_from(tenant_id, order_id, data),
            updated_at=row.updated_at,
            updated_by=row.updated_by,
        )

    async def save_facts(self, facts: CodingFacts) -> None:
        sealed = (await self._key()).seal(json.dumps(facts.data()), _facts_where(facts.order_id))
        values = {
            "tenant_id": facts.tenant_id,
            "order_id": facts.order_id,
            "facts_sealed": sealed,
            "updated_at": facts.updated_at,
            "updated_by": facts.updated_by,
        }
        await self._session.execute(
            insert(CodingFactsRow)
            .values(**values)
            .on_conflict_do_update(index_elements=["tenant_id", "order_id"], set_=values)
        )

    def _proposal(self, row: CodingProposalRow, cipher: FieldCipher) -> Proposal:
        narrative = (
            cipher.open(bytes(row.narrative_sealed), _proposal_where(row.id))
            if row.narrative_sealed is not None
            else ""
        )
        return Proposal(
            id=row.id,
            tenant_id=row.tenant_id,
            claim_id=row.claim_id,
            claim_line_id=row.claim_line_id,
            kind=cast(ProposalKind, row.kind),
            created_at=row.created_at,
            modifier=row.modifier,
            narrative=narrative,
            reason=row.reason,
            source=row.source,
            rule_set_id=row.rule_set_id,
            rule_version=row.rule_version,
            template_key=row.template_key,
            missing=tuple(row.missing or ()),
            conflict=row.conflict,
            status=cast(ProposalStatus, row.status),
            decided_at=row.decided_at,
            decided_by=row.decided_by,
            decided_how=cast(DecidedHow, row.decided_how),
            dismiss_reason=row.dismiss_reason,
        )

    async def proposals(self, tenant_id: UUID, claim_id: UUID) -> list[Proposal]:
        rows = (
            await self._session.scalars(
                select(CodingProposalRow)
                .where(
                    CodingProposalRow.tenant_id == tenant_id,
                    CodingProposalRow.claim_id == claim_id,
                )
                .order_by(CodingProposalRow.created_at, CodingProposalRow.id)
            )
        ).all()
        if not rows:
            return []
        cipher = await self._key()
        return [self._proposal(row, cipher) for row in rows]

    async def add_proposal(self, proposal: Proposal) -> None:
        sealed = (
            (await self._key()).seal(proposal.narrative, _proposal_where(proposal.id))
            if proposal.narrative
            else None
        )
        self._session.add(
            CodingProposalRow(
                id=proposal.id,
                tenant_id=proposal.tenant_id,
                claim_id=proposal.claim_id,
                claim_line_id=proposal.claim_line_id,
                kind=proposal.kind,
                modifier=proposal.modifier,
                narrative_sealed=sealed,
                reason=proposal.reason,
                source=proposal.source,
                rule_set_id=proposal.rule_set_id,
                rule_version=proposal.rule_version,
                template_key=proposal.template_key,
                missing=list(proposal.missing),
                conflict=proposal.conflict,
                status=proposal.status,
                created_at=proposal.created_at,
                decided_at=proposal.decided_at,
                decided_by=proposal.decided_by,
                decided_how=proposal.decided_how,
                dismiss_reason=proposal.dismiss_reason,
            )
        )
        await self._session.flush()

    async def save_proposal(self, proposal: Proposal) -> None:
        row = await self._session.get(CodingProposalRow, proposal.id)
        if row is None or row.tenant_id != proposal.tenant_id:
            return
        row.status = proposal.status
        row.decided_at = proposal.decided_at
        row.decided_by = proposal.decided_by
        row.decided_how = proposal.decided_how
        row.dismiss_reason = proposal.dismiss_reason
        await self._session.flush()

    async def narratives(self, tenant_id: UUID, claim_id: UUID) -> dict[UUID, LineNarrative]:
        rows = (
            await self._session.scalars(
                select(LineNarrativeRow).where(
                    LineNarrativeRow.tenant_id == tenant_id,
                    LineNarrativeRow.claim_id == claim_id,
                )
            )
        ).all()
        if not rows:
            return {}
        cipher = await self._key()
        return {
            row.claim_line_id: LineNarrative(
                tenant_id=row.tenant_id,
                claim_id=row.claim_id,
                claim_line_id=row.claim_line_id,
                text=cipher.open(bytes(row.narrative_sealed), _line_where(row.claim_line_id)),
                set_at=row.set_at,
                set_by=row.set_by,
                set_how=cast(DecidedHow, row.set_how),
                proposal_id=row.proposal_id,
            )
            for row in rows
        }

    async def set_narrative(self, narrative: LineNarrative) -> None:
        values = {
            "tenant_id": narrative.tenant_id,
            "claim_line_id": narrative.claim_line_id,
            "claim_id": narrative.claim_id,
            "narrative_sealed": (await self._key()).seal(
                narrative.text, _line_where(narrative.claim_line_id)
            ),
            "proposal_id": narrative.proposal_id,
            "set_at": narrative.set_at,
            "set_by": narrative.set_by,
            "set_how": narrative.set_how,
        }
        await self._session.execute(
            insert(LineNarrativeRow)
            .values(**values)
            .on_conflict_do_update(index_elements=["tenant_id", "claim_line_id"], set_=values)
        )

    async def clear_narrative(self, tenant_id: UUID, claim_line_id: UUID) -> None:
        await self._session.execute(
            delete(LineNarrativeRow).where(
                LineNarrativeRow.tenant_id == tenant_id,
                LineNarrativeRow.claim_line_id == claim_line_id,
            )
        )
