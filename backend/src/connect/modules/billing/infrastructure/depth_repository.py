"""Contracts, claim routing decisions and the legacy route labels in the tenant's database
(t_0095)."""

from __future__ import annotations

import builtins
from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import ARRAY, Boolean, Date, DateTime, Integer, Text, Uuid, select
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from connect.modules.billing.application.routing import RouteRecord, RouteSend
from connect.modules.billing.domain.contracts import Contract
from connect.modules.billing.domain.routing import RouteLabel, label_key, route_of
from connect.platform.common.errors import ConflictError
from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class ContractRow(Base):
    __tablename__ = "billing_contracts"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    family_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    payer_id: Mapped[str] = mapped_column(Text, nullable=False)
    plan_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    billing_entity_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    branch_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    document_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    fee_schedule_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    restricted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    terms: Mapped[str] = mapped_column(Text, nullable=False, default="")
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    priority: Mapped[int | None] = mapped_column(Integer, nullable=True)


class ClaimRouteRow(Base):
    __tablename__ = "billing_claim_routes"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    claim_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    decided_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    outcome: Mapped[str] = mapped_column(Text, nullable=False)
    route: Mapped[str] = mapped_column(Text, nullable=False, default="")
    rule_set_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    rule_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    row_keys: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    facts: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    by_module: Mapped[str] = mapped_column(Text, nullable=False, default="")
    required_fields: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    authorization_ref: Mapped[str] = mapped_column(Text, nullable=False, default="")
    idempotency_key: Mapped[str] = mapped_column(Text, nullable=False, default="")


class RouteSendRow(Base):
    __tablename__ = "billing_claim_route_sends"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    claim_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    route_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    route: Mapped[str] = mapped_column(Text, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(Text, nullable=False)
    how: Mapped[str] = mapped_column(Text, nullable=False)
    required_fields: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    authorization_ref: Mapped[str] = mapped_column(Text, nullable=False, default="")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    first_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    last_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    acknowledgement: Mapped[str] = mapped_column(Text, nullable=False, default="")
    acknowledgement_note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    acknowledged_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class RouteLabelRow(Base):
    __tablename__ = "billing_route_labels"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    label: Mapped[str] = mapped_column(Text, nullable=False)
    label_key: Mapped[str] = mapped_column(Text, nullable=False)
    route: Mapped[str] = mapped_column(Text, nullable=False, default="")
    claim_status: Mapped[str] = mapped_column(Text, nullable=False, default="")
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    confirmed_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    confirmed_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


def _contract(row: ContractRow) -> Contract:
    return Contract(
        id=row.id,
        tenant_id=row.tenant_id,
        family_id=row.family_id,
        version=row.version,
        payer_id=row.payer_id,
        name=row.name,
        effective_from=row.effective_from,
        created_at=row.created_at,
        updated_at=row.updated_at,
        effective_to=row.effective_to,
        plan_id=row.plan_id,
        billing_entity_id=row.billing_entity_id,
        branch_id=row.branch_id,
        document_id=row.document_id,
        fee_schedule_id=row.fee_schedule_id,
        restricted=row.restricted,
        terms=row.terms,
        notes=row.notes,
        active=row.active,
        created_by=row.created_by,
        updated_by=row.updated_by,
        priority=row.priority,
    )


def _fill_contract(row: ContractRow, contract: Contract) -> None:
    row.plan_id = contract.plan_id
    row.billing_entity_id = contract.billing_entity_id
    row.branch_id = contract.branch_id
    row.name = contract.name
    row.effective_from = contract.effective_from
    row.effective_to = contract.effective_to
    row.document_id = contract.document_id
    row.fee_schedule_id = contract.fee_schedule_id
    row.restricted = contract.restricted
    row.terms = contract.terms
    row.notes = contract.notes
    row.active = contract.active
    row.updated_at = contract.updated_at
    row.updated_by = contract.updated_by
    row.priority = contract.priority


class SqlContractStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def contracts(
        self, tenant_id: UUID, *, payer_id: str | None = None
    ) -> builtins.list[Contract]:
        query = select(ContractRow).where(ContractRow.tenant_id == tenant_id)
        if payer_id is not None:
            query = query.where(ContractRow.payer_id == payer_id)
        rows = await self._session.scalars(query.order_by(ContractRow.payer_id, ContractRow.id))
        return [_contract(row) for row in rows]

    async def get(self, tenant_id: UUID, contract_id: UUID) -> Contract | None:
        row = await self._session.get(ContractRow, contract_id)
        return _contract(row) if row is not None and row.tenant_id == tenant_id else None

    async def add(self, contract: Contract) -> None:
        row = ContractRow(
            id=contract.id,
            tenant_id=contract.tenant_id,
            family_id=contract.family_id,
            version=contract.version,
            payer_id=contract.payer_id,
            created_at=contract.created_at,
            created_by=contract.created_by,
        )
        _fill_contract(row, contract)
        try:
            async with self._session.begin_nested():
                self._session.add(row)
                await self._session.flush()
        except IntegrityError as error:
            raise ConflictError("that version of the contract was just added") from error

    async def save(self, contract: Contract) -> None:
        row = await self._session.get(ContractRow, contract.id)
        if row is None or row.tenant_id != contract.tenant_id:
            return
        _fill_contract(row, contract)
        await self._session.flush()


def _label(row: RouteLabelRow) -> RouteLabel:
    return RouteLabel(
        id=row.id,
        tenant_id=row.tenant_id,
        label=row.label,
        created_at=row.created_at,
        updated_at=row.updated_at,
        route=route_of(row.route) if row.route else None,
        claim_status=row.claim_status,
        note=row.note,
        confirmed=row.confirmed,
        confirmed_at=row.confirmed_at,
        confirmed_by=row.confirmed_by,
        updated_by=row.updated_by,
    )


def _record(row: ClaimRouteRow) -> RouteRecord:
    return RouteRecord(
        id=row.id,
        tenant_id=row.tenant_id,
        claim_id=row.claim_id,
        decided_at=row.decided_at,
        outcome=row.outcome,
        route=row.route,
        rule_set_id=row.rule_set_id,
        rule_version=row.rule_version,
        row_keys=tuple(row.row_keys or ()),
        reason=row.reason,
        facts={str(k): str(v) for k, v in (row.facts or {}).items()},
        by_user=row.by_user,
        by_module=row.by_module,
        required_fields=tuple(row.required_fields or ()),
        authorization_ref=row.authorization_ref,
        idempotency_key=row.idempotency_key,
    )


def _send(row: RouteSendRow) -> RouteSend:
    return RouteSend(
        id=row.id,
        tenant_id=row.tenant_id,
        claim_id=row.claim_id,
        route_id=row.route_id,
        route=row.route,
        idempotency_key=row.idempotency_key,
        how=row.how,
        first_at=row.first_at,
        last_at=row.last_at,
        attempts=row.attempts,
        required_fields=tuple(row.required_fields or ()),
        authorization_ref=row.authorization_ref,
        acknowledgement=row.acknowledgement,
        acknowledgement_note=row.acknowledgement_note,
        acknowledged_at=row.acknowledged_at,
        by_user=row.by_user,
    )


class SqlRouteStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def labels(self, tenant_id: UUID) -> builtins.list[RouteLabel]:
        rows = await self._session.scalars(
            select(RouteLabelRow).where(RouteLabelRow.tenant_id == tenant_id)
        )
        return [_label(row) for row in rows]

    async def get_label(self, tenant_id: UUID, label_id: UUID) -> RouteLabel | None:
        row = await self._session.get(RouteLabelRow, label_id)
        return _label(row) if row is not None and row.tenant_id == tenant_id else None

    async def add_label(self, label: RouteLabel) -> None:
        try:
            async with self._session.begin_nested():
                self._session.add(
                    RouteLabelRow(
                        id=label.id,
                        tenant_id=label.tenant_id,
                        label=label.label,
                        label_key=label_key(label.label),
                        route=label.route or "",
                        claim_status=label.claim_status,
                        note=label.note,
                        confirmed=label.confirmed,
                        confirmed_at=label.confirmed_at,
                        confirmed_by=label.confirmed_by,
                        created_at=label.created_at,
                        updated_at=label.updated_at,
                        updated_by=label.updated_by,
                    )
                )
                await self._session.flush()
        except IntegrityError as error:
            raise ConflictError("that label is already in the list") from error

    async def save_label(self, label: RouteLabel) -> None:
        row = await self._session.get(RouteLabelRow, label.id)
        if row is None or row.tenant_id != label.tenant_id:
            return
        row.route = label.route or ""
        row.claim_status = label.claim_status
        row.note = label.note
        row.confirmed = label.confirmed
        row.confirmed_at = label.confirmed_at
        row.confirmed_by = label.confirmed_by
        row.updated_at = label.updated_at
        row.updated_by = label.updated_by
        await self._session.flush()

    async def add_decision(self, record: RouteRecord) -> None:
        self._session.add(
            ClaimRouteRow(
                id=record.id,
                tenant_id=record.tenant_id,
                claim_id=record.claim_id,
                decided_at=record.decided_at,
                outcome=record.outcome,
                route=record.route,
                rule_set_id=record.rule_set_id,
                rule_version=record.rule_version,
                row_keys=list(record.row_keys),
                reason=record.reason,
                facts=dict(record.facts),
                by_user=record.by_user,
                by_module=record.by_module,
                required_fields=list(record.required_fields),
                authorization_ref=record.authorization_ref,
                idempotency_key=record.idempotency_key,
            )
        )
        await self._session.flush()

    async def decisions(self, tenant_id: UUID, claim_id: UUID) -> builtins.list[RouteRecord]:
        rows = await self._session.scalars(
            select(ClaimRouteRow)
            .where(ClaimRouteRow.tenant_id == tenant_id, ClaimRouteRow.claim_id == claim_id)
            .order_by(ClaimRouteRow.decided_at.desc())
        )
        return [_record(row) for row in rows]

    async def send_of(self, tenant_id: UUID, key: str) -> RouteSend | None:
        row = await self._session.scalar(
            select(RouteSendRow)
            .where(RouteSendRow.tenant_id == tenant_id, RouteSendRow.idempotency_key == key)
            .execution_options(populate_existing=True)
        )
        return _send(row) if row is not None else None

    async def save_send(self, send: RouteSend) -> None:
        values = {
            "id": send.id,
            "tenant_id": send.tenant_id,
            "claim_id": send.claim_id,
            "route_id": send.route_id,
            "route": send.route,
            "idempotency_key": send.idempotency_key,
            "how": send.how,
            "required_fields": list(send.required_fields),
            "authorization_ref": send.authorization_ref,
            "attempts": send.attempts,
            "first_at": send.first_at,
            "last_at": send.last_at,
            "acknowledgement": send.acknowledgement,
            "acknowledgement_note": send.acknowledgement_note,
            "acknowledged_at": send.acknowledged_at,
            "by_user": send.by_user,
        }
        kept = ("id", "tenant_id", "claim_id", "route_id", "route", "idempotency_key", "first_at")
        await self._session.execute(
            insert(RouteSendRow)
            .values(**values)
            .on_conflict_do_update(
                index_elements=["id"],
                set_={k: v for k, v in values.items() if k not in kept},
            )
        )

    async def sends(self, tenant_id: UUID, claim_id: UUID) -> builtins.list[RouteSend]:
        rows = await self._session.scalars(
            select(RouteSendRow)
            .where(RouteSendRow.tenant_id == tenant_id, RouteSendRow.claim_id == claim_id)
            .order_by(RouteSendRow.last_at.desc())
            .execution_options(populate_existing=True)
        )
        return [_send(row) for row in rows]
