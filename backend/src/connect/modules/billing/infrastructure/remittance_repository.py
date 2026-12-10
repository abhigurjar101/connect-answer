"""Claim batches, acknowledgements, remittances, deposits and the clearinghouse cursors in
the tenant's database. A remittance is kept once per source and reference."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from typing import Any, cast
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.billing.domain.remittance import (
    Acknowledgement,
    Adjustment,
    Batch,
    BatchStatus,
    Deposit,
    LineKind,
    LineStatus,
    ProviderAdjustment,
    RemittanceLineRecord,
    RemittanceRecord,
    RemittanceSource,
    RemittanceStatus,
)
from connect.modules.billing.infrastructure.edi_models import DepositReopeningRow, EdiFileRow
from connect.modules.billing.infrastructure.models import (
    AckRow,
    BatchRow,
    ClaimRow,
    CounterRow,
    CursorRow,
    DepositRow,
    LedgerEntryRow,
    PaymentRow,
    RemittanceLineRow,
    RemittanceRow,
)
from connect.modules.billing.infrastructure.work_models import ProviderAdjustmentRow
from connect.platform.common.time import utcnow


def _batch_status(value: str) -> BatchStatus:
    for status in ("failed", "draft", "released"):
        if status == value:
            return cast(BatchStatus, status)
    return "sent"


def _batch(row: BatchRow) -> Batch:
    return Batch(
        id=row.id,
        tenant_id=row.tenant_id,
        number=row.number,
        clearinghouse=row.clearinghouse,
        status=_batch_status(row.status),
        created_at=row.created_at,
        claim_ids=tuple(row.claim_ids or ()),
        reference=row.reference,
        message=row.message,
        total_cents=row.total_cents,
        description=row.description,
        assigned_to=row.assigned_to,
        created_by=row.created_by,
        updated_at=row.updated_at,
        updated_by=row.updated_by,
        submitted_by=row.submitted_by,
        submitted_at=row.submitted_at,
    )


def _source(value: str) -> RemittanceSource:
    return "manual" if value == "manual" else "clearinghouse"


def _status(value: str) -> RemittanceStatus:
    if value == "posted":
        return "posted"
    return "partly_posted" if value == "partly_posted" else "received"


def _line_kind(value: str) -> LineKind:
    return "reversal" if value == "reversal" else "payment"


def _line_status(value: str) -> LineStatus:
    for status in ("matched", "posted", "denied"):
        if status == value:
            return cast(LineStatus, status)
    return "unmatched"


def _remittance(row: RemittanceRow) -> RemittanceRecord:
    return RemittanceRecord(
        id=row.id,
        tenant_id=row.tenant_id,
        reference=row.reference,
        source=_source(row.source),
        payer_id=row.payer_id,
        paid_on=row.paid_on,
        total_cents=row.total_cents,
        status=_status(row.status),
        received_at=row.received_at,
        currency=row.currency,
        trace_number=row.trace_number,
        deposit_id=row.deposit_id,
        posted_at=row.posted_at,
        by_user=row.by_user,
        note=row.note,
        edi_file_id=row.edi_file_id,
    )


def _line(row: RemittanceLineRow) -> RemittanceLineRecord:
    return RemittanceLineRecord(
        id=row.id,
        remittance_id=row.remittance_id,
        number=row.number,
        claim_number=row.claim_number,
        kind=_line_kind(row.kind),
        code=row.code,
        service_from=row.service_from,
        billed_cents=row.billed_cents,
        paid_cents=row.paid_cents,
        status=_line_status(row.status),
        modifiers=tuple(row.modifiers or ()),
        service_to=row.service_to,
        units=row.units,
        adjustments=tuple(
            Adjustment(str(a["group"]), str(a["reason"]), int(a["amount_cents"]))
            for a in cast(list[dict[str, Any]], row.adjustments)
        ),
        payer_claim_number=row.payer_claim_number,
        claim_id=row.claim_id,
        claim_line_id=row.claim_line_id,
        message=row.message,
        posted_at=row.posted_at,
    )


def _deposit(row: DepositRow) -> Deposit:
    return Deposit(
        id=row.id,
        tenant_id=row.tenant_id,
        number=row.number,
        deposited_on=row.deposited_on,
        status="closed" if row.status == "closed" else "open",
        created_at=row.created_at,
        branch_id=row.branch_id,
        note=row.note,
        created_by=row.created_by,
        closed_at=row.closed_at,
        closed_by=row.closed_by,
        assigned_to=row.assigned_to,
        needed_on=row.needed_on,
        cancel_order=row.cancel_order,
    )


class SqlRemittanceStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def next_number(self, tenant_id: UUID, series: str) -> str:
        value = await self._session.scalar(
            insert(CounterRow)
            .values(tenant_id=tenant_id, series=series, next_value=2)
            .on_conflict_do_update(
                index_elements=["tenant_id", "series"],
                set_={"next_value": CounterRow.next_value + 1},
            )
            .returning(CounterRow.next_value)
        )
        return f"{series}-{int(value or 2) - 1:06d}"

    async def add_batch(self, batch: Batch) -> None:
        self._session.add(
            BatchRow(
                id=batch.id,
                tenant_id=batch.tenant_id,
                number=batch.number,
                clearinghouse=batch.clearinghouse,
                status=batch.status,
                reference=batch.reference,
                message=batch.message,
                claim_ids=list(batch.claim_ids),
                total_cents=batch.total_cents,
                created_at=batch.created_at,
                description=batch.description,
                assigned_to=batch.assigned_to,
                created_by=batch.created_by,
                updated_at=batch.updated_at,
                updated_by=batch.updated_by,
                submitted_by=batch.submitted_by,
                submitted_at=batch.submitted_at,
            )
        )
        await self._session.flush()

    async def get_batch(self, tenant_id: UUID, batch_id: UUID) -> Batch | None:
        row = await self._session.scalar(
            select(BatchRow)
            .where(BatchRow.tenant_id == tenant_id, BatchRow.id == batch_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return _batch(row) if row is not None else None

    async def save_batch(self, batch: Batch) -> None:
        await self._session.execute(
            update(BatchRow)
            .where(BatchRow.tenant_id == batch.tenant_id, BatchRow.id == batch.id)
            .values(
                status=batch.status,
                claim_ids=list(batch.claim_ids),
                total_cents=batch.total_cents,
                description=batch.description,
                assigned_to=batch.assigned_to,
                updated_at=batch.updated_at,
                updated_by=batch.updated_by,
                submitted_by=batch.submitted_by,
                submitted_at=batch.submitted_at,
                message=batch.message,
            )
        )

    async def batches(
        self, tenant_id: UUID, *, limit: int, offset: int
    ) -> tuple[builtins.list[Batch], int]:
        query = select(BatchRow).where(BatchRow.tenant_id == tenant_id)
        total = await self._session.scalar(select(func.count()).select_from(query.subquery()))
        rows = await self._session.scalars(
            query.order_by(BatchRow.created_at.desc(), BatchRow.number.desc())
            .limit(limit)
            .offset(offset)
        )
        found = [_batch(row) for row in rows]
        ids = [b.id for b in found]
        files: dict[UUID, tuple[UUID, str]] = {}
        if ids:
            for file_id, batch_id, control in await self._session.execute(
                select(EdiFileRow.id, EdiFileRow.batch_id, EdiFileRow.control_number)
                .where(EdiFileRow.tenant_id == tenant_id, EdiFileRow.batch_id.in_(ids))
                .order_by(EdiFileRow.created_at)
            ):
                if batch_id is not None:
                    files[batch_id] = (file_id, control)
        claim_ids = {c for b in found if b.submitted_by is None for c in b.claim_ids}
        senders: dict[UUID, UUID] = {}
        if claim_ids:
            for claim_id, by in await self._session.execute(
                select(ClaimRow.id, ClaimRow.submitted_by).where(
                    ClaimRow.tenant_id == tenant_id, ClaimRow.id.in_(claim_ids)
                )
            ):
                if by is not None:
                    senders[claim_id] = by
        enriched: list[Batch] = []
        for batch in found:
            file_id, control = files.get(batch.id, (None, ""))
            sender = batch.submitted_by or next(
                (senders[c] for c in batch.claim_ids if c in senders), None
            )
            enriched.append(
                replace(batch, edi_file_id=file_id, control_number=control, submitted_by=sender)
            )
        return enriched, int(total or 0)

    async def add_ack(self, ack: Acknowledgement) -> None:
        self._session.add(
            AckRow(
                id=ack.id,
                tenant_id=ack.tenant_id,
                claim_id=ack.claim_id,
                state=ack.state,
                at=ack.at,
                payer_claim_number=ack.payer_claim_number,
                codes=list(ack.codes),
                message=ack.message,
            )
        )
        await self._session.flush()

    async def acks(self, tenant_id: UUID, claim_id: UUID) -> builtins.list[Acknowledgement]:
        rows = await self._session.scalars(
            select(AckRow)
            .where(AckRow.tenant_id == tenant_id, AckRow.claim_id == claim_id)
            .order_by(AckRow.at)
        )
        return [
            Acknowledgement(
                id=row.id,
                tenant_id=row.tenant_id,
                claim_id=row.claim_id,
                state="rejected" if row.state == "rejected" else "accepted",
                at=row.at,
                payer_claim_number=row.payer_claim_number,
                codes=tuple(row.codes or ()),
                message=row.message,
            )
            for row in rows
        ]

    async def remittance_by_reference(
        self, tenant_id: UUID, source: RemittanceSource, reference: str
    ) -> RemittanceRecord | None:
        row = await self._session.scalar(
            select(RemittanceRow).where(
                RemittanceRow.tenant_id == tenant_id,
                RemittanceRow.source == source,
                RemittanceRow.reference == reference,
            )
        )
        return _remittance(row) if row is not None else None

    def _line_values(self, tenant_id: UUID, line: RemittanceLineRecord) -> dict[str, Any]:
        return {
            "id": line.id,
            "tenant_id": tenant_id,
            "remittance_id": line.remittance_id,
            "number": line.number,
            "claim_number": line.claim_number,
            "payer_claim_number": line.payer_claim_number,
            "kind": line.kind,
            "code": line.code,
            "modifiers": list(line.modifiers),
            "service_from": line.service_from,
            "service_to": line.service_to,
            "units": line.units,
            "billed_cents": line.billed_cents,
            "paid_cents": line.paid_cents,
            "adjustments": [
                {"group": a.group, "reason": a.reason, "amount_cents": a.amount_cents}
                for a in line.adjustments
            ],
            "status": line.status,
            "claim_id": line.claim_id,
            "claim_line_id": line.claim_line_id,
            "message": line.message,
            "posted_at": line.posted_at,
        }

    async def add_remittance(
        self, record: RemittanceRecord, lines: Sequence[RemittanceLineRecord]
    ) -> None:
        self._session.add(
            RemittanceRow(
                id=record.id,
                tenant_id=record.tenant_id,
                reference=record.reference,
                source=record.source,
                payer_id=record.payer_id,
                paid_on=record.paid_on,
                total_cents=record.total_cents,
                currency=record.currency,
                trace_number=record.trace_number,
                status=record.status,
                deposit_id=record.deposit_id,
                received_at=record.received_at,
                posted_at=record.posted_at,
                by_user=record.by_user,
                note=record.note,
                edi_file_id=record.edi_file_id,
            )
        )
        await self._session.flush()
        self._session.add_all(
            RemittanceLineRow(**self._line_values(record.tenant_id, line)) for line in lines
        )
        await self._session.flush()

    async def get_remittance(self, tenant_id: UUID, remittance_id: UUID) -> RemittanceRecord | None:
        row = await self._session.scalar(
            select(RemittanceRow)
            .where(RemittanceRow.tenant_id == tenant_id, RemittanceRow.id == remittance_id)
            .execution_options(populate_existing=True)
        )
        return _remittance(row) if row is not None else None

    async def lock_remittance(
        self, tenant_id: UUID, remittance_id: UUID
    ) -> RemittanceRecord | None:
        row = await self._session.scalar(
            select(RemittanceRow)
            .where(RemittanceRow.tenant_id == tenant_id, RemittanceRow.id == remittance_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return _remittance(row) if row is not None else None

    async def save_remittance(self, record: RemittanceRecord) -> None:
        await self._session.execute(
            update(RemittanceRow)
            .where(RemittanceRow.tenant_id == record.tenant_id, RemittanceRow.id == record.id)
            .values(
                status=record.status,
                deposit_id=record.deposit_id,
                posted_at=record.posted_at,
                by_user=record.by_user,
                edi_file_id=record.edi_file_id,
            )
        )

    async def remittance_lines(
        self, tenant_id: UUID, remittance_id: UUID
    ) -> builtins.list[RemittanceLineRecord]:
        rows = await self._session.scalars(
            select(RemittanceLineRow)
            .where(
                RemittanceLineRow.tenant_id == tenant_id,
                RemittanceLineRow.remittance_id == remittance_id,
            )
            .order_by(RemittanceLineRow.number)
            .execution_options(populate_existing=True)
        )
        return [_line(row) for row in rows]

    async def save_remittance_line(self, line: RemittanceLineRecord) -> None:
        values = self._line_values(UUID(int=0), line)
        for key in ("id", "tenant_id", "remittance_id", "number"):
            values.pop(key)
        await self._session.execute(
            update(RemittanceLineRow).where(RemittanceLineRow.id == line.id).values(**values)
        )

    async def remittances(
        self, tenant_id: UUID, *, status: RemittanceStatus | None, limit: int, offset: int
    ) -> tuple[builtins.list[RemittanceRecord], int]:
        query = select(RemittanceRow).where(RemittanceRow.tenant_id == tenant_id)
        if status is not None:
            query = query.where(RemittanceRow.status == status)
        total = await self._session.scalar(select(func.count()).select_from(query.subquery()))
        rows = await self._session.scalars(
            query.order_by(RemittanceRow.received_at.desc(), RemittanceRow.id)
            .limit(limit)
            .offset(offset)
        )
        found = await self._with_facts(tenant_id, [_remittance(row) for row in rows])
        return found, int(total or 0)

    async def _with_facts(
        self, tenant_id: UUID, records: builtins.list[RemittanceRecord]
    ) -> builtins.list[RemittanceRecord]:
        """Each remittance with the claims its lines name, what was posted of it and the
        orders of the claims it paid."""
        ids = [r.id for r in records]
        if not ids:
            return records
        counts: dict[UUID, int] = {}
        for remittance_id, count in await self._session.execute(
            select(
                RemittanceLineRow.remittance_id,
                func.count(func.distinct(RemittanceLineRow.claim_number)),
            )
            .where(
                RemittanceLineRow.tenant_id == tenant_id,
                RemittanceLineRow.remittance_id.in_(ids),
            )
            .group_by(RemittanceLineRow.remittance_id)
        ):
            counts[remittance_id] = int(count or 0)
        applied: dict[UUID, int] = {}
        orders: dict[UUID, set[UUID]] = {}
        for remittance_id, kind, order_id, amount in await self._session.execute(
            select(
                LedgerEntryRow.remittance_id,
                LedgerEntryRow.kind,
                ClaimRow.order_id,
                func.sum(LedgerEntryRow.amount_cents),
            )
            .outerjoin(ClaimRow, ClaimRow.id == LedgerEntryRow.claim_id)
            .where(LedgerEntryRow.tenant_id == tenant_id, LedgerEntryRow.remittance_id.in_(ids))
            .group_by(LedgerEntryRow.remittance_id, LedgerEntryRow.kind, ClaimRow.order_id)
        ):
            if remittance_id is None:
                continue
            if kind in ("payer_payment", "takeback"):
                applied[remittance_id] = applied.get(remittance_id, 0) - int(amount or 0)
            if order_id:  # the outer join leaves it empty for rows of no claim
                orders.setdefault(remittance_id, set()).add(order_id)
        return [
            replace(
                r,
                claim_count=counts.get(r.id, 0),
                applied_cents=applied.get(r.id, 0),
                order_ids=tuple(sorted(orders.get(r.id, set()), key=str)),
            )
            for r in records
        ]

    async def add_deposit(self, deposit: Deposit) -> None:
        self._session.add(
            DepositRow(
                id=deposit.id,
                tenant_id=deposit.tenant_id,
                number=deposit.number,
                deposited_on=deposit.deposited_on,
                status=deposit.status,
                branch_id=deposit.branch_id,
                note=deposit.note,
                created_at=deposit.created_at,
                created_by=deposit.created_by,
                closed_at=deposit.closed_at,
                closed_by=deposit.closed_by,
                assigned_to=deposit.assigned_to,
                needed_on=deposit.needed_on,
                cancel_order=deposit.cancel_order,
            )
        )
        await self._session.flush()

    async def get_deposit(self, tenant_id: UUID, deposit_id: UUID) -> Deposit | None:
        row = await self._session.scalar(
            select(DepositRow)
            .where(DepositRow.tenant_id == tenant_id, DepositRow.id == deposit_id)
            .execution_options(populate_existing=True)
        )
        if row is None:
            return None
        return (await self._deposit_facts(tenant_id, [_deposit(row)]))[0]

    async def lock_deposit(self, tenant_id: UUID, deposit_id: UUID) -> Deposit | None:
        row = await self._session.scalar(
            select(DepositRow)
            .where(DepositRow.tenant_id == tenant_id, DepositRow.id == deposit_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return _deposit(row) if row is not None else None

    async def save_deposit(self, deposit: Deposit) -> None:
        await self._session.execute(
            update(DepositRow)
            .where(DepositRow.tenant_id == deposit.tenant_id, DepositRow.id == deposit.id)
            .values(
                status=deposit.status,
                closed_at=deposit.closed_at,
                closed_by=deposit.closed_by,
                note=deposit.note,
                assigned_to=deposit.assigned_to,
                needed_on=deposit.needed_on,
                cancel_order=deposit.cancel_order,
            )
        )

    async def deposits(
        self, tenant_id: UUID, *, limit: int, offset: int
    ) -> tuple[builtins.list[Deposit], int]:
        query = select(DepositRow).where(DepositRow.tenant_id == tenant_id)
        total = await self._session.scalar(select(func.count()).select_from(query.subquery()))
        rows = await self._session.scalars(
            query.order_by(DepositRow.created_at.desc(), DepositRow.number.desc())
            .limit(limit)
            .offset(offset)
        )
        found = await self._deposit_facts(tenant_id, [_deposit(row) for row in rows])
        return found, int(total or 0)

    async def _deposit_facts(
        self, tenant_id: UUID, deposits: builtins.list[Deposit]
    ) -> builtins.list[Deposit]:
        """Each deposit with what was refunded of the patient payments in it and who
        opened it again last."""
        ids = [d.id for d in deposits]
        if not ids:
            return deposits
        refunded: dict[UUID, int] = {}
        for deposit_id, amount in await self._session.execute(
            select(PaymentRow.deposit_id, func.sum(PaymentRow.refunded_cents))
            .where(PaymentRow.tenant_id == tenant_id, PaymentRow.deposit_id.in_(ids))
            .group_by(PaymentRow.deposit_id)
        ):
            if deposit_id is not None:
                refunded[deposit_id] = int(amount or 0)
        reopened: dict[UUID, tuple[UUID, datetime]] = {}
        for deposit_id, by, at in await self._session.execute(
            select(
                DepositReopeningRow.deposit_id, DepositReopeningRow.by_user, DepositReopeningRow.at
            )
            .where(
                DepositReopeningRow.tenant_id == tenant_id, DepositReopeningRow.deposit_id.in_(ids)
            )
            .order_by(DepositReopeningRow.at)
        ):
            reopened[deposit_id] = (by, at)
        return [
            replace(
                d,
                refunded_cents=refunded.get(d.id, 0),
                reopened_by=reopened[d.id][0] if d.id in reopened else None,
                reopened_at=reopened[d.id][1] if d.id in reopened else None,
            )
            for d in deposits
        ]

    async def remittances_of_deposit(
        self, tenant_id: UUID, deposit_id: UUID
    ) -> builtins.list[RemittanceRecord]:
        rows = await self._session.scalars(
            select(RemittanceRow)
            .where(RemittanceRow.tenant_id == tenant_id, RemittanceRow.deposit_id == deposit_id)
            .order_by(RemittanceRow.received_at)
            .execution_options(populate_existing=True)
        )
        return await self._with_facts(tenant_id, [_remittance(row) for row in rows])

    async def cursor(self, tenant_id: UUID, kind: str) -> str:
        row = await self._session.get(CursorRow, (tenant_id, kind))
        return row.value if row is not None else ""

    async def save_cursor(self, tenant_id: UUID, kind: str, value: str) -> None:
        now = utcnow()
        await self._session.execute(
            insert(CursorRow)
            .values(tenant_id=tenant_id, kind=kind, value=value, updated_at=now)
            .on_conflict_do_update(
                index_elements=["tenant_id", "kind"], set_={"value": value, "updated_at": now}
            )
        )

    # ---- provider-level adjustments ------------------------------------------------------

    async def add_provider_adjustment(self, adjustment: ProviderAdjustment) -> None:
        self._session.add(
            ProviderAdjustmentRow(
                id=adjustment.id,
                tenant_id=adjustment.tenant_id,
                remittance_id=adjustment.remittance_id,
                code=adjustment.code,
                amount_cents=adjustment.amount_cents,
                reference=adjustment.reference,
                note=adjustment.note,
                created_at=adjustment.created_at,
                by_user=adjustment.by_user,
            )
        )
        await self._session.flush()

    async def provider_adjustments(
        self, tenant_id: UUID, remittance_id: UUID
    ) -> builtins.list[ProviderAdjustment]:
        rows = await self._session.scalars(
            select(ProviderAdjustmentRow)
            .where(
                ProviderAdjustmentRow.tenant_id == tenant_id,
                ProviderAdjustmentRow.remittance_id == remittance_id,
            )
            .order_by(ProviderAdjustmentRow.seq)
        )
        return [
            ProviderAdjustment(
                id=row.id,
                tenant_id=row.tenant_id,
                remittance_id=row.remittance_id,
                code=row.code,
                amount_cents=row.amount_cents,
                created_at=row.created_at,
                reference=row.reference,
                note=row.note,
                by_user=row.by_user,
            )
            for row in rows
        ]
